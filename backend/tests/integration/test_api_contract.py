"""Contract tests for the HTTP API: auth, roles, validation, idempotency, pipeline and error envelope."""

import pytest

from tests.helpers import AUDITOR_KEY, OPERATOR_KEY, OTHER_OPERATOR_KEY, PRODUCER_KEY, auth, running_app

pytestmark = pytest.mark.db

ORDER = {
    "event_type": "order.created",
    "correlation_id": "checkout-7f3a9c21",
    "purpose": "Customer placed a paid order",
    "payload": {"order_id": "ord-1042", "amount_cents": 12500, "currency": "USD"},
}


def key(n: int) -> dict[str, str]:
    return {"Idempotency-Key": f"api-key-{n:08d}"}


async def test_health_endpoints_are_public_and_ready_checks_the_database():
    async with running_app() as (http, _app, _tenant):
        assert (await http.get("/health/live")).json() == {"status": "ok"}
        ready = await http.get("/health/ready")
        assert ready.status_code == 200 and ready.json()["broker"] == "postgres"
        assert (await http.get("/metrics")).status_code == 200


async def test_missing_or_unknown_key_returns_401_with_error_envelope():
    async with running_app() as (http, _app, _tenant):
        missing = await http.get("/api/v1/pipeline/status")
        assert missing.status_code == 401
        body = missing.json()
        assert body["error"]["code"] == "AUTHENTICATION_REQUIRED" and body["request_id"]
        assert (await http.get("/api/v1/pipeline/status", headers=auth("x" * 40))).status_code == 401


async def test_auditor_cannot_emit_and_producer_cannot_tick():
    async with running_app() as (http, _app, _tenant):
        denied = await http.post("/api/v1/events", json=ORDER, headers={**auth(AUDITOR_KEY), **key(1)})
        assert denied.status_code == 403 and denied.json()["error"]["code"] == "ROLE_REQUIRED"
        assert (await http.post("/api/v1/pipeline/tick", headers=auth(PRODUCER_KEY))).status_code == 403


async def test_emit_requires_an_idempotency_key():
    async with running_app() as (http, _app, _tenant):
        response = await http.post("/api/v1/events", json=ORDER, headers=auth(PRODUCER_KEY))
        assert response.status_code == 422 and response.json()["error"]["code"] == "VALIDATION_FAILED"


async def test_body_cannot_set_the_tenant():
    async with running_app() as (http, _app, _tenant):
        response = await http.post("/api/v1/events", json={**ORDER, "tenant_id": "someone-else"},
                                   headers={**auth(PRODUCER_KEY), **key(2)})
        assert response.status_code == 422


async def test_fault_injection_is_refused_when_disabled():
    async with running_app(faults_enabled=False) as (http, _app, _tenant):
        response = await http.post("/api/v1/events", json={**ORDER, "fault": "poison"},
                                   headers={**auth(PRODUCER_KEY), **key(3)})
        assert response.status_code == 422 and response.json()["error"]["code"] == "SIMULATION_NOT_ALLOWED"


async def test_emit_is_idempotent_over_http_and_conflicts_on_changed_body():
    async with running_app() as (http, _app, _tenant):
        headers = {**auth(PRODUCER_KEY), **key(4)}
        first = await http.post("/api/v1/events", json=ORDER, headers=headers)
        assert first.status_code == 202 and first.json()["replayed"] is False
        again = await http.post("/api/v1/events", json=ORDER, headers=headers)
        assert again.status_code == 200 and again.json()["event_id"] == first.json()["event_id"]
        changed = await http.post("/api/v1/events", json={**ORDER, "purpose": "Different purpose text"}, headers=headers)
        assert changed.status_code == 409 and changed.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


async def test_end_to_end_emit_tick_and_read_models():
    async with running_app() as (http, _app, _tenant):
        await http.post("/api/v1/events", json=ORDER, headers={**auth(PRODUCER_KEY), **key(5)})
        tick = await http.post("/api/v1/pipeline/tick", headers=auth(OPERATOR_KEY))
        assert tick.status_code == 200
        assert tick.json()["relayed"] == 1 and tick.json()["delivered"] == 1
        status = (await http.get("/api/v1/pipeline/status", headers=auth(AUDITOR_KEY))).json()
        assert status["outbox_pending"] == 0 and status["effects"] == 1 and status["broker_acked"] == 1
        effects = (await http.get("/api/v1/effects", headers=auth(AUDITOR_KEY))).json()
        assert effects[0]["kind"] == "fulfilment_task" and effects[0]["subject"] == "ord-1042"
        log = (await http.get("/api/v1/delivery-log", headers=auth(AUDITOR_KEY))).json()
        assert {row["outcome"] for row in log} >= {"applied", "acked"}


