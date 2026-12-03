export interface Question {
  prompt: string;
  options: string[];
  correct: number;
  explanation: string;
}

export const glossary: [string, string][] = [
  ["Transactional outbox", "A table written in the same transaction as the business change. The event exists if and only if the change committed."],
  ["Relay", "The process that moves unpublished outbox rows to the broker. It marks a row published in the same transaction, so a crash causes a resend, not a loss."],
  ["At-least-once delivery", "Every message is delivered one or more times. Duplicates are normal, so the consumer must tolerate them."],
  ["Idempotent consumer", "A consumer whose repeated delivery of the same event has the same effect as one delivery."],
  ["Event ID", "A unique identifier assigned when the event is recorded. The consumer deduplicates on it."],
  ["Dedup claim", "An INSERT into processed_events keyed by (consumer group, event ID). It succeeds once; a second attempt does nothing."],
  ["Lease", "A time-limited claim on a message. If the consumer dies, the lease expires and the message becomes deliverable again."],
  ["SKIP LOCKED", "A PostgreSQL clause that lets concurrent workers lease different rows without waiting on each other."],
  ["Ack", "Telling the broker a message is finished. If the ack is lost, the message is redelivered and the dedup claim absorbs it."],
  ["Backoff", "The growing delay between retries. Here it doubles per attempt and stops at a cap."],
  ["Dead-letter queue (DLQ)", "Where messages go after a permanent failure or after retries run out. They wait for inspection and replay."],
  ["Permanent error", "A failure that retrying cannot fix, such as a payload that breaks the contract. It goes straight to the DLQ."],
  ["Transient error", "A failure caused by a temporary dependency outage. It is retried with backoff."],
  ["Unknown outcome", "A write or ack whose result the caller cannot see, usually after a timeout or lost connection. Resolve it by key, never by guessing."],
  ["Effect", "A committed side effect written by a handler, such as a fulfilment task or a dunning notice. Effects carry unique keys."],
  ["Schema version", "The contract version on each event. A consumer rejects versions it does not understand, which sends them to the DLQ."],
  ["Broker port", "The interface the relay and consumer depend on. Adapters implement it: PostgreSQL by default, Azure Service Bus as an option."],
  ["Replay", "An operator action that returns DLQ messages to the ready state with a fresh attempt budget. Replay cannot repair a poison message."],
];

export const tools: [string, string, string][] = [
  ["PostgreSQL 16", "Holds the outbox, the broker table, the dedup claims and the effects in one transactional store.", "Storage"],
  ["SQLAlchemy 2 + asyncpg", "Async access with explicit SQL, so leasing and compare-and-set are visible and reviewable.", "Data"],
  ["FastAPI + Pydantic v2", "Typed routes and strict contracts. Unknown fields are rejected and OpenAPI is generated from the code.", "API"],
  ["Azure Service Bus (adapter)", "Optional broker for Azure. Publishes with message_id = event ID and consumes with the same idempotent handler. Not verified against a live namespace.", "Broker"],
  ["OpenTelemetry + Prometheus", "One span per pipeline stage, and counters for outcomes, ticks and relayed events.", "Observability"],
  ["React 19 + Vite", "The flow UI, with SVG and CSS animation that respects reduced motion.", "Frontend"],
  ["pytest + Vitest + Playwright", "Unit, integration and adversarial backend tests, frontend logic tests, and browser screenshots.", "Testing"],
  ["Docker Compose + nginx", "Brings up the database, API, UI and optional test services. nginx proxies /api to the backend.", "Runtime"],
];

