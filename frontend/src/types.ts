export type Role = "producer" | "operator" | "auditor";
export type EventType = "order.created" | "payment.failed" | "inventory.low";
export type Fault = "none" | "transient" | "poison";
export type MessageState = "ready" | "leased" | "acked" | "dead";

export interface Session {
  tenant_id: string;
  caller_id: string;
  role: Role;
  broker: string;
  version: string;
  faults_enabled: boolean;
}

export interface PipelineStatus {
  broker: string;
  outbox_pending: number;
  outbox_published: number;
  broker_ready: number;
  broker_leased: number;
  broker_acked: number;
  dead_letters: number;
  effects: number;
  duplicates_suppressed: number;
  retries_scheduled: number;
}

export interface TickResult {
  relayed: number;
  leased: number;
  delivered: number;
  duplicates_suppressed: number;
  retries_scheduled: number;
  dead_lettered: number;
  ack_lost: number;
}

export interface ReplayResult {
  replayed: number;
  message_ids: number[];
}

export interface MessageView {
  id: number;
  event_id: string;
  tenant_id: string;
  event_type: EventType;
  state: MessageState;
  attempts: number;
  max_attempts: number;
  visible_at: string;
  last_error: string | null;
  dead_reason: string | null;
  updated_at: string;
}

export interface EventView {
  event_id: string;
  event_type: EventType;
  schema_version: string;
  tenant_id: string;
  correlation_id: string;
  purpose: string;
  payload: Record<string, unknown>;
  fault: Fault;
  occurred_at: string;
  published_at: string | null;
  replayed: boolean;
}

export interface EffectView {
  id: string;
  event_id: string;
  consumer: string;
  kind: string;
  subject: string;
  agent: string;
  detail: Record<string, unknown>;
  created_at: string;
}

export interface DeliveryView {
  id: number;
  event_id: string;
  consumer: string;
  outcome: string;
  attempt: number;
  detail: string;
  created_at: string;
}

export interface ApiOperation {
  path: string;
  method: "get" | "post" | "delete";
  summary: string;
}
