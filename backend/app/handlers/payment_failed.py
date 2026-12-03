"""payment.failed: starts the dunning agent by proposing a customer notice."""

from pydantic import ValidationError

from ..contracts import EffectProposal, EventEnvelope, PaymentFailedPayload
from .base import PermanentError, apply_fault


def handle(envelope: EventEnvelope, attempt: int) -> list[EffectProposal]:
    apply_fault(envelope.fault, attempt)
    try:
        payload = PaymentFailedPayload.model_validate(envelope.payload)
    except ValidationError as exc:
        raise PermanentError(f"payment.failed payload rejected: {exc.error_count()} error(s)") from None
    return [EffectProposal(
        kind="dunning_notice", subject=payload.order_id, agent="dunning-agent",
        detail={"attempt": payload.attempt, "action": "send_retry_link_after_backoff"},
    )]
