"""Handler contract. A handler is a pure function of (envelope, attempt) that returns proposals.

Handlers never touch the database. The consumer writes the proposals in the same transaction
as the dedup record, so a handler cannot cause a partial or duplicate effect.
"""

from collections.abc import Callable

from ..contracts import EffectProposal, EventEnvelope, Fault


class TransientError(Exception):
    """Retryable: a dependency is unavailable. Scheduled with backoff."""


class PermanentError(Exception):
    """Not retryable: the message can never succeed. Sent straight to the DLQ."""


Handler = Callable[[EventEnvelope, int], list[EffectProposal]]


def apply_fault(fault: Fault, attempt: int) -> None:
    """Fixture fault injection. Transient fails once; poison always fails permanently."""
    if fault == Fault.transient and attempt == 1:
        raise TransientError("simulated transient dependency outage")
    if fault == Fault.poison:
        raise PermanentError("simulated poison message")