export const quizzes: Record<string, Question[]> = {
  "About this Project": [
    {
      prompt: "What problem does this project solve that a plain 'publish after commit' call does not?",
      options: ["It makes events faster", "It keeps the business change and its event in step, so neither can exist without the other", "It removes the need for a database", "It guarantees exactly-once delivery over the network"],
      correct: 1,
      explanation: "The outbox writes the event in the same transaction as the change. A plain publish after commit can crash between the two steps and lose the event.",
    },
    {
      prompt: "Which claim does the project make about delivery semantics?",
      options: ["Exactly-once delivery across the network", "At-least-once delivery, with effects applied exactly once by the consumer", "At-most-once delivery, so duplicates never happen", "Ordered global delivery across all tenants"],
      correct: 1,
      explanation: "The broker can deliver a message more than once. The consumer's dedup claim and unique effect keys make the effect happen once.",
    },
    {
      prompt: "A payload has an unknown field named tenant_id. What does the API do?",
      options: ["It uses the field as the tenant", "It ignores the field silently", "It rejects the request with a validation error", "It stores the field and logs a warning"],
      correct: 2,
      explanation: "Tenant and caller come from the API key. Unknown fields are rejected, so a body can never choose its own tenant.",
    },
    {
      prompt: "Who is allowed to emit an event in this project?",
      options: ["Any authenticated key", "Only the producer role, and only with an Idempotency-Key", "Only the operator role", "Anyone who can reach the UI"],
      correct: 1,
      explanation: "POST /api/v1/events needs the producer role. Without an Idempotency-Key the request fails validation.",
    },
    {
      prompt: "What does the Azure Service Bus adapter do in this build?",
      options: ["Runs the full consumer loop against a live namespace", "Implements publish and consume behind the same broker port, tested with a fake client and not verified live", "Replaces PostgreSQL for all storage", "Is required for the default Docker run"],
      correct: 1,
      explanation: "Publish and consume are implemented behind the same broker port and tested with a fake client. The adapter was not run against a live Azure namespace.",
    },
    {
      prompt: "Why is fault injection rejected when FAULTS_ENABLED is false?",
      options: ["It slows the pipeline", "Simulated failures must never be reachable in a shared environment", "It is a database limitation", "It only affects the UI"],
      correct: 1,
      explanation: "Fault modes exist to demonstrate retries and the DLQ on the learning fixture. They are refused elsewhere.",
    },
    {
      prompt: "Which part of the flow animates in the UI?",
      options: ["Nothing; the UI polls a static page", "Producer, outbox, broker, consumer and DLQ, with counts from the live status", "Only the browser's loading spinner", "The model's reasoning tokens"],
      correct: 1,
      explanation: "The flow reads the server's counts on every poll. Each node animates only when it holds work.",
    },
  ],
  "Outbox and Relay": [
    {
      prompt: "What is written in the same transaction as the producer's business change?",
      options: ["Nothing; the event is sent afterwards", "The outbox row for the event", "A log line", "A cache entry"],
      correct: 1,
      explanation: "The outbox row is inserted in the same transaction as the domain change, so both commit or neither does.",
    },
    {
      prompt: "The relay crashes after sending to the broker but before marking the outbox row published. What happens?",
      options: ["The event is lost", "The event is sent again on the next pass, and the broker dedups on event ID", "The producer must re-emit", "The consumer fails permanently"],
      correct: 1,
      explanation: "The row stays unpublished, so it is relayed again. The broker rejects the second copy with the same event ID.",
    },
    {
      prompt: "Why does the relay lock outbox rows with FOR UPDATE SKIP LOCKED?",
      options: ["To make the relay single-threaded forever", "So several relays can run without double-publishing the same row at the same time", "To delete rows", "To encrypt the payload"],
      correct: 1,
      explanation: "SKIP LOCKED lets concurrent relays take different rows. Each row is handled by one relay at a time.",
    },
    {
      prompt: "A request with the same Idempotency-Key and body is sent twice. What is returned the second time?",
      options: ["A new event with a new ID", "The original event, flagged as replayed, with status 200", "An error 500", "Nothing, the request is dropped silently"],
      correct: 1,
      explanation: "The key and fingerprint match the stored row, so the original event is returned with replayed set to true.",
    },
    {
      prompt: "The same Idempotency-Key is reused with a different body. What happens?",
      options: ["The new body overwrites the old one", "409 IDEMPOTENCY_CONFLICT", "Both events are stored", "The request is queued for review"],
      correct: 1,
      explanation: "The stored fingerprint differs from the new body, so the server refuses instead of guessing which one is intended.",
    },
    {
      prompt: "Why is the outbox ordered by occurred_at and event_id?",
      options: ["For decoration", "For a stable, predictable relay order within each pass", "To sort by tenant", "Because PostgreSQL requires it"],
      correct: 1,
      explanation: "A deterministic order makes relay passes reproducible in tests and easier to reason about in the UI.",
    },
    {
      prompt: "What does the relay do for a tenant-scoped tick?",
      options: ["It relays every tenant's rows", "It relays only the caller's tenant rows", "It relays nothing until the background loop runs", "It deletes the other tenants' rows"],
      correct: 1,
      explanation: "The operator tick is tenant-scoped, which keeps one tenant's activity out of another tenant's counts.",
    },
  ],
  "Idempotent Consumers": [
    {
      prompt: "What makes a duplicate delivery harmless in the consumer?",
      options: ["The message is shorter", "A dedup claim keyed by consumer group and event ID, written in the same transaction as the effects", "The UI hides the second copy", "The handler sleeps"],
      correct: 1,
      explanation: "The claim and the effects commit together. A second delivery finds the claim and writes no effect.",
    },
    {
      prompt: "The consumer commits the effect, then crashes before acking. What happens after the lease expires?",
      options: ["The effect is applied again", "The message is redelivered, the claim finds the earlier commit, and only an ack is written", "The message goes to the DLQ as a poison message", "The whole batch is rolled back"],
      correct: 1,
      explanation: "This is the case the crash test covers. The redelivered message is reported as a duplicate and acknowledged without a second effect.",
    },
    {
      prompt: "Why is there a unique key on effects as well as the dedup claim?",
      options: ["It is redundant and harmful", "A second line of defence: even a bug in the claim cannot create two identical effects", "It stores the payload", "It is required by asyncpg"],
      correct: 1,
      explanation: "Defence in depth. The effect key is tenant, consumer, event and effect kind, so a second identical effect is rejected by the database.",
    },
    {
      prompt: "Why does the handler run before the transaction and write nothing itself?",
      options: ["Handlers cannot access the database", "So a handler cannot cause a partial or duplicate effect; the consumer writes its proposals atomically", "To make handlers faster", "Because Python requires it"],
      correct: 1,
      explanation: "The handler is a pure function that returns proposals. The consumer persists them with the claim, so partial writes cannot happen.",
    },
    {
      prompt: "An ack is lost after a successful commit. Which outcome does the delivery log record on redelivery?",
      options: ["applied, twice", "duplicate_suppressed", "dead_lettered", "retry_scheduled"],
      correct: 1,
      explanation: "The redelivered event is found in processed_events, so the log records duplicate_suppressed and no second effect is written.",
    },
    {
      prompt: "Why is the consumer's dedup key scoped to the consumer group rather than the event alone?",
      options: ["It is not scoped", "Different consumer groups may each apply the same event once, independently", "To hide events from auditors", "To speed up lookups by tenant"],
      correct: 1,
      explanation: "Each group tracks its own processed events, so two groups can each act on one event without suppressing each other.",
    },
    {
      prompt: "Which statement about replay is correct?",
      options: ["Replay always produces a new effect", "Replay of a message whose effect already committed is acknowledged as a duplicate", "Replay deletes the effects", "Replay is impossible for permanent errors"],
      correct: 1,
      explanation: "Replay returns a message to the ready state. If the claim already exists, the consumer suppresses the duplicate instead of applying it again.",
    },
  ],
  "Retries, DLQ and Failure Modes": [
    {
      prompt: "A transient dependency outage happens on the first attempt. What is the next step?",
      options: ["Immediate dead-lettering", "A retry after the backoff, with attempts counted", "The event is deleted", "The producer is notified and must re-emit"],
      correct: 1,
      explanation: "Transient errors are scheduled for retry with exponential backoff until the attempt limit is reached.",
    },
    {
      prompt: "With a base of 1 second and a cap of 60, what are the delays after attempts 1, 2, 3 and 7?",
      options: ["1, 2, 3, 7 seconds", "1, 2, 4 and 60 seconds", "1, 1, 1 and 1 second", "60, 60, 60 and 60 seconds"],
      correct: 1,
      explanation: "The delay doubles from the base: 1, 2, 4, then 64 is capped at 60. Attempt 7 therefore waits the cap.",
    },
    {
      prompt: "When does a message go to the DLQ with max_attempts_exhausted?",
      options: ["On the first permanent error", "When its attempts reach the configured maximum after failing", "When a human clicks a button", "When the broker is restarted"],
      correct: 1,
      explanation: "Once attempts reach the limit after a failure, the message is dead-lettered and kept for inspection.",
    },
    {
      prompt: "A poison message is replayed. What should happen?",
      options: ["It succeeds on the next pass", "It fails permanently again and returns to the DLQ", "It is deleted automatically", "It is applied with a warning"],
      correct: 1,
      explanation: "Replay resets the attempt budget but cannot change the payload. A permanent error fails again, which is the lesson of the poison fault.",
    },
    {
      prompt: "A handler exceeds its deadline. How is this classified?",
      options: ["Permanent, straight to the DLQ", "A retryable timeout, with the transaction rolled back", "Ignored, because the handler is still running", "A successful delivery"],
      correct: 1,
      explanation: "The deadline wraps the processing. A timeout cancels the transaction, so no partial effect is kept, and the message is retried.",
    },
    {
      prompt: "What is an unknown outcome in this system?",
      options: ["A message with an unknown tenant", "A write or ack whose result is unclear, resolved by the dedup claim on redelivery", "An unknown event type", "A handler that returns nothing"],
      correct: 1,
      explanation: "When the ack is lost, the consumer cannot tell whether it landed. Redelivery plus the claim makes the outcome safe either way.",
    },
    {
      prompt: "Why does the DLQ keep the failed message instead of discarding it?",
      options: ["Storage is free", "Operators can inspect the reason and replay it after the cause is fixed, and the audit trail stays intact", "The broker requires it", "It improves latency"],
      correct: 1,
      explanation: "A DLQ is for inspection and controlled replay. Discarding would lose evidence and the chance to recover.",
    },
  ],
};
