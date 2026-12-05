# P24: Event-Driven Agent Integration

**Run path (Docker Compose, primary):** from this folder,

```bash
cp .env.example .env            # then replace each placeholder with a random value: openssl rand -hex 32
docker compose up --build -d
open http://127.0.0.1:5224      # paste P24_PRODUCER_KEY (or the operator / auditor key) from .env
curl -s http://127.0.0.1:5224/health/ready   # proxied to the API; {"status":"ready",...}
```

Stop with `docker compose down`. Reset data with `docker compose down -v`.

> **Verification status:** Docker Compose was **not run** in this build. The Docker engine did not respond
> (`docker info` failed), and the instructions forbid restarting it. The stack was verified natively instead:
> FastAPI on 127.0.0.1:8224, Vite preview on 127.0.0.1:5224, PostgreSQL 17 on 127.0.0.1:55448. The compose file
> parses as YAML and is not otherwise validated. See `docs/verification.md`.

## Screenshots

| | |
|---|---|
| ![Connect](docs/screenshots/01-connect.png) | ![Event flow](docs/screenshots/02-event-flow.png) |
| Connect with a role key | Live flow: producer, outbox, broker, consumer, DLQ, with counts |
| ![Dead letters](docs/screenshots/03-dead-letters.png) | ![Delivery log](docs/screenshots/04-delivery-log.png) |
| Dead letters with reasons and per-message replay | Consumer decisions and committed effects |
| ![Operator pass](docs/screenshots/05-operator-tick.png) | ![About](docs/screenshots/06-kb-about.png) |
| One operator pass now | Knowledge Base: About this Project |
| ![Code](docs/screenshots/07-kb-code-explained.png) | ![Tools](docs/screenshots/08-kb-tools.png) |
| Code Explained (allowlisted modules) | Tools & Frameworks |
| ![Glossary](docs/screenshots/09-kb-glossary.png) | ![API](docs/screenshots/10-kb-api-explorer.png) |
| Term Glossary | API Explorer (from the live OpenAPI) |
| ![Quiz](docs/screenshots/11-check-my-understanding.png) | ![Mobile](docs/screenshots/12-mobile-event-flow.png) |
| Check My Understanding (4 tracks, 7 questions each) | Phone width (390 px), no horizontal overflow |

## What it demonstrates
A producer writes a business change and an outbox row in **one transaction**. A relay publishes the row to a
broker. A consumer **claims each event ID once**, writes its effect in the same transaction, then acks. Failures
retry with **exponential backoff**. Permanent failures and exhausted retries go to a **dead-letter queue**, where
an operator can replay them. The UI animates the flow and shows counts.

```text
Producer -> [outbox_v1] -relay-> [broker: PostgreSQL | Azure Service Bus (optional)] -> Consumer
                                                                  |  transient: backoff, then retry
                                                                  v  permanent / exhausted
                                                                 DLQ  <- operator replay
```

Architecture, state table and retry policy: `docs/architecture.md`. Decisions: `docs/ADR/`.

## Local run without Docker (verification path)
Requirements: Python 3.11+, Node 22+, PostgreSQL 16 or 17 (TCP).

```bash
# backend (use a virtualenv outside any path containing a colon if your tooling refuses it)
cd backend && python3 -m venv .venv && . .venv/bin/activate && pip install -e ".[test]"
# add ".[test,azure]" to use the Azure Service Bus adapter (optional; not exercised against a live namespace)
export DATABASE_URL=postgresql+asyncpg://p24:<password>@127.0.0.1:5432/p24
export AUTH_KEYS='{"<producer key>":{"tenant_id":"learning-lab","caller_id":"producer-1","role":"producer"}, ...}'
uvicorn app.__main__:app --host 127.0.0.1 --port 8224

# frontend
cd frontend && npm ci && P24_API_URL=http://127.0.0.1:8224 npm run dev -- --port 5224
```

## Tests
```bash
# backend: needs an isolated database whose name starts with p24_test
export TEST_DATABASE_URL=postgresql+asyncpg://p24:<password>@127.0.0.1:5432/p24_test
cd backend && pytest -q                 # 97 tests: unit (49), integration (38), adversarial (10)
P24_SKIP_PROCESS_TESTS=1 pytest -q      # same, minus the OS-level SIGKILL test (for hosts without subprocess spawning)
pytest -q tests/integration/test_consumer_os_kill.py   # the SIGKILL test alone: starts and kills real processes

# frontend
cd frontend && npm test                 # Vitest: 15 tests (quiz tracks, flow logic)
node node_modules/typescript/bin/tsc --noEmit && npm run build
P24_PRODUCER_KEY=... node node_modules/@playwright/test/cli.js test          # browser smoke tests
P24_PRODUCER_KEY=... P24_OPERATOR_KEY=... node e2e/capture-screenshots.mjs  # refresh docs/screenshots
```

Vitest and the Vite dev server can fail when the path contains a colon. In that case run them from a
colon-free copy of `frontend/`.

