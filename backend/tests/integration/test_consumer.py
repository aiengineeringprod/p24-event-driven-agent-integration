"""Integration tests: idempotent consumption, retries with backoff, DLQ, replay, timeouts and crashes.

The crash test stops the consumer mid-batch, after a commit and before its ack, then restarts it.
It checks that no effect is duplicated and that every event is applied exactly once.
"""

import asyncio
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.broker import PostgresBroker
from app.consumer import Consumer, ConsumerConfig, SimulatedCrash
from app.handlers import TransientError
from app.outbox import record_event, relay_once
from tests.helpers import T0, event, later, new_tenant

pytestmark = pytest.mark.db
BROKER = PostgresBroker()


def config(**overrides) -> ConsumerConfig:
    values = {"batch_size": 20, "lease_seconds": 30.0, "deadline_seconds": 5.0,
              "backoff_base_seconds": 1.0, "backoff_cap_seconds": 60.0}
    values.update(overrides)
    return ConsumerConfig(**values)


async def scalar(engine, sql: str, params: dict):
    async with engine.connect() as conn:
        return await conn.scalar(text(sql), params)


async def publish_events(engine, tenant: str, events: list, *, now=T0) -> None:
    for index, body in enumerate(events):
        await record_event(engine, tenant, body, f"{tenant[-8:]}-{index:06d}", now=now)
    await relay_once(engine, BROKER, now=now, max_attempts=4, limit=100)


async def message_state(engine, event_id) -> dict:
    async with engine.connect() as conn:
        row = (await conn.execute(text(
            "SELECT state, attempts, dead_reason, visible_at FROM broker_messages_v1 WHERE event_id = :e"),
            {"e": event_id})).mappings().one()
    return dict(row)


async def effects_for(engine, tenant: str) -> list[tuple[str, str]]:
    async with engine.connect() as conn:
        rows = (await conn.execute(text(
            "SELECT event_id::text, effect_key FROM effects_v1 WHERE tenant_id = :t"), {"t": tenant})).all()
    return [(row[0], row[1]) for row in rows]


async def test_happy_path_applies_once_and_acks(engine):
    tenant = new_tenant()
    await publish_events(engine, tenant, [event("order.created")])
    consumer = Consumer(engine, BROKER, owner="c-happy", config=config())
    result = await consumer.run_once(now=T0, tenant_id=tenant)
    assert (result.leased, result.delivered) == (1, 1)
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 1
    assert await scalar(engine, "SELECT state FROM broker_messages_v1 WHERE tenant_id = :t", {"t": tenant}) == "acked"


async def test_redelivered_duplicate_is_suppressed_with_no_second_effect(engine):
    tenant = new_tenant()
    await publish_events(engine, tenant, [event("payment.failed")])
    consumer = Consumer(engine, BROKER, owner="c-dup", config=config())
    await consumer.run_once(now=T0, tenant_id=tenant)
    # Simulate at-least-once redelivery of an already-acknowledged message.
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE broker_messages_v1 SET state='ready', visible_at=:now, attempts=0 WHERE tenant_id=:t"),
                           {"now": later(1), "t": tenant})
    second = await consumer.run_once(now=later(1), tenant_id=tenant)
    assert second.duplicates_suppressed == 1 and second.delivered == 0
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 1


async def test_transient_failure_retries_with_exponential_backoff(engine):
    tenant = new_tenant()
    await publish_events(engine, tenant, [event("order.created", fault="transient")])
    consumer = Consumer(engine, BROKER, owner="c-retry", config=config(backoff_base_seconds=2.0))
    first = await consumer.run_once(now=T0, tenant_id=tenant)
    assert first.retries_scheduled == 1 and first.delivered == 0
    state = await message_state(engine, (await _event_id(engine, tenant)))
    assert state["state"] == "ready" and state["visible_at"] == T0 + timedelta(seconds=2)
    # Not yet visible: nothing is leased before the backoff elapses.
    assert (await consumer.run_once(now=later(1), tenant_id=tenant)).leased == 0
    done = await consumer.run_once(now=later(2), tenant_id=tenant)
    assert done.delivered == 1
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 1


