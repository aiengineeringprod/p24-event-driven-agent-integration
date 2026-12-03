"""Idempotent consumer with retries, backoff and a dead-letter queue.

Delivery is at-least-once: a message can arrive more than once, and a consumer can crash after its
effect commits but before it acknowledges. Two layers stop duplicate effects:

1. processed_events_v1 has primary key (consumer group, event_id). The claim INSERT and the effect
   INSERTs share one transaction, so a claim is either committed with its effects or not at all.
2. effects_v1 has a unique key (tenant, effect_key) as a second line of defence.

Ack happens after that commit, in its own transaction. If the ack is lost, the lease expires and the
message is redelivered. Layer 1 then reports a duplicate and acks without a second effect.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from .broker.base import Broker, BrokerMessage
from .config import Settings
from .contracts import SUPPORTED_SCHEMA_VERSIONS
from .handlers import HANDLERS, Handler, PermanentError, TransientError
from .retry import backoff_seconds
from .telemetry import deliveries, stage_span

CONSUMER_GROUP = "agent-integration"
Checkpoint = Callable[[str, BrokerMessage], None]
Hook = Callable[[BrokerMessage], Awaitable[None]]


class SimulatedCrash(BaseException):
    """Raised by tests to stop the consumer at a checkpoint. BaseException so handlers cannot swallow it."""


@dataclass(frozen=True)
class ConsumerConfig:
    group: str = CONSUMER_GROUP
    batch_size: int = 20
    lease_seconds: float = 30.0
    deadline_seconds: float = 5.0
    backoff_base_seconds: float = 1.0
    backoff_cap_seconds: float = 60.0

    @classmethod
    def from_settings(cls, settings: Settings) -> "ConsumerConfig":
        return cls(batch_size=settings.batch_size, lease_seconds=settings.lease_seconds,
                   deadline_seconds=settings.handler_deadline_seconds,
                   backoff_base_seconds=settings.backoff_base_seconds,
                   backoff_cap_seconds=settings.backoff_cap_seconds)


@dataclass
class ConsumeResult:
    leased: int = 0
    delivered: int = 0
    duplicates_suppressed: int = 0
    retries_scheduled: int = 0
    dead_lettered: int = 0
    ack_lost: int = 0
    outcomes: list[str] = field(default_factory=list)


class Consumer:
    def __init__(self, engine: AsyncEngine, broker: Broker, *, owner: str,
                 config: ConsumerConfig = ConsumerConfig(), handlers: dict | None = None,
                 checkpoint: Checkpoint | None = None, before_apply: Hook | None = None):
        self.engine = engine
        self.broker = broker
        self.owner = owner
        self.config = config
        self.handlers: dict[str, Handler] = dict(handlers or HANDLERS)
        self._checkpoint = checkpoint
        self._before_apply = before_apply

    async def run_once(self, *, now: datetime, tenant_id: str | None = None,
                       limit: int | None = None) -> ConsumeResult:
        result = ConsumeResult()
        with stage_span("consume"):
            async with self.engine.begin() as conn:
                await self.broker.sweep_expired(conn, now=now, tenant_id=tenant_id)
            async with self.engine.begin() as conn:
                messages = await self.broker.lease(
                    conn, owner=self.owner, now=now, limit=limit or self.config.batch_size,
                    lease_seconds=self.config.lease_seconds, tenant_id=tenant_id)
            result.leased = len(messages)
            for message in messages:
                await self._handle(message, now, result)
        return result

    def _check(self, name: str, message: BrokerMessage) -> None:
        if self._checkpoint is not None:
            self._checkpoint(name, message)

    async def _handle(self, message: BrokerMessage, now: datetime, result: ConsumeResult) -> None:
        try:
            outcome = await asyncio.wait_for(self._apply(message, now), timeout=self.config.deadline_seconds)
        except (PermanentError, ValidationError) as exc:
            await self._dead_letter(message, now, result, "permanent_error", str(exc))
            return
        except (TransientError, TimeoutError, OperationalError) as exc:
            await self._retry(message, now, result, str(exc) or type(exc).__name__)
            return

        self._check("before_ack", message)
        try:
            async with self.engine.begin() as conn:
                acked = await self.broker.ack(conn, message, owner=self.owner, now=now)
                await _log(conn, message, self.config.group, "acked" if acked else "ack_lost",
                           "acknowledged" if acked else "lease no longer held by this consumer", now)
        except OperationalError:
            acked = False  # Unknown outcome: the lease expires and the message is redelivered.
        if acked:
            result.outcomes.append(outcome)
            if outcome == "applied":
                result.delivered += 1
            else:
                result.duplicates_suppressed += 1
            deliveries.labels(outcome=outcome).inc()
        else:
            result.ack_lost += 1
            deliveries.labels(outcome="ack_lost").inc()

    async def _apply(self, message: BrokerMessage, now: datetime) -> str:
        envelope = message.envelope
        if envelope.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
            raise PermanentError(f"unsupported schema version {envelope.schema_version}")
        handler = self.handlers.get(envelope.event_type.value)
        if handler is None:
            raise PermanentError("no handler is registered for this event type")
        proposals = handler(envelope, message.attempts)  # pure: no I/O before the transaction
        if self._before_apply is not None:
            await self._before_apply(message)
        self._check("before_commit", message)
        async with self.engine.begin() as conn:
            claim = await conn.execute(text("""
                INSERT INTO processed_events_v1 (consumer, event_id, tenant_id, processed_at)
                VALUES (:consumer, :event_id, :tenant, :now)
                ON CONFLICT (consumer, event_id) DO NOTHING
                RETURNING event_id
            """), {"consumer": self.config.group, "event_id": envelope.event_id,
                   "tenant": envelope.tenant_id, "now": now})
            if claim.first() is None:
                await _log(conn, message, self.config.group, "duplicate_suppressed",
                           "event already applied by this consumer group; no effect written", now)
                return "duplicate_suppressed"
            for proposal in proposals:
                await conn.execute(text("""
                    INSERT INTO effects_v1 (id, tenant_id, consumer, event_id, effect_key, kind, subject,
                                            agent, detail, created_at)
                    VALUES (:id, :tenant, :consumer, :event_id, :effect_key, :kind, :subject, :agent,
                            CAST(:detail AS jsonb), :now)
                    ON CONFLICT (tenant_id, effect_key) DO NOTHING
                """), {
                    "id": uuid4(), "tenant": envelope.tenant_id, "consumer": self.config.group,
                    "event_id": envelope.event_id,
                    "effect_key": f"{self.config.group}:{envelope.event_id}:{proposal.kind}:{proposal.subject}",
                    "kind": proposal.kind, "subject": proposal.subject, "agent": proposal.agent,
                    "detail": _dumps(proposal.detail), "now": now,
                })
            await _log(conn, message, self.config.group, "applied",
                       f"{len(proposals)} effect(s) committed with the dedup claim", now)
        self._check("after_commit", message)
        return "applied"

    async def _retry(self, message: BrokerMessage, now: datetime, result: ConsumeResult, error: str) -> None:
        delay = backoff_seconds(message.attempts, self.config.backoff_base_seconds,
                                self.config.backoff_cap_seconds)
        async with self.engine.begin() as conn:
            state = await self.broker.nack(conn, message, owner=self.owner, now=now,
                                           delay_seconds=delay, error=error)
            outcome = {"ready": "retry_scheduled", "dead": "dead_lettered"}.get(state, "ack_lost")
            await _log(conn, message, self.config.group, outcome,
                       f"attempt {message.attempts}; next delivery in {delay:g}s; {error}"
                       if state == "ready" else f"attempt {message.attempts} of {message.max_attempts}; {error}",
                       now)
        if state == "ready":
            result.retries_scheduled += 1
        elif state == "dead":
            result.dead_lettered += 1
        else:
            result.ack_lost += 1
        deliveries.labels(outcome=outcome).inc()

    async def _dead_letter(self, message: BrokerMessage, now: datetime, result: ConsumeResult,
                           reason: str, error: str) -> None:
        async with self.engine.begin() as conn:
            ok = await self.broker.dead_letter(conn, message, owner=self.owner, now=now,
                                               reason=reason, error=error)
            if ok:
                await _log(conn, message, self.config.group, "dead_lettered", f"{reason}: {error}", now)
        if ok:
            result.dead_lettered += 1
            deliveries.labels(outcome="dead_lettered").inc()
        else:
            result.ack_lost += 1


def _dumps(value) -> str:
    import json

    return json.dumps(value, sort_keys=True)


async def _log(conn: AsyncConnection, message: BrokerMessage, consumer: str, outcome: str, detail: str,
               now: datetime) -> None:
    await conn.execute(text("""
        INSERT INTO delivery_log_v1 (tenant_id, event_id, consumer, outcome, attempt, detail, created_at)
        VALUES (:tenant, :event_id, :consumer, :outcome, :attempt, :detail, :now)
    """), {"tenant": message.tenant_id, "event_id": message.event_id, "consumer": consumer,
           "outcome": outcome, "attempt": message.attempts, "detail": detail[:300], "now": now})
