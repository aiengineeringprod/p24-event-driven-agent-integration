"""PostgreSQL broker adapter: the default, and the only one the test suite executes.

Messages live in broker_messages_v1. Leasing uses FOR UPDATE SKIP LOCKED so several consumers can
run without double-leasing. Every state change is a compare-and-set on (id, state, lease_owner).
"""

import json
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from ..contracts import EventEnvelope
from .base import Broker, BrokerMessage

TOPIC = "agent-integration"


class PostgresBroker(Broker):
    name = "postgres"

    async def publish(self, conn: AsyncConnection, envelope: EventEnvelope, *, now: datetime,
                      max_attempts: int) -> bool:
        row = await conn.execute(text("""
            INSERT INTO broker_messages_v1
              (event_id, tenant_id, topic, event_type, payload, state, attempts, max_attempts,
               visible_at, created_at, updated_at)
            VALUES (:event_id, :tenant, :topic, :event_type, CAST(:payload AS jsonb), 'ready', 0,
                    :max_attempts, :now, :now, :now)
            ON CONFLICT (event_id) DO NOTHING
            RETURNING id
        """), {
            "event_id": envelope.event_id, "tenant": envelope.tenant_id, "topic": TOPIC,
            "event_type": envelope.event_type.value,
            "payload": envelope.model_dump_json(), "max_attempts": max_attempts, "now": now,
        })
        return row.first() is not None

    async def lease(self, conn, *, owner, now, limit, lease_seconds, tenant_id):
        rows = await conn.execute(text("""
            UPDATE broker_messages_v1
               SET state = 'leased', lease_owner = :owner, lease_expires_at = :expires,
                   attempts = attempts + 1, updated_at = :now
             WHERE id IN (
               SELECT id FROM broker_messages_v1
                WHERE attempts < max_attempts AND visible_at <= :now
                  AND (state = 'ready' OR (state = 'leased' AND lease_expires_at <= :now))
                  AND (CAST(:tenant AS varchar) IS NULL OR tenant_id = :tenant)
                ORDER BY visible_at, id
                LIMIT :limit
                FOR UPDATE SKIP LOCKED)
            RETURNING id, event_id, tenant_id, payload, attempts, max_attempts
        """), {
            "owner": owner, "expires": now + timedelta(seconds=lease_seconds), "now": now,
            "tenant": tenant_id, "limit": limit,
        })
        messages = []
        for row in rows.mappings():
            payload = row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"])
            messages.append(BrokerMessage(
                id=row["id"], event_id=row["event_id"], tenant_id=row["tenant_id"],
                envelope=EventEnvelope.model_validate(payload), attempts=row["attempts"],
                max_attempts=row["max_attempts"], lease_owner=owner,
            ))
        return messages

    async def sweep_expired(self, conn, *, now, tenant_id):
        rows = await conn.execute(text("""
            UPDATE broker_messages_v1
               SET state = 'dead', dead_reason = 'max_attempts_exhausted',
                   last_error = COALESCE(last_error, 'lease expired'),
                   lease_owner = NULL, lease_expires_at = NULL, updated_at = :now
             WHERE state = 'leased' AND lease_expires_at <= :now AND attempts >= max_attempts
               AND (CAST(:tenant AS varchar) IS NULL OR tenant_id = :tenant)
            RETURNING id
        """), {"now": now, "tenant": tenant_id})
        return len(rows.all())

    async def ack(self, conn, message, *, owner, now):
        row = await conn.execute(text("""
            UPDATE broker_messages_v1
               SET state = 'acked', lease_owner = NULL, lease_expires_at = NULL, updated_at = :now
             WHERE id = :id AND state = 'leased' AND lease_owner = :owner
            RETURNING id
        """), {"id": message.id, "owner": owner, "now": now})
        return row.first() is not None

    async def nack(self, conn, message, *, owner, now, delay_seconds, error):
        row = await conn.execute(text("""
            UPDATE broker_messages_v1
               SET state = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'ready' END,
                   dead_reason = CASE WHEN attempts >= max_attempts THEN 'max_attempts_exhausted' END,
                   visible_at = :visible, last_error = :error,
                   lease_owner = NULL, lease_expires_at = NULL, updated_at = :now
             WHERE id = :id AND state = 'leased' AND lease_owner = :owner
            RETURNING state
        """), {"id": message.id, "owner": owner, "now": now,
               "visible": now + timedelta(seconds=delay_seconds), "error": error[:300]})
        state = row.scalar_one_or_none()
        return state or "lease_lost"

    async def dead_letter(self, conn, message, *, owner, now, reason, error):
        row = await conn.execute(text("""
            UPDATE broker_messages_v1
               SET state = 'dead', dead_reason = :reason, last_error = :error,
                   lease_owner = NULL, lease_expires_at = NULL, updated_at = :now
             WHERE id = :id AND state = 'leased' AND lease_owner = :owner
            RETURNING id
        """), {"id": message.id, "owner": owner, "now": now, "reason": reason, "error": error[:300]})
        return row.first() is not None

    async def replay(self, conn, *, tenant_id, now, message_id=None):
        rows = await conn.execute(text("""
            UPDATE broker_messages_v1
               SET state = 'ready', attempts = 0, visible_at = :now, dead_reason = NULL,
                   last_error = NULL, updated_at = :now
             WHERE state = 'dead' AND tenant_id = :tenant
               AND (CAST(:message_id AS bigint) IS NULL OR id = :message_id)
            RETURNING id
        """), {"now": now, "tenant": tenant_id, "message_id": message_id})
        return [row[0] for row in rows.all()]

    async def count_states(self, conn, *, tenant_id):
        rows = await conn.execute(text("""
            SELECT state, count(*) AS n FROM broker_messages_v1
             WHERE CAST(:tenant AS varchar) IS NULL OR tenant_id = :tenant
             GROUP BY state
        """), {"tenant": tenant_id})
        counts = {"ready": 0, "leased": 0, "acked": 0, "dead": 0}
        for row in rows.mappings():
            counts[row["state"]] = row["n"]
        return counts

