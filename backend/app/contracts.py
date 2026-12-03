"""Versioned event contracts. Strict models: unknown fields are rejected.

Tenant and caller identity are never accepted from a request body. They come from the API key.
"""

import hashlib
import json
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "1"
MAX_PAYLOAD_BYTES = 4096
MESSAGE_STATES = ("ready", "leased", "acked", "dead")


class Role(StrEnum):
    producer = "producer"
    operator = "operator"
    auditor = "auditor"


class Principal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: str = Field(min_length=1, max_length=80)
    caller_id: str = Field(min_length=1, max_length=80)
    role: Role


class EventType(StrEnum):
    order_created = "order.created"
    payment_failed = "payment.failed"
    inventory_low = "inventory.low"


class Fault(StrEnum):
    """Fixture-only fault injection. Rejected at ingestion when FAULTS_ENABLED is false."""

    none = "none"
    transient = "transient"
    poison = "poison"


class OrderCreatedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    amount_cents: int = Field(gt=0, le=10_000_000)
    currency: Literal["USD", "EUR", "GBP"]


class PaymentFailedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")
    reason: str = Field(min_length=3, max_length=200)
    attempt: int = Field(ge=1, le=10)


class InventoryLowPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku: str = Field(pattern=r"^[A-Z0-9-]{3,20}$")
    on_hand: int = Field(ge=0, le=100_000)
    threshold: int = Field(ge=0, le=100_000)


PAYLOAD_MODELS: dict[EventType, type[BaseModel]] = {
    EventType.order_created: OrderCreatedPayload,
    EventType.payment_failed: PaymentFailedPayload,
    EventType.inventory_low: InventoryLowPayload,
}

# Contract versions this consumer understands. An unknown version is a permanent failure (DLQ).
SUPPORTED_SCHEMA_VERSIONS = frozenset({SCHEMA_VERSION})


class EventIn(BaseModel):
    """Request body for POST /api/v1/events. The event ID is assigned by the server."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "event_type": "order.created",
                    "schema_version": "1",
                    "correlation_id": "checkout-7f3a9c21",
                    "purpose": "Customer placed a paid order",
                    "payload": {"order_id": "ord-1042", "amount_cents": 12500, "currency": "USD"},
                    "fault": "none",
                }
            ]
        },
    )

    event_type: EventType
    schema_version: Literal["1"] = SCHEMA_VERSION
    correlation_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
    purpose: str = Field(min_length=5, max_length=200)
    payload: dict[str, Any]
    fault: Fault = Fault.none

    @model_validator(mode="after")
    def payload_matches_contract(self) -> "EventIn":
        try:
            validated = PAYLOAD_MODELS[self.event_type].model_validate(self.payload)
        except ValueError as exc:  # pydantic ValidationError is a ValueError
            raise ValueError(f"payload does not match {self.event_type.value} v1: {exc.error_count()} error(s)") from None
        normalised = validated.model_dump(mode="json")
        if len(json.dumps(normalised)) > MAX_PAYLOAD_BYTES:
            raise ValueError("payload exceeds the size limit")
        self.payload = normalised
        return self

    def fingerprint(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


class EventEnvelope(BaseModel):
    """What the broker carries. Immutable; consumers deduplicate on event_id."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: UUID
    event_type: EventType
    schema_version: str
    tenant_id: str
    correlation_id: str
    purpose: str
    occurred_at: datetime
    payload: dict[str, Any]
    fault: Fault = Fault.none


class EventView(BaseModel):
    event_id: UUID
    event_type: EventType
    schema_version: str
    tenant_id: str
    correlation_id: str
    purpose: str
    payload: dict[str, Any]
    fault: Fault
    occurred_at: datetime
    published_at: datetime | None
    replayed: bool = False


class MessageView(BaseModel):
    id: int
    event_id: UUID
    tenant_id: str
    event_type: EventType
    state: Literal["ready", "leased", "acked", "dead"]
    attempts: int
    max_attempts: int
    visible_at: datetime
    last_error: str | None
    dead_reason: str | None
    updated_at: datetime


class EffectView(BaseModel):
    id: UUID
    event_id: UUID
    consumer: str
    kind: str
    subject: str
    agent: str
    detail: dict[str, Any]
    created_at: datetime


class DeliveryView(BaseModel):
    id: int
    event_id: UUID
    consumer: str
    outcome: str
    attempt: int
    detail: str
    created_at: datetime


class EffectProposal(BaseModel):
    """A handler's proposed side effect. Validated before it is written, like any model output."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["fulfilment_task", "dunning_notice", "reorder_suggestion"]
    subject: str = Field(min_length=1, max_length=80)
    agent: Literal["fulfilment-agent", "dunning-agent", "replenishment-agent"]
    detail: dict[str, Any] = Field(default_factory=dict, max_length=8)


class TickResult(BaseModel):
    relayed: int
    leased: int
    delivered: int
    duplicates_suppressed: int
    retries_scheduled: int
    dead_lettered: int
    ack_lost: int


class PipelineStatus(BaseModel):
    broker: str
    outbox_pending: int
    outbox_published: int
    broker_ready: int
    broker_leased: int
    broker_acked: int
    dead_letters: int
    effects: int
    duplicates_suppressed: int
    retries_scheduled: int


class ReplayResult(BaseModel):
    replayed: int
    message_ids: list[int]


class ModuleSource(BaseModel):
    module: str
    path: str
    source: str
