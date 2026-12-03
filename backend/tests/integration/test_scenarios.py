"""Replayable scenarios: eval/scenarios.v1.json is sent through the HTTP API and checked against expected counts.

A transient fault fails once and is retried after its 1 s backoff. The test waits 1.1 s between the two
operator passes so the retry is due.
"""

import asyncio
import json
from pathlib import Path

import pytest

from tests.helpers import AUDITOR_KEY, OPERATOR_KEY, PRODUCER_KEY, auth, running_app

pytestmark = pytest.mark.db
SCENARIOS = json.loads((Path(__file__).resolve().parents[3] / "eval" / "scenarios.v1.json").read_text())


@pytest.mark.parametrize("scenario", SCENARIOS["scenarios"], ids=lambda s: s["id"])
async def test_scenario_produces_the_expected_counts(scenario):
    async with running_app(backoff_base_seconds=1.0) as (http, _app, _tenant):
        for index, step in enumerate(scenario["steps"]):
            body = {"event_type": step["event_type"], "correlation_id": f"{scenario['id']}-{index:04d}",
                    "purpose": f"Scenario {scenario['id']} step {index}", "payload": step["payload"],
                    "fault": step.get("fault", "none")}
            response = await http.post("/api/v1/events", json=body,
                                       headers={**auth(PRODUCER_KEY),
                                                "Idempotency-Key": f"{scenario['id']}-key-{index:04d}"})
            assert response.status_code == 202, response.text
        await http.post("/api/v1/pipeline/tick", headers=auth(OPERATOR_KEY))
        await asyncio.sleep(1.1)  # let any transient retry become visible
        await http.post("/api/v1/pipeline/tick", headers=auth(OPERATOR_KEY))
        status = (await http.get("/api/v1/pipeline/status", headers=auth(AUDITOR_KEY))).json()
        expect = scenario["expect"]
        assert status["effects"] == expect["effects"]
        assert status["dead_letters"] == expect["dead_letters"]
        if "retries_scheduled_min" in expect:
            assert status["retries_scheduled"] >= expect["retries_scheduled_min"]
        await http.post("/api/v1/dlq/replay", headers=auth(OPERATOR_KEY))
        await http.post("/api/v1/pipeline/tick", headers=auth(OPERATOR_KEY))
        after = (await http.get("/api/v1/pipeline/status", headers=auth(AUDITOR_KEY))).json()
        assert after["dead_letters"] == expect["dlq_after_replay"]
        assert after["effects"] == expect["effects"], "replay must never add an effect for an applied event"
