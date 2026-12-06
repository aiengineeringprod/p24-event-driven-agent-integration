# Verification

## Current fixture container release (2026-12-06)

[Source-matched report](../../../quality/ci-checks/p24-browser-release/results.json):
**97 backend / 16 frontend / 2 browser tests passed, zero skipped**.
Compose configuration, runtime/test image builds, readiness, OpenAPI/Swagger,
browser scenarios and cleanup passed. Twelve fresh README-linked screenshots
are persisted in `docs/screenshots/`.

The test image installs the declared Azure extra: all sixteen fake-SDK adapter
tests run instead of skipping. The OS-level consumer crash/restart test also runs.
A component regression covers the repaired Knowledge Base icon mapping.
CI exports the learning-lab producer credential alongside its operator credential.

The existing screenshot harness is a required suite hook. It checks the documented
HTTP 202 emit response, verifies that its own transient event is retried and applied
and its own poison event reaches the DLQ, exercises per-message operator replay
and a manual pipeline pass, loads live code/API views and enforces at most 1px
mobile overflow. The two browser tests check bottom-menu order and grade seven
answers using the quiz score rather than the retained event notice.
The harness is not counted as an additional test.

Failed-attempt reports/logs are retained. They exposed missing SDK dependencies
and screenshot/test assumptions about response status, operator landing page,
status selectors and the mobile-hidden sidebar. All owned stacks and volumes
were removed; existing databases were untouched.

Repeat from this project:

```bash
python3 .github/scripts/compose_ci.py --project-id p24 --browser
```

This is an isolated working-tree PostgreSQL-broker fixture run, not hosted Actions,
clean-checkout reproduction, live Azure Service Bus or independent acceptance.
Historical native measurements below were not rerun.

## Historical native verification

Environment: macOS (Darwin 27.2), Python 3.14, Node 26, PostgreSQL 17.11 (Homebrew, TCP 127.0.0.1:55448, project
databases `p24` and `p24_test`). Docker: `docker info` did not respond. It was not restarted, so Compose was not run.

## Latest backend pass: Azure Service Bus adapter and OS-level kill test

What changed:
- `backend/app/broker/azure_service_bus.py` now implements the full `Broker` port on one Service Bus queue with the
  official `azure-servicebus` SDK. It was a publish-only stub before. The `azure` extra in `pyproject.toml` was already
  declared and is unchanged. Deviations: `docs/ADR/0002-broker-adapter-azure-service-bus.md`.
- `Broker.close()` (default no-op) is called on app shutdown. The Azure adapter closes its SDK handles there.
- `tests/unit/test_servicebus_adapter.py` (14 tests) runs the adapter against an in-memory fake of the SDK calls it
  makes. The real `ServiceBusMessage` class is used. No network. The module skips, not fails, without the `azure` extra.
- `tests/integration/test_servicebus_consumer.py` (2 tests) runs the real consumer and relay over that fake. One test
  covers a lost ack and the redelivery that follows.
- `tests/integration/test_consumer_os_kill.py` (1 test) is the OS-level kill test. `tests/integration/crash_worker.py`
  runs one consumer pass in a separate process and prints one JSON line per checkpoint. The parent stops it after the
  third commit, before that message's ack, with SIGKILL. A second process, started after the leases expire, must
  finish the batch. The test asserts exactly one effect per event and one `duplicate_suppressed` log row. It is marked
  `process`. It is skipped when spawning is unavailable, without SIGKILL, or with `P24_SKIP_PROCESS_TESTS=1`.
- The in-process kill test (`test_consumer_stops_mid_batch_and_restart_causes_no_duplicate_effects`) is kept.

Environment for this pass: macOS, Python 3.14 in a virtualenv under the session scratchpad, and a scratch PostgreSQL
17.11 cluster on 127.0.0.1:55432 with database `p24_test_run1`. The port was checked free before binding. The cluster
was started and stopped by this pass. It is separate from any other database. Docker Compose was not run and no
compose services were touched.

| Run | Command | Result |
|---|---|---|
| Baseline before changes | `pytest tests` (same scratch database) | 80 passed |
| Unit, new Azure tests included | `pytest tests/unit` | 49 passed |
| New Azure integration (fake SDK) | `pytest tests/integration/test_servicebus_consumer.py` | 2 passed |
| OS-level SIGKILL test, 5 repeats | `pytest tests/integration/test_consumer_os_kill.py` | 5 of 5 runs passed |
| Skip path | `P24_SKIP_PROCESS_TESTS=1 pytest tests/integration/test_consumer_os_kill.py` | 1 skipped |
| Default install, no `azure` extra | `pytest tests` in a venv with only the base and test deps | 81 passed, 2 modules skipped (the two Azure modules) |
| Lint | `ruff check app tests` | pass |
| **Full suite** | `pytest tests` | **97 passed, 0 failed** (unit 49, integration 38, adversarial 10) |

