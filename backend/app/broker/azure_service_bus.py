"""Azure Service Bus broker adapter: the full Broker port on one queue, using the azure-servicebus SDK.

Install with the optional extra: pip install '.[azure]'. Nothing is imported or connected until the first call.
Not verified against a live namespace: the test suite drives it with an in-memory fake client (see
tests/unit/test_servicebus_adapter.py). See docs/ADR/0002 for the deviations, which are summarised here:

- Leases are peek-lock locks. Their length is the queue's LockDuration, so lease_seconds is not applied per receive.
- Crash redelivery: Service Bus redelivers an expired lock and dead-letters after the queue's MaxDeliveryCount.
  Those redeliveries do not advance our attempts counter, so sweep_expired is a no-op.
- Backoff sends a scheduled copy, then completes the original. This is not atomic. A crash in between leaves a
  duplicate, which the consumer's (consumer group, event_id) claim suppresses.
- Retry copies use message_id "<event_id>#<n>". Reusing event_id inside the duplicate-detection window would drop them.
- Tenant-scoped operations (lease, count_states, replay with a tenant) raise TenantScopeNotSupported (HTTP 501).
  A queue cannot filter receives by tenant. Use the platform loop (tenant None) on this adapter.
- publish returns True. The SDK does not report whether duplicate detection dropped a repeat.
- count_states reports acked as 0, because completed messages are removed. It needs a Manage-rights connection string.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from ..contracts import EventEnvelope
from ..errors import AppError
from .base import Broker, BrokerMessage

DEFAULT_MAX_ATTEMPTS = 4  # matches Settings.max_attempts; used only when a message lacks the property
RECEIVE_BATCH_CAP = 100
ERROR_CHARS = 300


class BrokerNotConfigured(RuntimeError):
    """Raised at startup when the Azure adapter is selected without a connection string."""


class TenantScopeNotSupported(AppError):
    def __init__(self):
        super().__init__(501, "BROKER_TENANT_SCOPE_UNSUPPORTED",
                         "The Azure Service Bus adapter cannot scope operations to one tenant; "
                         "use the platform loop or the PostgreSQL broker (see docs/ADR/0002)")


def _prop(props: dict | None, key: str, default: Any = None) -> Any:
    if not props:
        return default
    if key in props:
        return props[key]
    return props.get(key.encode(), default)


def _body_bytes(message: Any) -> bytes:
    body = message.body
    if isinstance(body, bytes):
        return body
    if isinstance(body, str):
        return body.encode()
    return b"".join(part if isinstance(part, bytes) else part.encode() for part in body)


class AzureServiceBusBroker(Broker):
    name = "azure_service_bus"

    def __init__(self, connection: str, queue: str, *, client: Any | None = None, admin: Any | None = None,
                 receive_wait_seconds: float = 1.0):
        if not connection:
            raise BrokerNotConfigured("AZURE_SERVICE_BUS_CONNECTION is required for BROKER=azure_service_bus")
        self._connection = connection
        self._queue = queue
        self._client = client          # the aio ServiceBusClient; injected by tests, created lazily otherwise
        self._admin = admin            # the aio ServiceBusAdministrationClient, used only by count_states
        self._receiver: Any | None = None
        self._leased: dict[int, Any] = {}  # BrokerMessage.id (sequence number) -> received message
        self._receive_wait = receive_wait_seconds

    # ----- SDK handles -------------------------------------------------------------------------

    def _sb(self) -> Any:
        if self._client is None:
            from azure.servicebus.aio import ServiceBusClient

            self._client = ServiceBusClient.from_connection_string(self._connection)
        return self._client

    def _admin_client(self) -> Any:
        if self._admin is None:
            from azure.servicebus.aio.management import ServiceBusAdministrationClient

            self._admin = ServiceBusAdministrationClient.from_connection_string(self._connection)
        return self._admin

    def _peek_receiver(self) -> Any:
        if self._receiver is None:
            from azure.servicebus import ServiceBusReceiveMode

            self._receiver = self._sb().get_queue_receiver(
                queue_name=self._queue, receive_mode=ServiceBusReceiveMode.PEEK_LOCK)
        return self._receiver

    def _sender(self) -> Any:
        return self._sb().get_queue_sender(queue_name=self._queue)

    async def close(self) -> None:
        if self._receiver is not None:
            await self._receiver.close()
            self._receiver = None
        if self._client is not None:
            await self._client.close()
            self._client = None

    # ----- messages ----------------------------------------------------------------------------

    @staticmethod
    def _outgoing(envelope: EventEnvelope, *, attempts: int, max_attempts: int, message_id: str,
                  scheduled: datetime | None = None, last_error: str | None = None) -> Any:
        from azure.servicebus import ServiceBusMessage

        properties: dict[str, Any] = {"event_type": envelope.event_type.value, "tenant_id": envelope.tenant_id,
                                      "attempts": attempts, "max_attempts": max_attempts}
        if last_error:
            properties["last_error"] = last_error[:ERROR_CHARS]
        return ServiceBusMessage(body=envelope.model_dump_json(), message_id=message_id,
                                 content_type="application/json", application_properties=properties,
                                 scheduled_enqueue_time_utc=scheduled)

    # ----- Broker port -------------------------------------------------------------------------

    async def publish(self, conn: AsyncConnection, envelope: EventEnvelope, *, now: datetime,
                      max_attempts: int) -> bool:
        message = self._outgoing(envelope, attempts=0, max_attempts=max_attempts,
                                 message_id=str(envelope.event_id))
        async with self._sender() as sender:
            await sender.send_messages(message)
        return True

    async def lease(self, conn, *, owner, now, limit, lease_seconds, tenant_id):
        if tenant_id is not None:
            raise TenantScopeNotSupported()
        received = await self._peek_receiver().receive_messages(
            max_message_count=min(limit, RECEIVE_BATCH_CAP), max_wait_time=self._receive_wait)
        messages: list[BrokerMessage] = []
        for raw in received:
            props = raw.application_properties
            try:
                envelope = EventEnvelope.model_validate_json(_body_bytes(raw))
            except (ValidationError, ValueError) as exc:
                await self._peek_receiver().dead_letter_message(
                    raw, reason="invalid_envelope", error_description=str(exc)[:ERROR_CHARS])
                continue
            message = BrokerMessage(
                id=raw.sequence_number, event_id=envelope.event_id, tenant_id=envelope.tenant_id,
                envelope=envelope, attempts=int(_prop(props, "attempts", 0)) + 1,
                max_attempts=int(_prop(props, "max_attempts", DEFAULT_MAX_ATTEMPTS)), lease_owner=owner)
            self._leased[message.id] = raw
            messages.append(message)
        return messages

    async def sweep_expired(self, conn, *, now, tenant_id):
        return 0  # Service Bus redelivers expired locks and dead-letters after MaxDeliveryCount itself.

    async def ack(self, conn, message, *, owner, now):
        raw = self._leased.pop(message.id, None)
        if raw is None:
            return False
        try:
            await self._peek_receiver().complete_message(raw)
        except Exception:  # lock lost or transport error: outcome unknown, so the message may be redelivered
            return False
        return True

    async def nack(self, conn, message, *, owner, now, delay_seconds, error):
        raw = self._leased.get(message.id)
        if raw is None:
            return "lease_lost"
        if message.attempts >= message.max_attempts:
            return "dead" if await self.dead_letter(conn, message, owner=owner, now=now,
                                                    reason="max_attempts_exhausted", error=error) else "lease_lost"
        copy = self._outgoing(message.envelope, attempts=message.attempts, max_attempts=message.max_attempts,
                              message_id=f"{message.event_id}#{message.attempts}",
                              scheduled=now + timedelta(seconds=delay_seconds), last_error=error)
        async with self._sender() as sender:
            await sender.send_messages(copy)  # send first: a crash here at worst leaves the original to redeliver
        self._leased.pop(message.id, None)
        try:
            await self._peek_receiver().complete_message(raw)
        except Exception:
            return "lease_lost"  # the scheduled copy still arrives; the consumer's claim suppresses the repeat
        return "ready"

    async def dead_letter(self, conn, message, *, owner, now, reason, error) -> bool:
        raw = self._leased.pop(message.id, None)
        if raw is None:
            return False
        try:
            await self._peek_receiver().dead_letter_message(
                raw, reason=reason, error_description=error[:ERROR_CHARS])
        except Exception:
            return False
        return True

    async def replay(self, conn, *, tenant_id, now, message_id=None) -> list[int]:
        from azure.servicebus import ServiceBusReceiveMode, ServiceBusSubQueue

        if tenant_id is None:
            raise TenantScopeNotSupported()
        revived: list[int] = []
        dlq = self._sb().get_queue_receiver(queue_name=self._queue, sub_queue=ServiceBusSubQueue.DEAD_LETTER,
                                            receive_mode=ServiceBusReceiveMode.PEEK_LOCK)
        try:
            dead = await dlq.receive_messages(max_message_count=RECEIVE_BATCH_CAP, max_wait_time=self._receive_wait)
            for raw in dead:
                props = raw.application_properties
                if _prop(props, "tenant_id") != tenant_id:
                    continue  # left locked; the lock expires and the message stays dead
                if message_id is not None and raw.sequence_number != message_id:
                    continue
                try:
                    envelope = EventEnvelope.model_validate_json(_body_bytes(raw))
                except (ValidationError, ValueError):
                    continue
                copy = self._outgoing(envelope, attempts=0,
                                      max_attempts=int(_prop(props, "max_attempts", DEFAULT_MAX_ATTEMPTS)),
                                      message_id=f"{envelope.event_id}#replay-{uuid4().hex[:8]}")
                async with self._sender() as sender:
                    await sender.send_messages(copy)
                await dlq.complete_message(raw)
                revived.append(raw.sequence_number)
        finally:
            await dlq.close()
        return revived

    async def count_states(self, conn, *, tenant_id):
        if tenant_id is not None:
            raise TenantScopeNotSupported()
        props = await self._admin_client().get_queue_runtime_properties(self._queue)
        return {"ready": props.active_message_count or 0, "leased": len(self._leased), "acked": 0,
                "dead": props.dead_letter_message_count or 0}


__all__ = ["AzureServiceBusBroker", "BrokerMessage", "BrokerNotConfigured", "TenantScopeNotSupported"]
