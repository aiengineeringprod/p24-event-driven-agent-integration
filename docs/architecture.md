# Architecture

## Components
```text
 Producer (HTTP, producer key)
     |  one transaction: domain_changes_v1 + outbox_v1
     v
 PostgreSQL outbox_v1 --relay (SKIP LOCKED, same-tx mark published)--> Broker port
                                                                        |  PostgresBroker: broker_messages_v1
                                                                        |  (or AzureServiceBusBroker: one SB queue)
                                                                        v
 Consumer (lease, claim, effects, ack, retry, DLQ) --> effects_v1, processed_events_v1, delivery_log_v1
     |  transient: nack + backoff          permanent / exhausted: dead letter
     v                                                  |
 Operator: tick, replay --------------------------------+
```

## Message states
`ready` -> `leased` (attempts +1) -> `acked`, or `ready` again after backoff, or `dead` with a reason.
Expired leases are redelivered. A lease that expires with no attempts left is swept to `dead`.

| From | Event | To |
|---|---|---|
| ready | lease | leased |
| leased | ack (lease still held) | acked |
| leased | nack, attempts < max | ready (visible after backoff) |
| leased | nack, attempts >= max | dead (max_attempts_exhausted) |
| leased | permanent error | dead (permanent_error) |
| leased, lease expired, attempts >= max | sweep | dead (max_attempts_exhausted) |
| dead | replay | ready (attempts reset to 0) |

## Retry policy
Delay after failed attempt `n` is `min(cap, base * 2^(n-1))`. Defaults: base 1 s, cap 60 s, max 4 attempts.
A handler deadline (default 5 s) wraps processing; a timeout is retryable.

## Delivery semantics
At-least-once. The consumer decides with a claim keyed by `(consumer group, event_id)`. A duplicate writes no
effect and is acknowledged. See `docs/ADR/0001-transactional-outbox-and-idempotent-consumer.md`.

## Broker adapters
Both adapters implement the same `Broker` port. The consumer and relay do not know which one is in use.

| | PostgreSQL (default) | Azure Service Bus (optional extra) |
|---|---|---|
| Selected by | `BROKER=postgres` | `BROKER=azure_service_bus` plus `AZURE_SERVICE_BUS_CONNECTION` |
| Publish | row in `broker_messages_v1`, same transaction as the outbox mark | send with `message_id = event_id` |
| Lease, ack | `FOR UPDATE SKIP LOCKED`, compare-and-set | peek-lock receive, complete |
| Retry | state back to `ready` with `visible_at` | scheduled copy (`<event_id>#<attempt>`), then complete the original |
| Lease length | `lease_seconds` per lease | the queue's `LockDuration` |
| Expired leases | swept to `dead` at attempts exhausted | Service Bus redelivers; `MaxDeliveryCount` dead-letters |
| Tenant-scoped ticks and status | supported | HTTP 501 `BROKER_TENANT_SCOPE_UNSUPPORTED` |
| Acked count | exact | not reported (0) |
| Verified | the full test suite, against PostgreSQL 17 | fake SDK client only. No live Azure. |

The deviations, with reasons, are in `docs/ADR/0002-broker-adapter-azure-service-bus.md`.
Two tests that matter for the adapter contract: `tests/integration/test_servicebus_consumer.py` (a lost ack is
suppressed on redelivery) and `tests/unit/test_servicebus_adapter.py` (retry and exhaustion).

## Process-level crash evidence
The consumer's crash safety is tested at two levels:
- In-process: `test_consumer_stops_mid_batch_and_restart_causes_no_duplicate_effects` raises an exception after a
  commit and before an ack. The process survives, which is what makes that test cheap.
- OS-level: `tests/integration/test_consumer_os_kill.py` starts `tests/integration/crash_worker.py` as a separate
  process, waits until the third message has committed and not yet been acked, then sends SIGKILL. A second
  process started after the leases expire must apply the remaining two messages and suppress the third. The test
  asserts exactly one effect per event. It is marked `process`. It is skipped, not failed, when subprocess spawning
  is unavailable, on platforms without SIGKILL, or with `P24_SKIP_PROCESS_TESTS=1`. It needs `TEST_DATABASE_URL`
  like the other `db` tests.

## Tenancy
Tenant and caller come from the API key. Every read and every tick filter by tenant. Background ticks
process all tenants and are used only by the platform loop.

## Modules
| Area | Files |
|---|---|
| Contracts | `app/contracts.py` |
| Outbox and relay | `app/outbox.py` |
| Consumer | `app/consumer.py`, `app/retry.py` |
| Handlers (one per event type) | `app/handlers/*.py`, registry in `app/handlers/__init__.py` |
| Broker adapters | `app/broker/base.py`, `postgres.py`, `azure_service_bus.py` (optional extra `azure`) |
| Orchestration and read models | `app/pipeline.py` |
| HTTP | `app/main.py`, `app/security.py`, `app/errors.py` |
| Observability | `app/telemetry.py` (spans and Prometheus counters) |

## Not in this build
LangGraph is not used. Each handler is a single deterministic step, so a graph adds nothing yet.
No LLM is called. Ingestion and pgvector are not needed for this PRD.