## Results

| Check | Command | Result |
|---|---|---|
| Backend unit | `pytest tests/unit` | 49 passed |
| Backend integration (incl. kill-mid-batch in-process and OS-level, Azure fake, scenarios, metrics) | `pytest tests/integration` | 38 passed |
| Backend adversarial | `pytest tests/adversarial` | 10 passed |
| **Backend total** | `pytest tests` | **97 passed, 0 failed** |
| Frontend types | `tsc --noEmit` | pass |
| Frontend unit (Vitest, from a colon-free mirror) | `vitest run` | **15 passed, 0 failed** (2 files) |
| Frontend production build | `npm run build` | pass (tsc + Vite) |
| Browser smoke (Playwright, against the running stack) | `node node_modules/@playwright/test/cli.js test` | **2 passed** |
| Screenshots | `node e2e/capture-screenshots.mjs` | **12 captured** in `docs/screenshots/` |
| Phone width overflow | captured in the screenshot script | 0 px horizontal overflow at 390 px |
| OpenAPI export | `GET /openapi.json` to `api/openapi.json` | 14 paths, 15 operations, all tagged and summarised |
| Compose file | YAML parse only | parses; **`docker compose config` and `up` were not run** |

The Vitest run used a copy of `frontend/` under the project's scratchpad (colon-free path), per the
instructions. The backend ran with a virtualenv outside the project for the same reason.

## Acceptance criteria (PRD section 12)

| # | Criterion | Evidence | Status |
|---|---|---|---|
| 1 | Setup and execution work from a clean checkout using documented commands | README run paths. Native: API and UI started with the documented commands, `/health/ready` 200. Compose: not run. | **Partly verified.** Compose not run. |
| 2 | API contracts and configuration are versioned | `schema_version` is a literal `"1"`; unknown versions rejected (`test_unsupported_schema_version_is_rejected`) and dead-lettered at consume (`test_message_with_an_unknown_schema_version_is_dead_lettered`). `api/openapi.json`, `.env.example`, `deploy/init.sql` generated from code. | Verified |
| 3 | At least 10 positive, negative and boundary test cases | Positive: `test_valid_order_created_is_normalised`, `test_happy_path_applies_once_and_acks`, `test_end_to_end_emit_tick_and_read_models`. Boundary: `test_amount_boundaries_reject_out_of_range` (0, -1, 10,000,001), `test_amount_upper_boundary_is_accepted`, `test_purpose_boundary_is_five_characters`, `test_exhaustion_boundary_at_max_attempts`. Negative: `test_unknown_top_level_field_is_rejected`, `test_unknown_currency_is_rejected`, `test_emit_requires_an_idempotency_key`, `test_malformed_json_is_a_validation_error_not_a_crash`. | Verified (more than 10) |
| 4 | Authorization and tenant isolation tests pass | `test_missing_or_unknown_key_returns_401_with_error_envelope`, `test_auditor_cannot_emit_and_producer_cannot_tick`, `test_body_cannot_set_the_tenant`, `test_forged_tenant_header_is_ignored_and_key_decides_tenant`, `test_other_tenant_cannot_see_or_replay_my_dead_letters`, `test_one_tenant_pass_never_touches_another_tenants_messages`, `test_a_message_stored_with_a_foreign_payload_cannot_change_the_tenant_of_effects` | Verified |
| 5 | Timeout, retry and unknown-outcome behaviour is demonstrated | Retry with backoff: `test_transient_failure_retries_with_exponential_backoff`. Exhaustion to DLQ: `test_exhausted_retries_land_in_the_dlq`. Deadline timeout: `test_handler_deadline_is_a_retryable_timeout`. Unknown outcome (lost ack): `test_lost_ack_is_an_unknown_outcome_resolved_by_dedup`. Relay failure before commit: `test_relay_that_fails_before_commit_is_retried_without_duplicates`. | Verified |
| 6 | Traces and operational metrics are queryable | `/metrics` exports `p24_deliveries_total{outcome}`, `p24_relayed_events_total`, asserted by `test_operational_metrics_are_exported_after_a_pass`. Pipeline spans are created in code. Queries in `observability/queries.md`. | Partly verified: metrics yes; spans not inspected in a backend (Jaeger not run). |
| 7 | README includes architecture, local run, test, security and troubleshooting | `README.md` sections; `docs/architecture.md`; `security/threat-model.md`. | Verified (document review) |
| 8 | Known limitations and deferred production controls are documented | README "Known limitations", `docs/ADR/0002`, threat-model "Residual risks". | Verified (document review) |

