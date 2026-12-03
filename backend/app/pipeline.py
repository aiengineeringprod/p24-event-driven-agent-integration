"""Pipeline facade used by the API and the background loop: write, relay, consume, read models."""

import json
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from .broker.base import Broker
from .config import Settings
from .consumer import Consumer, ConsumerConfig
from .contracts import (
    DeliveryView,
    EffectView,
    EventIn,
    EventView,
    MessageView,
    PipelineStatus,
    ReplayResult,
    TickResult,
)
from .outbox import _view, record_event, relay_once
from .telemetry import pipeline_ticks

Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(UTC)


def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else json.loads(value)


class Pipeline:
    def __init__(self, engine: AsyncEngine, broker: Broker, settings: Settings, *,
                 owner: str = "consumer-api", clock: Clock = utcnow, consumer: Consumer | None = None):
        self.engine = engine
        self.broker = broker
        self.settings = settings
        self.clock = clock
        self.consumer = consumer or Consumer(engine, broker, owner=owner,
                                             config=ConsumerConfig.from_settings(settings))

    async def publish(self, tenant_id: str, body: EventIn, idempotency_key: str) -> EventView:
        return await record_event(self.engine, tenant_id, body, idempotency_key, now=self.clock())

    async def tick(self, *, tenant_id: str | None, trigger: str = "api") -> TickResult:
        """One relay pass followed by one consume pass. Safe to run concurrently with other ticks."""
        pipeline_ticks.labels(trigger=trigger).inc()
        now = self.clock()
        relayed = await relay_once(self.engine, self.broker, now=now, tenant_id=tenant_id,
                                   max_attempts=self.settings.max_attempts)
        consumed = await self.consumer.run_once(now=now, tenant_id=tenant_id)
        return TickResult(
            relayed=relayed, leased=consumed.leased, delivered=consumed.delivered,
            duplicates_suppressed=consumed.duplicates_suppressed,
            retries_scheduled=consumed.retries_scheduled, dead_lettered=consumed.dead_lettered,
            ack_lost=consumed.ack_lost,
        )

    async def status(self, tenant_id: str) -> PipelineStatus:
        async with self.engine.connect() as conn:
            outbox = (await conn.execute(text("""
                SELECT count(*) FILTER (WHERE published_at IS NULL) AS pending,
                       count(*) FILTER (WHERE published_at IS NOT NULL) AS published
                  FROM outbox_v1 WHERE tenant_id = :t
            """), {"t": tenant_id})).mappings().one()
            effects = await conn.scalar(text("SELECT count(*) FROM effects_v1 WHERE tenant_id = :t"),
                                        {"t": tenant_id})
            log = (await conn.execute(text("""
                SELECT count(*) FILTER (WHERE outcome = 'duplicate_suppressed') AS dup,
                       count(*) FILTER (WHERE outcome = 'retry_scheduled') AS retry
                  FROM delivery_log_v1 WHERE tenant_id = :t
            """), {"t": tenant_id})).mappings().one()
            states = await self.broker.count_states(conn, tenant_id=tenant_id)
        return PipelineStatus(
            broker=self.broker.name, outbox_pending=outbox["pending"], outbox_published=outbox["published"],
            broker_ready=states["ready"], broker_leased=states["leased"], broker_acked=states["acked"],
            dead_letters=states["dead"], effects=effects, duplicates_suppressed=log["dup"],
            retries_scheduled=log["retry"],
        )

    async def messages(self, tenant_id: str, *, state: str | None, limit: int) -> list[MessageView]:
        async with self.engine.connect() as conn:
            rows = (await conn.execute(text("""
                SELECT id, event_id, tenant_id, event_type, state, attempts, max_attempts, visible_at,
                       last_error, dead_reason, updated_at
                  FROM broker_messages_v1
                 WHERE tenant_id = :t AND (CAST(:state AS varchar) IS NULL OR state = :state)
                 ORDER BY updated_at DESC, id DESC
                 LIMIT :limit
            """), {"t": tenant_id, "state": state, "limit": limit})).mappings().all()
        return [MessageView.model_validate(dict(row)) for row in rows]

    async def message_state(self, tenant_id: str, message_id: int) -> str | None:
        async with self.engine.connect() as conn:
            return await conn.scalar(text("SELECT state FROM broker_messages_v1 WHERE id = :id AND tenant_id = :t"),
                                     {"id": message_id, "t": tenant_id})

    async def replay(self, tenant_id: str, *, message_id: int | None = None) -> ReplayResult:
        now = self.clock()
        async with self.engine.begin() as conn:
            ids = await self.broker.replay(conn, tenant_id=tenant_id, now=now, message_id=message_id)
        return ReplayResult(replayed=len(ids), message_ids=ids)

    async def effects(self, tenant_id: str, *, limit: int) -> list[EffectView]:
        async with self.engine.connect() as conn:
            rows = (await conn.execute(text("""
                SELECT id, event_id, consumer, kind, subject, agent, detail, created_at
                  FROM effects_v1 WHERE tenant_id = :t ORDER BY created_at DESC LIMIT :limit
            """), {"t": tenant_id, "limit": limit})).mappings().all()
        return [EffectView.model_validate({**dict(row), "detail": _as_dict(row["detail"])}) for row in rows]

    async def deliveries(self, tenant_id: str, *, limit: int) -> list[DeliveryView]:
        async with self.engine.connect() as conn:
            rows = (await conn.execute(text("""
                SELECT id, event_id, consumer, outcome, attempt, detail, created_at
                  FROM delivery_log_v1 WHERE tenant_id = :t ORDER BY id DESC LIMIT :limit
            """), {"t": tenant_id, "limit": limit})).mappings().all()
        return [DeliveryView.model_validate(dict(row)) for row in rows]

    async def events(self, tenant_id: str, *, limit: int) -> list[EventView]:
        async with self.engine.connect() as conn:
            rows = (await conn.execute(text("""
                SELECT event_id, event_type, schema_version, tenant_id, correlation_id, purpose, payload,
                       fault, occurred_at, published_at
                  FROM outbox_v1 WHERE tenant_id = :t ORDER BY occurred_at DESC LIMIT :limit
            """), {"t": tenant_id, "limit": limit})).mappings().all()
        return [_view(row, replayed=False) for row in rows]
