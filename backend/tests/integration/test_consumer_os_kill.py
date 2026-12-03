"""OS-level crash test: a real consumer process is SIGKILLed mid-batch, then a second process recovers.

test_consumer.py simulates the crash with an exception inside one process. This test kills a process, so the
crash is not cooperative: no finally blocks run and no connection is closed cleanly.

Skipped (not failed) when subprocess spawning is unavailable, on platforms without SIGKILL, or when the
environment sets P24_SKIP_PROCESS_TESTS=1. Requires TEST_DATABASE_URL like the other db tests.
"""

import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from app.broker import PostgresBroker
from app.outbox import record_event, relay_once
from tests.helpers import database_url, event, new_tenant

BACKEND = Path(__file__).resolve().parents[2]
LEASE_SECONDS = 2.0


def _spawn_allowed() -> bool:
    if os.environ.get("P24_SKIP_PROCESS_TESTS") == "1" or not hasattr(signal, "SIGKILL"):
        return False
    try:
        subprocess.run([sys.executable, "-c", "pass"], check=True, timeout=20, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


pytestmark = [
    pytest.mark.db,
    pytest.mark.process,
    pytest.mark.skipif(not _spawn_allowed(), reason="subprocess spawning unavailable or P24_SKIP_PROCESS_TESTS=1"),
]


def start_worker(args: dict) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", "tests.integration.crash_worker", json.dumps(args)],
                            cwd=BACKEND, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def read_until(proc: subprocess.Popen, done: Callable[[list[dict]], bool], timeout: float = 30) -> list[dict]:
    """Read checkpoint lines until done(lines) is true. A watchdog kills the worker if it stalls."""
    lines: list[dict] = []
    watchdog = threading.Timer(timeout, proc.kill)
    watchdog.start()
    try:
        while not done(lines):
            raw = proc.stdout.readline()
            if not raw:
                raise AssertionError(f"worker exited early: {proc.stderr.read()}")
            lines.append(json.loads(raw))
    finally:
        watchdog.cancel()
    return lines


async def scalar(engine, sql: str, params: dict):
    async with engine.connect() as conn:
        return await conn.scalar(text(sql), params)


async def test_sigkill_mid_batch_then_restart_applies_each_event_exactly_once(engine):
    tenant = new_tenant()
    now = datetime.now(UTC)
    bodies = [event("order.created") for _ in range(3)] + [event("payment.failed") for _ in range(2)]
    for index, body in enumerate(bodies):
        await record_event(engine, tenant, body, f"{tenant}-os-{index}", now=now)
    await relay_once(engine, PostgresBroker(), now=now, max_attempts=4, limit=100, tenant_id=tenant)
    async with engine.connect() as conn:
        expected = {str(row[0]) for row in (await conn.execute(
            text("SELECT event_id FROM broker_messages_v1 WHERE tenant_id = :t"), {"t": tenant})).all()}
    assert len(expected) == 5

    url = database_url()
    doomed = start_worker({"database_url": url, "tenant": tenant, "owner": "os-doomed", "batch": 5,
                           "lease_seconds": LEASE_SECONDS, "pause_after": 3})
    survivor = None
    try:
        # Stop once the third message has committed and before its ack: two messages are still leased.
        lines = await asyncio.to_thread(read_until, doomed, lambda seen: sum(
            1 for r in seen if r.get("checkpoint") == "after_commit") == 3)
        doomed.kill()  # SIGKILL on POSIX
        doomed.wait(timeout=10)
        assert doomed.returncode == -signal.SIGKILL
        committed = [r["event_id"] for r in lines if r.get("checkpoint") == "after_commit"]
        assert len(set(committed)) == 3 and set(committed) <= expected
        assert not any(r.get("checkpoint") == "before_ack" and r["event_id"] == committed[-1] for r in lines)

        await asyncio.sleep(LEASE_SECONDS + 1)  # let the dead process's leases expire in real time
        survivor = start_worker({"database_url": url, "tenant": tenant, "owner": "os-survivor", "batch": 5,
                                 "lease_seconds": LEASE_SECONDS})
        out, err = await asyncio.to_thread(survivor.communicate, None, None)
        assert survivor.returncode == 0, err
        result = [json.loads(raw) for raw in out.splitlines() if raw.strip()][-1]["result"]
    finally:
        for proc in (doomed, survivor):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)

    assert (result["delivered"], result["duplicates_suppressed"]) == (2, 1)
    async with engine.connect() as conn:
        effects = (await conn.execute(text(
            "SELECT event_id::text, effect_key FROM effects_v1 WHERE tenant_id = :t"), {"t": tenant})).all()
        states = (await conn.execute(text(
            "SELECT state, count(*) FROM broker_messages_v1 WHERE tenant_id = :t GROUP BY state"), {"t": tenant})).all()
    assert len(effects) == 5, "exactly one effect per event"
    assert len({key for _, key in effects}) == 5
    assert {event_id for event_id, _ in effects} == expected
    assert dict(states) == {"acked": 5}
    assert await scalar(engine, """SELECT count(*) FROM delivery_log_v1
                                   WHERE tenant_id = :t AND outcome = 'duplicate_suppressed'""", {"t": tenant}) == 1