async def _event_id(engine, tenant: str):
    async with engine.connect() as conn:
        return await conn.scalar(text("SELECT event_id FROM broker_messages_v1 WHERE tenant_id = :t LIMIT 1"),
                                 {"t": tenant})


async def test_exhausted_retries_land_in_the_dlq(engine):
    tenant = new_tenant()

    def always_transient(envelope, attempt):
        raise TransientError("dependency down")

    await publish_events(engine, tenant, [event("inventory.low")])
    consumer = Consumer(engine, BROKER, owner="c-exhaust", config=config(backoff_base_seconds=1.0),
                        handlers={"inventory.low": always_transient})
    for attempt in range(4):
        await consumer.run_once(now=later(attempt * 100), tenant_id=tenant)
    state = await message_state(engine, await _event_id(engine, tenant))
    assert (state["state"], state["attempts"], state["dead_reason"]) == ("dead", 4, "max_attempts_exhausted")


async def test_poison_message_goes_to_dlq_and_replay_does_not_fix_it(engine):
    tenant = new_tenant()
    await publish_events(engine, tenant, [event("order.created", fault="poison")])
    consumer = Consumer(engine, BROKER, owner="c-poison", config=config())
    result = await consumer.run_once(now=T0, tenant_id=tenant)
    assert result.dead_lettered == 1
    assert (await message_state(engine, await _event_id(engine, tenant)))["dead_reason"] == "permanent_error"
    async with engine.begin() as conn:
        assert await BROKER.replay(conn, tenant_id=tenant, now=later(10)) != []
    again = await consumer.run_once(now=later(10), tenant_id=tenant)
    assert again.dead_lettered == 1
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 0


async def test_transient_dlq_message_is_applied_after_replay(engine):
    tenant = new_tenant()

    def fail_hard(envelope, attempt):
        raise TransientError("outage")

    await publish_events(engine, tenant, [event("payment.failed")])
    failing = Consumer(engine, BROKER, owner="c-hard", config=config(), handlers={"payment.failed": fail_hard})
    for attempt in range(4):
        await failing.run_once(now=later(attempt * 100), tenant_id=tenant)
    healthy = Consumer(engine, BROKER, owner="c-healthy", config=config())
    async with engine.begin() as conn:
        assert len(await BROKER.replay(conn, tenant_id=tenant, now=later(500))) == 1
    assert (await healthy.run_once(now=later(500), tenant_id=tenant)).delivered == 1
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 1


async def test_handler_deadline_is_a_retryable_timeout(engine):
    tenant = new_tenant()
    await publish_events(engine, tenant, [event("inventory.low")])

    async def slow(message):
        await asyncio.sleep(0.5)

    consumer = Consumer(engine, BROKER, owner="c-slow", config=config(deadline_seconds=0.05),
                        before_apply=slow)
    result = await consumer.run_once(now=T0, tenant_id=tenant)
    assert result.retries_scheduled == 1
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 0
    fast = Consumer(engine, BROKER, owner="c-fast", config=config())
    assert (await fast.run_once(now=later(60), tenant_id=tenant)).delivered == 1


async def test_lost_ack_is_an_unknown_outcome_resolved_by_dedup(engine):
    tenant = new_tenant()
    await publish_events(engine, tenant, [event("order.created")])

    class AckLostBroker(PostgresBroker):
        calls = 0

        async def ack(self, conn, message, *, owner, now):
            AckLostBroker.calls += 1
            raise OperationalError("ack", {}, Exception("connection reset after commit"))

    first = Consumer(engine, AckLostBroker(), owner="c-lost", config=config())
    result = await first.run_once(now=T0, tenant_id=tenant)
    assert result.ack_lost == 1 and result.delivered == 0
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 1
    second = Consumer(engine, BROKER, owner="c-after-loss", config=config())
    redelivered = await second.run_once(now=later(60), tenant_id=tenant)
    assert redelivered.duplicates_suppressed == 1
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 1


