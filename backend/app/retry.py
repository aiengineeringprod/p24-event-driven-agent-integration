"""Retry policy: exponential backoff with a cap, and a hard attempt limit that routes to the DLQ.

Deterministic on purpose so tests can assert exact delays. Jitter is a deferred production control.
"""


def backoff_seconds(attempt: int, base: float, cap: float) -> float:
    """Delay before the next delivery after failed attempt number `attempt` (1-based)."""
    if attempt < 1:
        raise ValueError("attempt is 1-based")
    return min(cap, base * (2 ** (attempt - 1)))


def exhausted(attempts: int, max_attempts: int) -> bool:
    return attempts >= max_attempts
