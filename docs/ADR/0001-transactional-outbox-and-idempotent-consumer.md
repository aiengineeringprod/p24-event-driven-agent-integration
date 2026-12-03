# ADR 0001: Transactional outbox and idempotent consumer

Status: accepted (learning build)

## Context
Agent workflows must start from business events without losing them and without starting twice.
A producer that publishes after commit can crash in between and lose the event. A broker that
redelivers after a lost ack can apply the same event twice.

## Decision
1. The producer writes its domain change and an `outbox_v1` row in one transaction.
2. A relay moves unpublished rows to the broker and marks them published in the same transaction.
   A crash before commit causes a resend. The broker rejects a second message with the same `event_id`.
3. The consumer claims `(consumer group, event_id)` in `processed_events_v1`, writes its effects in the
   same transaction, commits, and only then acks. The claim and the effects are atomic.
4. Effects carry a unique `(tenant, effect_key)` as a second line of defence.
5. Handlers are pure functions that return validated proposals. They do no I/O.
6. Retries use exponential backoff with a cap. Permanent errors and exhausted attempts go to the DLQ.
   Replay resets attempts and cannot repair a poison payload.

## Consequences
- Delivery is at-least-once. Duplicates are normal and are reported as `duplicate_suppressed`.
- The ack is a separate transaction, so a lost ack is an unknown outcome. It is resolved by the claim.
- Ordering is not guaranteed across events. Each handler must tolerate reordering. Deferred.
- The relay sends inside a database transaction. The Azure adapter cannot join that transaction, so it
  depends on Service Bus duplicate detection plus consumer dedup (see ADR 0002).

## Alternatives rejected
- Publish after commit: loses events on crash.
- Exactly-once broker claims: not available across the network, so not designed for.
- Dedup only at the broker: not sufficient, because a broker's dedup window is finite.
