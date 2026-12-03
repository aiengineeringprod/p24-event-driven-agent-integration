"""inventory.low: starts the replenishment agent when stock is at or below threshold."""

from pydantic import ValidationError

from ..contracts import EffectProposal, EventEnvelope, InventoryLowPayload
from .base import PermanentError, apply_fault


def handle(envelope: EventEnvelope, attempt: int) -> list[EffectProposal]:
    apply_fault(envelope.fault, attempt)
    try:
        payload = InventoryLowPayload.model_validate(envelope.payload)
    except ValidationError as exc:
        raise PermanentError(f"inventory.low payload rejected: {exc.error_count()} error(s)") from None
    if payload.on_hand > payload.threshold:
        raise PermanentError("inventory.low is only valid when on_hand is at or below threshold")
    return [EffectProposal(
        kind="reorder_suggestion", subject=payload.sku, agent="replenishment-agent",
        detail={"on_hand": payload.on_hand, "threshold": payload.threshold,
                "action": "propose_purchase_order_for_approval"},
    )]
