"""Transactional outbox.

record_event() writes the producer's business change and the event row in ONE transaction, so an
event exists if and only if the change committed. relay_once() moves unpublished rows to the broker
and marks them published in the same transaction. A crash before commit leaves the row unpublished,
and the next relay pass sends it again. The broker dedups on event_id, so that retry is harmless.
"""

import json
from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from .broker.base import Broker
from .contracts import EventEnvelope, EventIn, EventView
from .errors import AppError
from .telemetry import relayed, stage_span


def _json(value: Any) -> Any:
    return value if not isinstance(value, str) else json.loads(value)


def _view(row, *, replayed: bool) -> EventView:
    return EventView(
        event_id=row["event_id"], event_type=row["event_type"], schema_version=row["schema_version"],
        tenant_id=row["tenant_id"], correlation_id=row["correlation_id"], purpose=row["purpose"],
        payload=_json(row["payload"]), fault=row["fault"], occurred_at=row["occurred_at"],
        published_at=row["published_at"], replayed=replayed,
    )


async def record_event(engine: AsyncEngine, tenant_id: str, body: EventIn, idempotency_key: str,
                       *, now: datetime) -> EventView:
    """Idempotent by (tenant, Idempotency-Key). The same key with a different body is a conflict."""
    fingerprint = body.fingerprint()
    event_id = uuid4()
    payload = body.payload
    entity_ref = str(payload.get("order_id") or payload.get("sku"))
    async with engine.begin() as conn:
        inserted = await conn.execute(text("""
            INSERT INTO outbox_v1 (event_id, tenant_id, event_type, schema_version, correlation_id, purpose,
                                   payload, fault, idempotency_key, fingerprint, occurred_at)
            VALUES (:event_id, :tenant, :event_type, :schema_version, :correlation_id, :purpose,
                    CAST(:payload AS jsonb), :fault, :key, :fingerprint, :now)
            ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
            RETURNING event_id
        """), {
            "event_id": event_id, "tenant": tenant_id, "event_type": body.event_type.value,
            "schema_version": body.schema_version, "correlation_id": body.correlation_id,
            "purpose": body.purpose, "payload": json.dumps(payload), "fault": body.fault.value,
            "key": idempotency_key, "fingerprint": fingerprint, "now": now,
        })
        if inserted.first() is None:
            # Same tenant and key already recorded. The transaction inserts nothing new.
            existing = (await conn.execute(text("""
                SELECT event_id, event_type, schema_version, tenant_id, correlation_id, purpose, payload,
                       fault, occurred_at, published_at, fingerprint
                  FROM outbox_v1 WHERE tenant_id = :tenant AND idempotency_key = :key
            """), {"tenant": tenant_id, "key": idempotency_key})).mappings().one()
            if existing["fingerprint"] != fingerprint:
                raise AppError(409, "IDEMPOTENCY_CONFLICT", "Idempotency-Key was already used with a different body")
            return _view(existing, replayed=True)
        # The producer's business change, committed atomically with the outbox row.
        await conn.execute(text("""
            INSERT INTO domain_changes_v1 (id, tenant_id, entity_type, entity_ref, change, created_at)
            VALUES (:id, :tenant, :entity_type, :entity_ref, :change, :now)
        """), {"id": uuid4(), "tenant": tenant_id, "entity_type": body.event_type.value.split(".")[0],
               "entity_ref": entity_ref[:80], "change": body.event_type.value, "now": now})
    return EventView(
        event_id=event_id, event_type=body.event_type, schema_version=body.schema_version,
        tenant_id=tenant_id, correlation_id=body.correlation_id, purpose=body.purpose, payload=payload,
        fault=body.fault, occurred_at=now, published_at=None, replayed=False,
    )


async def relay_once(engine: AsyncEngine, broker: Broker, *, now: datetime, max_attempts: int,
                     limit: int = 50, tenant_id: str | None = None) -> int:
    """Publish unpublished outbox rows. Rows are locked with SKIP LOCKED so relays can run in parallel."""
    with stage_span("relay"):
        async with engine.begin() as conn:
            rows = (await conn.execute(text("""
                SELECT event_id, tenant_id, event_type, schema_version, correlation_id, purpose,
                       payload, fault, occurred_at
                  FROM outbox_v1
                 WHERE published_at IS NULL
                   AND (CAST(:tenant AS varchar) IS NULL OR tenant_id = :tenant)
                 ORDER BY occurred_at, event_id
                 LIMIT :limit
                 FOR UPDATE SKIP LOCKED
            """), {"limit": limit, "tenant": tenant_id})).mappings().all()
            for row in rows:
                envelope = EventEnvelope(
                    event_id=row["event_id"], event_type=row["event_type"],
                    schema_version=row["schema_version"], tenant_id=row["tenant_id"],
                    correlation_id=row["correlation_id"], purpose=row["purpose"],
                    occurred_at=row["occurred_at"], payload=_json(row["payload"]), fault=row["fault"],
                )
                await broker.publish(conn, envelope, now=now, max_attempts=max_attempts)
                await conn.execute(text("UPDATE outbox_v1 SET published_at = :now WHERE event_id = :id"),
                                   {"now": now, "id": envelope.event_id})
        relayed.inc(len(rows))
        return len(rows)


__all__ = ["record_event", "relay_once"]
