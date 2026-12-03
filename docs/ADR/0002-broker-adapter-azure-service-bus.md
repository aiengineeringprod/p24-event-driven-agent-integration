# ADR 0002: Broker adapters, with PostgreSQL by default and Azure Service Bus as an option

Status: accepted. The Azure adapter implements the full broker port and is covered by unit and integration
tests that use an in-memory fake client. It has not been run against a live namespace.

## Context
The relay and consumer must not depend on one vendor. The default must run offline with no paid calls.

## Decision
- `Broker` is an abstract port in `app/broker/base.py`. The relay and consumer use only that port.
- `PostgresBroker` is the default. Its messages live in `broker_messages_v1`, leasing uses
  `FOR UPDATE SKIP LOCKED`, and every transition is a compare-and-set on `(id, state, lease_owner)`.
- `AzureServiceBusBroker` (`app/broker/azure_service_bus.py`) implements every port method on one Service Bus
  queue with the official `azure-servicebus` SDK:
  - `publish` sends with `message_id = event_id`, so Service Bus duplicate detection drops repeats in its window.
  - `lease` receives in peek-lock mode. `ack` completes the lock. `dead_letter` dead-letters with a reason.
  - `nack` sends a scheduled copy with `attempts` in an application property, then completes the original.
    Once attempts are exhausted it dead-letters with `max_attempts_exhausted`.
  - `replay` re-sends dead-lettered messages of one tenant with a fresh attempt budget and completes them.
  - `count_states` reads queue runtime properties through the administration client.
- The adapter refuses to start without `AZURE_SERVICE_BUS_CONNECTION` (`BrokerNotConfigured`). It creates no SDK
  client at construction, so selecting it needs no network.
- `azure-servicebus` is an optional extra: `pip install -e ".[azure]"`. It is not in the default image.

## Deviations from the PostgreSQL semantics (stated, not hidden)
1. **Lease length.** A peek-lock lease lasts for the queue's `LockDuration`. The consumer's `lease_seconds` is not
   applied per receive.
2. **Crash redelivery and attempts.** When a consumer dies, Service Bus redelivers after the lock expires and
   dead-letters after the queue's `MaxDeliveryCount`. Those redeliveries do not advance our `attempts` counter.
   `sweep_expired` is therefore a no-op.
3. **Backoff is not atomic.** The retry copy is sent before the original is completed. A crash between the two
   leaves a duplicate. The consumer's `(consumer group, event_id)` claim suppresses it.
4. **Retry copies have their own message IDs** (`<event_id>#<attempt>`). Reusing `event_id` inside the
   duplicate-detection window would silently drop the retry.
5. **Tenant scope is refused, not emulated.** A queue cannot filter receives by tenant. Lease, count and
   tenant-scoped replay raise `TenantScopeNotSupported` (HTTP 501 `BROKER_TENANT_SCOPE_UNSUPPORTED`). Run the
   platform loop (tenant unset) on this adapter, or use the PostgreSQL broker for multi-tenant ticks.
6. **Publish cannot report duplicates.** `publish` returns `True`. The SDK does not say whether duplicate
   detection dropped a repeat. Consumers still deduplicate.
7. **No acked count.** Completed messages are removed, so `count_states` reports `acked: 0`. `ready` and `dead`
   come from runtime properties, which need a connection string with Manage rights.
8. **Outbox relay is not atomic with the send.** The relay sends inside the outbox transaction. If the commit fails
   after the send, the row is sent again. Service Bus duplicate detection and the consumer claim absorb that.
9. **Assumptions not checked live.** That a dead-lettered message keeps its sequence number (used for replay by ID),
   and that `ServiceBusMessage` and the receiver behave as the fake assumes, are unverified against Azure.

## Why the test evidence stops at the fake
`tests/unit/test_servicebus_adapter.py` runs the adapter against an in-memory fake of the SDK calls it makes
(14 tests: publish, lease, refused tenant scope, ack and lost lock, nack and retry, exhaustion, dead-letter,
malformed body, replay by tenant and by ID, count, close, factory). `tests/integration/test_servicebus_consumer.py`
runs the real consumer and relay over the fake, including a lost ack. The `ServiceBusMessage` constructor is the
real SDK class, so its arguments are checked. No test contacts a network.

## Consequences
- Fixture runs and the default test suite use PostgreSQL. The Azure path is exercised only through the fake.
- Live Azure was not reachable, so no Service Bus behaviour beyond the fake's contract is claimed.
- Before production, run the Azure path against a namespace with `MaxDeliveryCount`, `LockDuration` and duplicate
  detection set deliberately, and check deviations 1 to 9 against its behaviour.
