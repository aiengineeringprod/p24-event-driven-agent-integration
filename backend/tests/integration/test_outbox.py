"""Integration tests: transactional outbox, idempotent intake and relay behaviour against PostgreSQL."""

import pytest
from sqlalchemy import text

from app.broker import PostgresBroker
from app.errors import AppError
from app.outbox import record_event, relay_once
from tests.helpers import T0, event, later, new_tenant

pytestmark = pytest.mark.db


async def count(engine, sql: str, params: dict) -> int:
    async with engine.connect() as conn:
        return await conn.scalar(text(sql), params)


async def test_accepted_event_writes_outbox_row_and_domain_change_together(engine):
    tenant = new_tenant()
    view = await record_event(engine, tenant, event("order.created"), "key-atomic-001", now=T0)
    assert view.replayed is False and view.published_at is None
    assert await count(engine, "SELECT count(*) FROM outbox_v1 WHERE event_id = :e", {"e": view.event_id}) == 1
    assert await count(engine, "SELECT count(*) FROM domain_changes_v1 WHERE tenant_id = :t AND change = 'order.created'",
                       {"t": tenant}) == 1


async def test_same_key_and_body_is_an_idempotent_replay(engine):
    tenant = new_tenant()
    body = event("order.created")
    first = await record_event(engine, tenant, body, "key-replay-0001", now=T0)
    second = await record_event(engine, tenant, body, "key-replay-0001", now=later(5))
    assert second.event_id == first.event_id and second.replayed is True
    assert await count(engine, "SELECT count(*) FROM outbox_v1 WHERE tenant_id = :t", {"t": tenant}) == 1


async def test_same_key_with_a_different_body_is_a_conflict(engine):
    tenant = new_tenant()
    await record_event(engine, tenant, event("order.created"), "key-conflict-01", now=T0)
    with pytest.raises(AppError) as info:
        await record_event(engine, tenant, event("order.created", amount_cents=99),
                           "key-conflict-01", now=T0)
    assert info.value.code == "IDEMPOTENCY_CONFLICT"


async def test_the_same_key_in_another_tenant_is_a_separate_event(engine):
    a, b = new_tenant(), new_tenant()
    body = event("inventory.low")
    first = await record_event(engine, a, body, "shared-key-0001", now=T0)
    second = await record_event(engine, b, body, "shared-key-0001", now=T0)
    assert first.event_id != second.event_id and second.replayed is False


async def test_relay_publishes_pending_rows_once(engine):
    tenant = new_tenant()
    broker = PostgresBroker()
    for index in range(3):
        await record_event(engine, tenant, event("payment.failed"), f"relay-key-{index:04d}", now=T0)
    assert await relay_once(engine, broker, now=T0, max_attempts=4) >= 3
    assert await count(engine, "SELECT count(*) FROM outbox_v1 WHERE tenant_id = :t AND published_at IS NULL",
                       {"t": tenant}) == 0
    assert await relay_once(engine, broker, now=later(1), max_attempts=4) == 0  # nothing left to relay
    assert await count(engine, "SELECT count(*) FROM broker_messages_v1 WHERE tenant_id = :t", {"t": tenant}) == 3


async def test_relay_that_fails_before_commit_is_retried_without_duplicates(engine):
    tenant = new_tenant()
    await record_event(engine, tenant, event("inventory.low"), "relay-crash-001", now=T0)

    class FlakyBroker(PostgresBroker):
        async def publish(self, conn, envelope, *, now, max_attempts):
            raise ConnectionError("simulated broker outage before the relay commits")

    with pytest.raises(ConnectionError):
        await relay_once(engine, FlakyBroker(), now=T0, max_attempts=4)
    assert await count(engine, "SELECT count(*) FROM outbox_v1 WHERE tenant_id = :t AND published_at IS NULL",
                       {"t": tenant}) == 1  # still pending: nothing was lost
    await relay_once(engine, PostgresBroker(), now=later(1), max_attempts=4)
    await relay_once(engine, PostgresBroker(), now=later(2), max_attempts=4)
    assert await count(engine, "SELECT count(*) FROM broker_messages_v1 WHERE tenant_id = :t", {"t": tenant}) == 1


async def test_broker_rejects_a_second_message_with_the_same_event_id(engine):
    tenant = new_tenant()
    view = await record_event(engine, tenant, event("order.created"), "broker-dup-0001", now=T0)
    broker = PostgresBroker()
    async with engine.begin() as conn:
        await relay_once(engine, broker, now=T0, max_attempts=4)
    from app.contracts import EventEnvelope

    envelope = EventEnvelope(event_id=view.event_id, event_type=view.event_type, schema_version="1",
                             tenant_id=tenant, correlation_id=view.correlation_id, purpose=view.purpose,
                             occurred_at=T0, payload=view.payload, fault=view.fault)
    async with engine.begin() as conn:
        assert await broker.publish(conn, envelope, now=T0, max_attempts=4) is False
