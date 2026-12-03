import type { DeliveryView, EventType, Fault, MessageState, PipelineStatus, Role, TickResult } from "./types";

export const EVENT_TYPES: EventType[] = ["order.created", "payment.failed", "inventory.low"];
export const FAULTS: Fault[] = ["none", "transient", "poison"];
export const FLOW_NODES = ["Producer", "Outbox", "Broker", "Consumer", "DLQ"] as const;
export type FlowNode = (typeof FLOW_NODES)[number];

/** Counts shown on each edge of the flow. Derived only from the server's status, never guessed. */
export interface FlowCounts {
  emitted: number;
  relayPending: number;
  inBroker: number;
  inFlight: number;
  applied: number;
  dead: number;
}

export function flowCounts(status: PipelineStatus | null): FlowCounts {
  if (!status) return { emitted: 0, relayPending: 0, inBroker: 0, inFlight: 0, applied: 0, dead: 0 };
  return {
    emitted: status.outbox_pending + status.outbox_published,
    relayPending: status.outbox_pending,
    inBroker: status.broker_ready + status.broker_leased,
    inFlight: status.broker_leased,
    applied: status.effects,
    dead: status.dead_letters,
  };
}

/** Whether a node should animate: busy when it is moving work, alert when it holds dead letters. */
export function nodeActivity(node: FlowNode, counts: FlowCounts): "idle" | "busy" | "alert" {
  switch (node) {
    case "Producer": return counts.emitted > 0 ? "busy" : "idle";
    case "Outbox": return counts.relayPending > 0 ? "busy" : "idle";
    case "Broker": return counts.inBroker > 0 ? "busy" : "idle";
    case "Consumer": return counts.inFlight > 0 ? "busy" : "idle";
    case "DLQ": return counts.dead > 0 ? "alert" : "idle";
  }
}

export function messageTone(state: MessageState): string {
  return `ev-state-${state}`;
}

export function dlqReasonLabel(reason: string | null): string {
  switch (reason) {
    case "permanent_error": return "Permanent error: never succeeds, replay will not fix it";
    case "max_attempts_exhausted": return "Retries exhausted: a replay may succeed if the dependency recovered";
    default: return reason ?? "Unknown";
  }
}

export function canEmit(role: Role | undefined): boolean {
  return role === "producer";
}

export function canOperate(role: Role | undefined): boolean {
  return role === "operator";
}

export function describeTick(result: TickResult | null): string {
  if (!result) return "No pass has run yet. The background loop runs every second.";
  if (result.relayed + result.leased === 0) return "Nothing waiting. Emit an event to watch it move.";
  const parts = [
    `relayed ${result.relayed}`,
    `delivered ${result.delivered}`,
    result.duplicates_suppressed ? `suppressed ${result.duplicates_suppressed} duplicate(s)` : "",
    result.retries_scheduled ? `scheduled ${result.retries_scheduled} retry` : "",
    result.dead_lettered ? `dead-lettered ${result.dead_lettered}` : "",
    result.ack_lost ? `lost ${result.ack_lost} ack(s), redelivery will dedupe` : "",
  ].filter(Boolean);
  return parts.join(", ") + ".";
}

export function outcomeLabel(outcome: DeliveryView["outcome"]): string {
  const labels: Record<string, string> = {
    applied: "applied once",
    duplicate_suppressed: "duplicate suppressed",
    retry_scheduled: "retry scheduled",
    dead_lettered: "dead-lettered",
    acked: "acknowledged",
    ack_lost: "ack lost (unknown outcome)",
  };
  return labels[outcome] ?? outcome;
}

export const PURPOSE_MIN = 5;
export const PURPOSE_MAX = 200;
const CORRELATION = /^[A-Za-z0-9_.:-]{8,64}$/;

/** Client-side pre-check only. The server re-validates every field against the contract. */
export function validateEmit(input: { purpose: string; correlationId: string; payloadText: string }): string | null {
  if (input.purpose.trim().length < PURPOSE_MIN || input.purpose.length > PURPOSE_MAX) {
    return `Purpose must be ${PURPOSE_MIN} to ${PURPOSE_MAX} characters`;
  }
  if (!CORRELATION.test(input.correlationId)) {
    return "Correlation ID must be 8 to 64 letters, digits, dots, colons, dashes or underscores";
  }
  try {
    const parsed: unknown = JSON.parse(input.payloadText);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      return "Payload must be a JSON object";
    }
  } catch {
    return "Payload is not valid JSON";
  }
  return null;
}

export function defaultPayload(eventType: EventType): string {
  const samples: Record<EventType, Record<string, unknown>> = {
    "order.created": { order_id: "ord-1042", amount_cents: 12500, currency: "USD" },
    "payment.failed": { order_id: "ord-1042", reason: "Card declined by issuer", attempt: 1 },
    "inventory.low": { sku: "SKU-100", on_hand: 3, threshold: 10 },
  };
  return JSON.stringify(samples[eventType], null, 2);
}

export const formatTime = (value: string) => new Date(value).toLocaleTimeString();