## API
- Swagger UI: `/docs`. Raw OpenAPI: `/openapi.json`. Exported copy: `api/openapi.json`.
- Auth: `X-API-Key`. Roles: `producer` (emit), `operator` (tick, replay), `auditor` (read).
- Errors: `{"error": {"code", "message"}, "request_id"}`.
- Emit requires an `Idempotency-Key`. The same key and body return the original event (`replayed: true`).
  The same key with a different body returns `409 IDEMPOTENCY_CONFLICT`.

## Security
- Tenant and caller come from the API key, never from the request body. Unknown fields are rejected.
- Keys are compared in constant time. `.env` is gitignored. `.env.example` holds placeholders only.
- Payloads and purposes are untrusted data. Routing is by event type in code, not by text.
- Fault injection (`FAULTS_ENABLED`) is for the fixture. Turn it off in any shared environment.
- The threat model with tests per STRIDE category is in `security/threat-model.md`.

## Observability
- OpenTelemetry spans per stage (`pipeline.relay`, `pipeline.consume`) and Prometheus counters at `/metrics`.
- Queries: `observability/queries.md`. Jaeger is in compose on 127.0.0.1:16724. Traces were not inspected here.

## Azure
- `BROKER=azure_service_bus` selects `AzureServiceBusBroker`, which implements the full broker port on one Service
  Bus queue with the `azure-servicebus` SDK (`pip install -e ".[azure]"`). It is one file: `app/broker/azure_service_bus.py`.
- It differs from PostgreSQL in lease length, crash-redelivery counting, backoff atomicity and tenant scope.
  Tenant-scoped ticks and status return `501 BROKER_TENANT_SCOPE_UNSUPPORTED` on this adapter. The deviations are listed in
  `docs/ADR/0002-broker-adapter-azure-service-bus.md`.
- Its unit and integration tests use an in-memory fake SDK client, with no network. **Live Azure was not verified.**
- `deploy/azure/main.bicep` is a reviewed-but-unvalidated template. See `deploy/azure/README.md`.
- Fixture mode (offline, no paid calls, PostgreSQL broker) is the default.

## Troubleshooting
| Symptom | Cause and fix |
|---|---|
| `Set POSTGRES_PASSWORD in .env` | `.env` is missing or incomplete. Copy `.env.example` and fill every key. |
| API exits with `Every API key must be random` | A key is shorter than 32 characters or starts with `replace-`. Regenerate it. |
| UI says `401 AUTHENTICATION_REQUIRED` | Wrong or missing key. Use one from `.env`. |
| Emit button disabled | The key is not a producer key. Operators and auditors cannot emit. |
| "Run one pass now" disabled | Only the operator role can run a pass. |
| Events stay pending | The background loop is off (`AUTO_TICK_SECONDS=0`) and no operator pass ran. |
| `409 STATE_CONFLICT` on replay | The message is not dead. Replay only applies to dead letters. |
| Replayed message dead again | Expected for `permanent_error`: the payload is still invalid. Fix the producer. |
| `503 DEPENDENCY_UNAVAILABLE` on `/health/ready` | PostgreSQL is not reachable. Check `DATABASE_URL` and the database container. |
| Vitest fails with a path error | The workspace path contains a colon. Run Vitest from a colon-free copy. |

## Known limitations and deferred controls
- LangGraph is not used. Each handler is one deterministic step. No LLM is called.
- Azure Service Bus: implemented against a fake client only. Not run against a live namespace (ADR 0002).
- The OS-level kill test is skipped where subprocess spawning is unavailable. It is not run on Windows.
- Retry jitter is not implemented. Backoff is deterministic so tests can assert it.
- Ordering across events is not guaranteed. Handlers must tolerate reordering.
- Replay does not record the human actor. Add `actor` to the delivery log before production.
- No API-edge rate limiting, per-caller keys or PostgreSQL row-level security. These belong to the gateway and
  platform layers.
- Docker Compose was not run in this build. The UI and API were verified natively.
- No production certification. This is a learning build.

## Bind mounts replaced by build-time copies

Docker Desktop cannot bind-mount from a path containing a colon, so these mounts were replaced by copying the content into the image at build time. Runtime paths are unchanged.

- `tests` service: `./eval` is now baked into the test image at `/eval` (`backend/Dockerfile` test stage, via `additional_contexts`).

After editing these files, rebuild with `docker compose build <service>`.

<!-- COMPOSE_CI:START -->
## Portable Compose CI

The [Compose CI workflow](.github/workflows/compose-ci.yml) runs on pull requests,
pushes to `main`/`master`, and manual dispatch. It builds images, executes backend
and frontend tests, starts a fresh fixture stack, and checks readiness, OpenAPI
and Swagger through the UI proxy.
Browser scenarios are not part of this project's baseline CI gate.

Run the same checks from this project directory:

```bash
python3 .github/scripts/compose_ci.py --project-id p24
```

CI generates temporary credentials from `.env.example`; it does not read or
overwrite your `.env`. It removes only its own temporary Compose stack and volumes.
Safe summaries, redacted logs and available browser screenshots are written to
`ci-artifacts/` (git-ignored). No Azure credentials or paid model calls are required.

Workflow presence/configuration validation is not a hosted CI success claim,
live Azure verification or production certification.
<!-- COMPOSE_CI:END -->
