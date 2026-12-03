"""Unit tests for the Azure Service Bus adapter, with no network.

The fake below implements only the SDK calls the adapter makes: a sender, a peek-lock receiver, the dead-letter
sub-queue and runtime properties. ServiceBusMessage is the real SDK class, so its constructor is exercised.
These tests show the adapter's contract. They do not show that Azure behaves this way (see docs/ADR/0002).
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.broker import AzureServiceBusBroker, TenantScopeNotSupported, build_broker
from app.config import Settings
from app.contracts import EventEnvelope
from app.errors import AppError

# Skips this module, not the suite, when the optional azure extra is not installed.
ServiceBusMessage = pytest.importorskip("azure.servicebus").ServiceBusMessage
MessageLockLostError = pytest.importorskip("azure.servicebus.exceptions").MessageLockLostError

T0 = datetime(2030, 1, 1, 9, 0, tzinfo=UTC)
CONNECTION = "Endpoint=sb://unit.invalid/;SharedAccessKeyName=unit;SharedAccessKey=dW5pdA=="


class Delivery(SimpleNamespace):
    """A received message. Settling it goes through the receiver that leased it."""


class FakeQueue:
    def __init__(self):
        self.sequence = 0
        self.active: list[Delivery] = []
        self.scheduled: list[tuple[datetime, Delivery]] = []
        self.locked: dict[int, Delivery] = {}
        self.dead: list[Delivery] = []
        self.sent: list[ServiceBusMessage] = []
        self.lose_next_lock = False

    def enqueue(self, message: ServiceBusMessage) -> None:
        self.sent.append(message)
        body = message.body
        if not isinstance(body, bytes):
            body = body.encode() if isinstance(body, str) else b"".join(
                part if isinstance(part, bytes) else part.encode() for part in body)
        self.sequence += 1
        item = Delivery(sequence_number=self.sequence, body=body, message_id=message.message_id,
                        application_properties=dict(message.application_properties or {}), dead_reason=None)
        due = message.scheduled_enqueue_time_utc
        if due is not None:
            self.scheduled.append((due, item))
        else:
            self.active.append(item)

    def release_due(self, now: datetime) -> None:
        for due, item in list(self.scheduled):
            if due <= now:
                self.scheduled.remove((due, item))
                self.active.append(item)

    def settle(self, item: Delivery) -> None:
        if item.sequence_number not in self.locked:
            raise MessageLockLostError("lock is not held")
        if self.lose_next_lock:  # simulate an ack that never reaches the broker: the lock lapses, redelivery follows
            self.lose_next_lock = False
            self.locked.pop(item.sequence_number)
            self.active.append(item)
            raise MessageLockLostError("lock lost before complete")
        self.locked.pop(item.sequence_number)


class FakeSender:
    def __init__(self, queue: FakeQueue):
        self.queue = queue

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def send_messages(self, message: ServiceBusMessage) -> None:
        self.queue.enqueue(message)


class FakeReceiver:
    def __init__(self, queue: FakeQueue, *, dead_letter: bool):
        self.queue = queue
        self.dead_letter = dead_letter
        self.taken: list[Delivery] = []

    async def receive_messages(self, max_message_count=1, max_wait_time=None):
        source = self.queue.dead if self.dead_letter else self.queue.active
        taken = source[:max_message_count]
        del source[:max_message_count]
        for item in taken:
            self.queue.locked[item.sequence_number] = item
            self.taken.append(item)
        return taken

    async def complete_message(self, item: Delivery) -> None:
        self.queue.settle(item)

    async def dead_letter_message(self, item: Delivery, reason=None, error_description=None) -> None:
        self.queue.settle(item)
        item.dead_reason = reason
        item.error = error_description
        self.queue.dead.append(item)

    async def close(self) -> None:
        if self.dead_letter:  # unsettled DLQ messages go back to the DLQ, as an expired lock would
            for item in self.taken:
                if self.queue.locked.pop(item.sequence_number, None) is not None:
                    self.queue.dead.append(item)


class FakeClient:
    def __init__(self, queue: FakeQueue):
        self.queue = queue

    def get_queue_sender(self, queue_name: str):
        return FakeSender(self.queue)

    def get_queue_receiver(self, queue_name: str, *, sub_queue=None, receive_mode=None, max_wait_time=None):
        return FakeReceiver(self.queue, dead_letter=sub_queue is not None)

    async def close(self) -> None:
        return None


class FakeAdmin:
    def __init__(self, queue: FakeQueue):
        self.queue = queue

    async def get_queue_runtime_properties(self, queue_name: str):
        return SimpleNamespace(active_message_count=len(self.queue.active), dead_letter_message_count=len(self.queue.dead),
                               scheduled_message_count=len(self.queue.scheduled))


def make_broker(queue: FakeQueue) -> AzureServiceBusBroker:
    return AzureServiceBusBroker(CONNECTION, "agent-integration", client=FakeClient(queue), admin=FakeAdmin(queue))


def envelope(tenant: str = "t-unit", event_type: str = "order.created") -> EventEnvelope:
    return EventEnvelope(event_id=uuid4(), event_type=event_type, schema_version="1", tenant_id=tenant,
                         correlation_id="corr-unit-0001", purpose="Unit test event", occurred_at=T0,
                         payload={"order_id": "ord-1", "amount_cents": 100, "currency": "USD"})


async def publish(broker: AzureServiceBusBroker, body: EventEnvelope, max_attempts: int = 4) -> None:
    assert await broker.publish(None, body, now=T0, max_attempts=max_attempts) is True


async def test_publish_uses_event_id_as_message_id_and_the_contract_as_body():
    queue = FakeQueue()
    body = envelope()
    await publish(make_broker(queue), body)
    (sent,) = queue.sent
    assert sent.message_id == str(body.event_id)
    assert sent.content_type == "application/json"
    assert sent.application_properties == {"event_type": "order.created", "tenant_id": "t-unit",
                                           "attempts": 0, "max_attempts": 4}
    assert EventEnvelope.model_validate_json(queue.active[0].body) == body


async def test_lease_maps_the_message_and_counts_the_attempt():
    queue = FakeQueue()
    body = envelope()
    broker = make_broker(queue)
    await publish(broker, body, max_attempts=3)
    (message,) = await broker.lease(None, owner="c-1", now=T0, limit=10, lease_seconds=30, tenant_id=None)
    assert (message.event_id, message.tenant_id, message.attempts, message.max_attempts) == (body.event_id, "t-unit", 1, 3)
    assert message.envelope == body and message.lease_owner == "c-1"
    assert queue.active == []


async def test_tenant_scoped_operations_are_refused_with_501_not_silently_widened():
    queue = FakeQueue()
    broker = make_broker(queue)
    with pytest.raises(TenantScopeNotSupported) as lease_info:
        await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id="t-unit")
    assert isinstance(lease_info.value, AppError) and lease_info.value.status == 501
    with pytest.raises(TenantScopeNotSupported):
        await broker.count_states(None, tenant_id="t-unit")
    with pytest.raises(TenantScopeNotSupported):
        await broker.replay(None, tenant_id=None, now=T0)


async def test_ack_completes_the_lock_and_a_second_ack_is_refused():
    queue = FakeQueue()
    broker = make_broker(queue)
    await publish(broker, envelope())
    (message,) = await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None)
    assert await broker.ack(None, message, owner="c", now=T0) is True
    assert queue.locked == {} and queue.dead == []
    assert await broker.ack(None, message, owner="c", now=T0) is False


async def test_ack_after_a_lost_lock_reports_false_and_the_message_is_redelivered():
    queue = FakeQueue()
    broker = make_broker(queue)
    await publish(broker, envelope())
    (message,) = await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None)
    queue.lose_next_lock = True
    assert await broker.ack(None, message, owner="c", now=T0) is False
    (again,) = await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None)
    # Lock-expiry redelivery does not advance our attempts counter; Service Bus MaxDeliveryCount guards that path.
    assert again.event_id == message.event_id and again.attempts == 1


async def test_nack_schedules_a_copy_with_the_attempt_count_and_completes_the_original():
    queue = FakeQueue()
    broker = make_broker(queue)
    body = envelope()
    await publish(broker, body)
    (message,) = await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None)
    state = await broker.nack(None, message, owner="c", now=T0, delay_seconds=8, error="dependency down")
    assert state == "ready"
    assert queue.locked == {}
    retry = queue.sent[-1]
    assert retry.message_id == f"{body.event_id}#1", "retry copies must not reuse event_id inside the dedup window"
    assert retry.scheduled_enqueue_time_utc == T0 + timedelta(seconds=8)
    assert retry.application_properties["attempts"] == 1
    assert retry.application_properties["last_error"] == "dependency down"
    assert queue.active == [] and len(queue.scheduled) == 1
    queue.release_due(T0 + timedelta(seconds=8))
    (second,) = await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None)
    assert second.attempts == 2 and second.event_id == body.event_id


async def test_retries_end_in_dead_letter_when_attempts_are_exhausted():
    queue = FakeQueue()
    broker = make_broker(queue)
    await publish(broker, envelope(), max_attempts=3)
    states = []
    for expected in (1, 2, 3):
        (message,) = await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None)
        assert message.attempts == expected
        states.append(await broker.nack(None, message, owner="c", now=T0, delay_seconds=1, error="down"))
        queue.release_due(T0 + timedelta(seconds=1))
    assert states == ["ready", "ready", "dead"]
    assert [item.dead_reason for item in queue.dead] == ["max_attempts_exhausted"]
    assert await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None) == []


async def test_dead_letter_records_the_reason_once():
    queue = FakeQueue()
    broker = make_broker(queue)
    await publish(broker, envelope())
    (message,) = await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None)
    assert await broker.dead_letter(None, message, owner="c", now=T0, reason="permanent_error", error="bad") is True
    assert (queue.dead[0].dead_reason, queue.dead[0].error) == ("permanent_error", "bad")
    assert await broker.dead_letter(None, message, owner="c", now=T0, reason="permanent_error", error="bad") is False


async def test_a_message_whose_body_is_not_the_contract_is_dead_lettered_at_lease():
    queue = FakeQueue()
    queue.enqueue(ServiceBusMessage(body="not json", message_id=str(uuid4())))
    assert await make_broker(queue).lease(None, owner="c", now=T0, limit=5, lease_seconds=30, tenant_id=None) == []
    assert [item.dead_reason for item in queue.dead] == ["invalid_envelope"]


async def test_replay_revives_only_the_requested_tenant_with_a_fresh_attempt_budget():
    queue = FakeQueue()
    broker = make_broker(queue)
    mine, theirs = envelope("t-mine"), envelope("t-theirs")
    for body in (mine, theirs):
        await publish(broker, body, max_attempts=1)
        (message,) = await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None)
        await broker.nack(None, message, owner="c", now=T0, delay_seconds=0, error="boom")
    assert len(queue.dead) == 2
    revived = await broker.replay(None, tenant_id="t-mine", now=T0)
    assert len(revived) == 1
    assert [item.dead_reason for item in queue.dead] == ["max_attempts_exhausted"]
    assert queue.dead[0].application_properties["tenant_id"] == "t-theirs"
    (copy,) = queue.active
    assert copy.application_properties["attempts"] == 0
    assert EventEnvelope.model_validate_json(copy.body).event_id == mine.event_id


async def test_replay_by_message_id_selects_one_message():
    queue = FakeQueue()
    broker = make_broker(queue)
    first, second = envelope("t-x"), envelope("t-x")
    for body in (first, second):
        await publish(broker, body, max_attempts=1)
        (message,) = await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None)
        await broker.nack(None, message, owner="c", now=T0, delay_seconds=0, error="boom")
    target = queue.dead[1].sequence_number
    assert await broker.replay(None, tenant_id="t-x", now=T0, message_id=target) == [target]
    assert len(queue.dead) == 1 and len(queue.active) == 1


async def test_count_states_maps_runtime_properties_and_reports_no_acked_count():
    queue = FakeQueue()
    broker = make_broker(queue)
    await publish(broker, envelope())
    await publish(broker, envelope())
    await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None)
    assert await broker.count_states(None, tenant_id=None) == {"ready": 1, "leased": 1, "acked": 0, "dead": 0}


async def test_close_releases_the_receiver_and_client():
    queue = FakeQueue()
    broker = make_broker(queue)
    await publish(broker, envelope())
    await broker.lease(None, owner="c", now=T0, limit=1, lease_seconds=30, tenant_id=None)
    await broker.close()
    assert broker._receiver is None and broker._client is None


def test_build_broker_selects_azure_without_connecting():
    settings = Settings(database_url="postgresql+asyncpg://unit@unit.invalid/p24_test_unit", auth_keys={},
                        broker="azure_service_bus", service_bus_connection=CONNECTION)
    broker = build_broker(settings)
    assert isinstance(broker, AzureServiceBusBroker)
    assert broker._client is None and broker._admin is None, "construction must not create SDK clients"
