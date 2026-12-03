"""order.created: starts the fulfilment agent by proposing a fulfilment task."""

from pydantic import ValidationError

from ..contracts import EffectProposal, EventEnvelope, OrderCreatedPayload
from .base import PermanentError, apply_fault


def handle(envelope: EventEnvelope, attempt: int) -> list[EffectProposal]:
    apply_fault(envelope.fault, attempt)
    try:
        payload = OrderCreatedPayload.model_validate(envelope.payload)
    except ValidationError as exc:
        raise PermanentError(f"order.created payload rejected: {exc.error_count()} error(s)") from None
    return [EffectProposal(
        kind="fulfilment_task", subject=payload.order_id, agent="fulfilment-agent",
        detail={"amount_cents": payload.amount_cents, "currency": payload.currency,
                "action": "reserve_stock_and_schedule_pick"},
    )]
