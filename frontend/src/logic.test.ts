import { describe, expect, test } from "vitest";
import {
  canEmit, canOperate, defaultPayload, describeTick, dlqReasonLabel, flowCounts, nodeActivity,
  outcomeLabel, validateEmit,
} from "./logic";
import type { PipelineStatus } from "./types";

const EMPTY: PipelineStatus = {
  broker: "postgres", outbox_pending: 0, outbox_published: 0, broker_ready: 0, broker_leased: 0,
  broker_acked: 0, dead_letters: 0, effects: 0, duplicates_suppressed: 0, retries_scheduled: 0,
};

describe("flow counts", () => {
  test("are all zero without a status", () => {
    expect(flowCounts(null).emitted).toBe(0);
  });

  test("derive every edge from the server status", () => {
    const counts = flowCounts({ ...EMPTY, outbox_pending: 2, outbox_published: 5, broker_ready: 1, broker_leased: 3, effects: 4, dead_letters: 1 });
    expect(counts).toEqual({ emitted: 7, relayPending: 2, inBroker: 4, inFlight: 3, applied: 4, dead: 1 });
  });

  test("animate only the nodes that hold work, and DLQ is an alert", () => {
    const idle = flowCounts(EMPTY);
    expect(nodeActivity("Broker", idle)).toBe("idle");
    expect(nodeActivity("DLQ", idle)).toBe("idle");
    const busy = flowCounts({ ...EMPTY, broker_leased: 1, dead_letters: 2 });
    expect(nodeActivity("Consumer", busy)).toBe("busy");
    expect(nodeActivity("DLQ", busy)).toBe("alert");
  });
});

describe("emit validation", () => {
  const good = { purpose: "Customer placed a paid order", correlationId: "checkout-7f3a9c21", payloadText: "{}" };

  test("accepts a well-formed request", () => {
    expect(validateEmit(good)).toBeNull();
  });

  test("purpose boundary is five characters", () => {
    expect(validateEmit({ ...good, purpose: "abcde" })).toBeNull();
    expect(validateEmit({ ...good, purpose: "abcd" })).toMatch(/Purpose/);
  });

  test("correlation ID must match the contract pattern and length", () => {
    expect(validateEmit({ ...good, correlationId: "short" })).toMatch(/Correlation/);
    expect(validateEmit({ ...good, correlationId: "has spaces here" })).toMatch(/Correlation/);
  });

  test("payload must be a JSON object, not an array, scalar or malformed text", () => {
    expect(validateEmit({ ...good, payloadText: "[1,2]" })).toMatch(/object/);
    expect(validateEmit({ ...good, payloadText: "42" })).toMatch(/object/);
    expect(validateEmit({ ...good, payloadText: "{oops" })).toMatch(/not valid JSON/);
  });

  test("default payloads are valid JSON objects for every event type", () => {
    for (const type of ["order.created", "payment.failed", "inventory.low"] as const) {
      expect(typeof JSON.parse(defaultPayload(type))).toBe("object");
    }
  });
});

describe("roles and labels", () => {
  test("only producers emit and only operators tick or replay", () => {
    expect(canEmit("producer")).toBe(true);
    expect(canEmit("auditor")).toBe(false);
    expect(canOperate("operator")).toBe(true);
    expect(canOperate("producer")).toBe(false);
    expect(canOperate(undefined)).toBe(false);
  });

  test("poison and exhausted DLQ reasons are explained differently", () => {
    expect(dlqReasonLabel("permanent_error")).toMatch(/never succeeds/);
    expect(dlqReasonLabel("max_attempts_exhausted")).toMatch(/Retries exhausted/);
  });

  test("duplicate suppression and ack loss are named for the reader", () => {
    expect(outcomeLabel("duplicate_suppressed")).toBe("duplicate suppressed");
    expect(outcomeLabel("ack_lost")).toMatch(/unknown outcome/);
  });

  test("tick description reports what happened, and says so when nothing did", () => {
    expect(describeTick(null)).toMatch(/No pass/);
    expect(describeTick({ relayed: 0, leased: 0, delivered: 0, duplicates_suppressed: 0, retries_scheduled: 0, dead_lettered: 0, ack_lost: 0 })).toMatch(/Nothing waiting/);
    expect(describeTick({ relayed: 2, leased: 2, delivered: 1, duplicates_suppressed: 1, retries_scheduled: 0, dead_lettered: 0, ack_lost: 0 })).toMatch(/suppressed 1/);
  });
});