async def test_consumer_stops_mid_batch_and_restart_causes_no_duplicate_effects(engine):
    """Kill the consumer after a commit and before its ack, mid-batch. Restart and check the result."""
    tenant = new_tenant()
    bodies = [event("order.created") for _ in range(3)] + [event("payment.failed") for _ in range(2)]
    await publish_events(engine, tenant, bodies)
    expected_events = {str(e) for e in await _all_event_ids(engine, tenant)}
    assert len(expected_events) == 5

    seen = {"n": 0}

    def crash_after_third_commit(name: str, message):
        if name == "before_ack":
            seen["n"] += 1
            if seen["n"] == 3:  # third message: its effect is committed, its ack never happens
                raise SimulatedCrash(f"killed after commit of {message.event_id}")

    doomed = Consumer(engine, BROKER, owner="c-killed", config=config(batch_size=5),
                      checkpoint=crash_after_third_commit)
    with pytest.raises(SimulatedCrash):
        await doomed.run_once(now=T0, tenant_id=tenant)

    # Messages 4 and 5 are still leased to the dead consumer. Their leases have not expired yet.
    async with engine.connect() as conn:
        leased = await conn.scalar(text("SELECT count(*) FROM broker_messages_v1 WHERE tenant_id=:t AND state='leased'"),
                                   {"t": tenant})
    assert leased == 3  # the killed message plus the two it never reached

    survivor = Consumer(engine, BROKER, owner="c-restart", config=config(batch_size=5))
    result = await survivor.run_once(now=later(120), tenant_id=tenant)  # past the 30 s lease
    assert result.duplicates_suppressed == 1  # the committed message is recognised, not re-applied
    assert result.delivered == 2

    effects = await effects_for(engine, tenant)
    assert len(effects) == 5, "exactly one effect per event"
    assert len({key for _, key in effects}) == 5, "no duplicate effect keys"
    assert {event_id for event_id, _ in effects} == expected_events
    assert await scalar(engine, "SELECT count(*) FROM broker_messages_v1 WHERE tenant_id=:t AND state='acked'",
                        {"t": tenant}) == 5


async def test_crash_before_commit_leaves_no_effect_and_redelivers_cleanly(engine):
    tenant = new_tenant()
    await publish_events(engine, tenant, [event("inventory.low")])

    def crash_before_commit(name: str, message):
        if name == "before_commit":
            raise SimulatedCrash("killed before the transaction")

    with pytest.raises(SimulatedCrash):
        await Consumer(engine, BROKER, owner="c-precommit", config=config(),
                       checkpoint=crash_before_commit).run_once(now=T0, tenant_id=tenant)
    assert await scalar(engine, "SELECT count(*) FROM effects_v1 WHERE tenant_id = :t", {"t": tenant}) == 0
    assert await scalar(engine, "SELECT count(*) FROM processed_events_v1 WHERE tenant_id = :t", {"t": tenant}) == 0
    result = await Consumer(engine, BROKER, owner="c-recover", config=config()).run_once(now=later(120),
                                                                                          tenant_id=tenant)
    assert result.delivered == 1


async def test_one_tenant_pass_never_touches_another_tenants_messages(engine):
    mine, theirs = new_tenant(), new_tenant()
    await publish_events(engine, theirs, [event("order.created")])
    await publish_events(engine, mine, [event("order.created")])
    result = await Consumer(engine, BROKER, owner="c-scope", config=config()).run_once(now=T0, tenant_id=mine)
    assert result.delivered == 1
    assert await scalar(engine, "SELECT state FROM broker_messages_v1 WHERE tenant_id = :t", {"t": theirs}) == "ready"


async def _all_event_ids(engine, tenant: str) -> list[UUID]:
    async with engine.connect() as conn:
        rows = (await conn.execute(text("SELECT event_id FROM broker_messages_v1 WHERE tenant_id=:t"),
                                   {"t": tenant})).all()
    return [row[0] for row in rows]