async def test_replay_returns_404_for_unknown_and_409_for_non_dead_messages():
    async with running_app() as (http, _app, _tenant):
        await http.post("/api/v1/events", json=ORDER, headers={**auth(PRODUCER_KEY), **key(6)})
        await http.post("/api/v1/pipeline/tick", headers=auth(OPERATOR_KEY))
        message_id = (await http.get("/api/v1/messages", headers=auth(OPERATOR_KEY))).json()[0]["id"]
        conflict = await http.post(f"/api/v1/dlq/{message_id}/replay", headers=auth(OPERATOR_KEY))
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "STATE_CONFLICT"
        missing = await http.post("/api/v1/dlq/999999999/replay", headers=auth(OPERATOR_KEY))
        assert missing.status_code == 404


async def test_dead_letter_is_visible_then_replayed_and_still_poison():
    async with running_app() as (http, _app, _tenant):
        await http.post("/api/v1/events", json={**ORDER, "fault": "poison"},
                        headers={**auth(PRODUCER_KEY), **key(7)})
        await http.post("/api/v1/pipeline/tick", headers=auth(OPERATOR_KEY))
        dlq = (await http.get("/api/v1/dlq", headers=auth(AUDITOR_KEY))).json()
        assert len(dlq) == 1 and dlq[0]["dead_reason"] == "permanent_error"
        replay = await http.post(f"/api/v1/dlq/{dlq[0]['id']}/replay", headers=auth(OPERATOR_KEY))
        assert replay.status_code == 200 and replay.json()["replayed"] == 1
        await http.post("/api/v1/pipeline/tick", headers=auth(OPERATOR_KEY))
        assert len((await http.get("/api/v1/dlq", headers=auth(AUDITOR_KEY))).json()) == 1


async def test_other_tenant_cannot_see_or_replay_my_dead_letters():
    async with running_app() as (http, _app, _tenant):
        await http.post("/api/v1/events", json={**ORDER, "fault": "poison"},
                        headers={**auth(PRODUCER_KEY), **key(8)})
        await http.post("/api/v1/pipeline/tick", headers=auth(OPERATOR_KEY))
        mine = (await http.get("/api/v1/dlq", headers=auth(AUDITOR_KEY))).json()
        assert len(mine) == 1
        other = await http.get("/api/v1/dlq", headers=auth(OTHER_OPERATOR_KEY))
        assert other.json() == []
        stolen = await http.post(f"/api/v1/dlq/{mine[0]['id']}/replay", headers=auth(OTHER_OPERATOR_KEY))
        assert stolen.status_code == 404


async def test_openapi_has_summaries_tags_and_examples():
    async with running_app() as (http, _app, _tenant):
        spec = (await http.get("/openapi.json")).json()
        emit = spec["paths"]["/api/v1/events"]["post"]
        assert emit["summary"] and emit["tags"] == ["Events"]
        assert spec["components"]["schemas"]["EventIn"].get("examples")
        assert (await http.get("/docs")).status_code == 200


async def test_code_endpoint_serves_only_allowlisted_modules():
    async with running_app() as (http, _app, _tenant):
        ok = await http.get("/api/v1/code/consumer", headers=auth(AUDITOR_KEY))
        assert ok.status_code == 200 and "class Consumer" in ok.json()["source"]
        for name in ("config", "..%2Fconfig", "security", "%2Fetc%2Fpasswd"):
            denied = await http.get(f"/api/v1/code/{name}", headers=auth(AUDITOR_KEY))
            assert denied.status_code == 404, name
        assert "AUTH_KEYS" not in ok.text


async def test_operational_metrics_are_exported_after_a_pass():
    async with running_app() as (http, _app, _tenant):
        await http.post("/api/v1/events", json=ORDER, headers={**auth(PRODUCER_KEY), **key(9)})
        await http.post("/api/v1/pipeline/tick", headers=auth(OPERATOR_KEY))
        text = (await http.get("/metrics")).text
        assert "p24_deliveries_total" in text
        assert 'p24_deliveries_total{outcome="applied"}' in text
        assert "p24_relayed_events_total" in text