## PRD functional requirements and the brief

| Requirement | Test or evidence |
|---|---|
| FR1 validated request with tenant, caller, purpose, correlation | `test_valid_order_created_is_normalised`; `test_correlation_id_rejects_spaces_and_control_characters` |
| FR2 explicit, versioned contracts | `contracts.py`; see criterion 2 |
| FR3 validate model or external proposals before use | `test_handler_output_is_limited_to_the_proposal_contract`; `test_payload_that_violates_the_contract_is_permanent_not_transient` |
| FR4 deadlines, retry limits, cancellation | `test_handler_deadline_is_a_retryable_timeout`; `test_exhausted_retries_land_in_the_dlq`; `test_backoff_doubles_and_respects_the_cap` |
| FR5 persist idempotency, recovery, audit state | `test_redelivered_duplicate_is_suppressed_with_no_second_effect`; `test_same_key_and_body_is_an_idempotent_replay`; `test_consumer_stops_mid_batch_and_restart_causes_no_duplicate_effects` |
| FR6 structured result and actionable errors | `test_replay_returns_404_for_unknown_and_409_for_non_dead_messages`; error envelope in `test_missing_or_unknown_key_returns_401_with_error_envelope` |
| FR7 health, readiness, metrics | `test_health_endpoints_are_public_and_ready_checks_the_database`; metrics test |
| FR8 deterministic fixtures and replayable scenarios | `eval/scenarios.v1.json` run by `test_scenario_produces_the_expected_counts` (3 scenarios) |

## Brief-specific requirements

| Requirement | Evidence |
|---|---|
| Transactional outbox in PostgreSQL | `record_event` writes `outbox_v1` and `domain_changes_v1` in one transaction; `test_accepted_event_writes_outbox_row_and_domain_change_together` |
| Consumer with idempotent handling (dedup by event ID) | `processed_events_v1` claim; `test_redelivered_duplicate_is_suppressed_with_no_second_effect` |
| Dead-letter queue | `test_poison_message_goes_to_dlq_and_replay_does_not_fix_it`; `test_dead_letter_is_visible_then_replayed_and_still_poison` |
| Retries with backoff | `test_transient_failure_retries_with_exponential_backoff` |
| Broker is an adapter; PostgreSQL default; Azure documented | `app/broker/base.py` port; `postgres.py`; `azure_service_bus.py` (full port over the SDK, tested with a fake client, not live); ADR 0002; `test_azure_adapter_refuses_to_start_without_a_connection_string`; `tests/unit/test_servicebus_adapter.py` |
| One file per consumer or handler | `app/handlers/order_created.py`, `payment_failed.py`, `inventory_low.py` |
| UI shows animated flow with counts and replay | `Flow.tsx`; `Dead Letters` page; screenshots 02 and 03 |
| **Kill the consumer mid-batch, no duplicate effects** | In-process: `test_consumer_stops_mid_batch_and_restart_causes_no_duplicate_effects` (exception after commit, before ack, batch of 5). OS-level: `test_sigkill_mid_batch_then_restart_applies_each_event_exactly_once` (real SIGKILL of a subprocess, then a second process). Both: 5 effects, 5 unique keys, one duplicate suppressed. |

## Not verified (explicit list)
1. **Docker Compose was not run.** `docker compose config` and `up --build -d` were not executed. Docker did not respond.
2. **Azure was not reached.** No Service Bus, Container Apps, PostgreSQL Flexible Server or Bicep validation or deployment. `deploy/azure/main.bicep` is not compiled.
3. **Azure Service Bus is not verified live.** The full adapter is tested only against an in-memory fake of the SDK. No namespace was reached, so the assumptions in ADR 0002 (deviation 9) are unchecked.
4. **Performance and load were not measured.** No p50/p95/p99 latency, throughput or load test, as PRD section 11 asks.
5. **Jaeger traces were not inspected.** Spans are created in code; the OTLP exporter was not connected to a collector.
6. **The Bicep template and the compose `tests` profile were not run.**
7. **Recovery from a real process kill** is covered by `test_consumer_os_kill.py` (SIGKILL of a real process). It runs on POSIX with subprocess spawning. It was not run on Windows, and the in-process variant is still the only one that runs where spawning is blocked. Crash points are the after-commit and before-ack checkpoints only. Power loss and network partitions were not simulated.
8. **Fixture-only:** no LLM is used, so model-variability and prompt-injection behaviour against a live model are not covered.
9. **Playwright ran against the native stack** (Vite preview on 5224, FastAPI on 8224), not the nginx container.
10. **Postgres version:** the native run used PostgreSQL 17. The compose file pins 16 (`postgres:16-alpine`). Only the 16 image would be exercised by Compose.
