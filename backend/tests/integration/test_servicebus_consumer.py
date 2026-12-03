"""Integration: the consumer and relay running over the Azure Service Bus adapter (in-memory fake client).

Effects and the dedup claim stay in PostgreSQL, as in production. Only the broker is swapped. This shows the
adapter's ack-loss path composes with the idempotent consumer. It does not run against Azure.
"""

import pytest
from sqlalchemy import text

from app.consumer import Consumer, ConsumerConfig
from app.outbox import record_event, relay_once
from tests.helpers import T0, event, new_tenant
from tests.unit.test_servicebus_adapter import FakeQueue, make_broker

pytestmark = pytest.mark.db


async def scalar(engine, sql: str, params: dict):
    async with engine.connect() as conn:
        return await conn.scalar(text(sql), params)


async def test_consumer_applies_once_over_the_service_bus_adapter(engine):
    tenant = new_tenant()
    queue = FakeQueue()
    broker = make_broker(queue)
    await record_event(engine, tenant, event("order.created"), f"{tenant}-sb-1", now=T0)
    assert await relay_once(engine, broker, now=T0, max_attempts=4, limit=10, tenant_id=tenant) == 1
    assert len(queue.active) == 1
    result = await Consumer(engine, broker, owner="sb-happy", config=ConsumerConfig()).run_once(now=T0)
    assert (result.leased, result.delivered) == (1, 1)
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 1
    assert queue.locked == {} and queue.dead == []


async def test_lost_ack_over_the_service_bus_adapter_is_suppressed_on_redelivery(engine):
    tenant = new_tenant()
    queue = FakeQueue()
    broker = make_broker(queue)
    await record_event(engine, tenant, event("payment.failed"), f"{tenant}-sb-2", now=T0)
    await relay_once(engine, broker, now=T0, max_attempts=4, limit=10, tenant_id=tenant)
    consumer = Consumer(engine, broker, owner="sb-lost", config=ConsumerConfig())
    queue.lose_next_lock = True  # the effect commits, then the complete is refused
    first = await consumer.run_once(now=T0)
    assert (first.ack_lost, first.delivered) == (1, 0)
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 1
    second = await consumer.run_once(now=T0)
    assert second.duplicates_suppressed == 1 and second.delivered == 0
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 1
