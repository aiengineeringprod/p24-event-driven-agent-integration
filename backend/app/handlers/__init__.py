"""Handler registry: one event type, one file, one handler. Routing is by event_type only."""

from ..contracts import EventType
from . import inventory_low, order_created, payment_failed
from .base import Handler, PermanentError, TransientError

HANDLERS: dict[EventType, Handler] = {
    EventType.order_created: order_created.handle,
    EventType.payment_failed: payment_failed.handle,
    EventType.inventory_low: inventory_low.handle,
}

__all__ = ["HANDLERS", "Handler", "PermanentError", "TransientError"]
