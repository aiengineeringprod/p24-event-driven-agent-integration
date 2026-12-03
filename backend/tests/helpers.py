"""Shared test helpers: API keys per role, an isolated test database, and an in-process ASGI client.

Integration tests need TEST_DATABASE_URL pointing at a database whose name starts with p24_test.
Each test uses its own tenant, so tests never see each other's rows.
"""

import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.contracts import EventIn, Principal
from app.db import create_engine_for, initialize_schema
from app.main import create_app

T0 = datetime(2030, 1, 1, 9, 0, tzinfo=UTC)
PRODUCER_KEY = "test-producer-" + "a" * 40
OPERATOR_KEY = "test-operator-" + "b" * 40
AUDITOR_KEY = "test-auditor-" + "c" * 40
OTHER_OPERATOR_KEY = "test-other-op-" + "d" * 40


def keys_for(tenant: str) -> dict[str, Principal]:
    return {
        PRODUCER_KEY: Principal(tenant_id=tenant, caller_id="producer-1", role="producer"),
        OPERATOR_KEY: Principal(tenant_id=tenant, caller_id="operator-1", role="operator"),
        AUDITOR_KEY: Principal(tenant_id=tenant, caller_id="auditor-1", role="auditor"),
        OTHER_OPERATOR_KEY: Principal(tenant_id=f"other-{tenant}", caller_id="other-op", role="operator"),
    }


def database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url or not url.rsplit("/", 1)[-1].startswith("p24_test"):
        pytest.fail("Set TEST_DATABASE_URL to an isolated PostgreSQL database named p24_test*")
    return url


def new_tenant() -> str:
    return f"test-{uuid4().hex[:12]}"


def auth(key: str, **extra: str) -> dict[str, str]:
    return {"X-API-Key": key, **extra}


def event(event_type: str = "order.created", *, fault: str = "none", **payload_overrides) -> EventIn:
    payloads = {
        "order.created": {"order_id": f"ord-{uuid4().hex[:8]}", "amount_cents": 12500, "currency": "USD"},
        "payment.failed": {"order_id": f"ord-{uuid4().hex[:8]}", "reason": "card declined", "attempt": 1},
        "inventory.low": {"sku": "SKU-100", "on_hand": 3, "threshold": 10},
    }
    payload = {**payloads[event_type], **payload_overrides}
    return EventIn(event_type=event_type, correlation_id=f"corr-{uuid4().hex[:12]}",
                   purpose="Integration test event", payload=payload, fault=fault)


@pytest.fixture
async def engine():
    engine = create_engine_for(database_url())
    await initialize_schema(engine)
    yield engine
    await engine.dispose()


@asynccontextmanager
async def running_app(*, tenant: str | None = None, **overrides):
    """Start the app (schema, pipeline) with the auto loop off and yield (client, app, tenant)."""
    tenant = tenant or new_tenant()
    values = {"database_url": database_url(), "auth_keys": keys_for(tenant), "auto_tick_seconds": 0}
    values.update(overrides)
    app = create_app(Settings(**values))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            yield http, app, tenant


def later(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)
