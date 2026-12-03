"""Allowlisted source files for the Knowledge Base 'Code Explained' tab. Secrets and config are excluded."""

from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent

MODULES: dict[str, tuple[str, str]] = {
    "outbox": ("outbox.py", "Transactional outbox: write the change and the event together, then relay."),
    "consumer": ("consumer.py", "Idempotent consumer: dedup claim, effects, ack, retry and DLQ routing."),
    "broker-port": ("broker/base.py", "The broker port the relay and consumer depend on."),
    "postgres-broker": ("broker/postgres.py", "Default adapter: leasing with SKIP LOCKED and compare-and-set."),
    "azure-broker": ("broker/azure_service_bus.py", "Azure Service Bus adapter: full broker port over one queue, fake-client tested, not verified live."),
    "retry": ("retry.py", "Exponential backoff with a cap and the attempt limit that feeds the DLQ."),
    "contracts": ("contracts.py", "Versioned event contracts and strict payload models."),
    "handler-order-created": ("handlers/order_created.py", "One event type, one handler: order.created."),
    "handler-payment-failed": ("handlers/payment_failed.py", "One event type, one handler: payment.failed."),
    "handler-inventory-low": ("handlers/inventory_low.py", "One event type, one handler: inventory.low."),
}


def read_module(name: str) -> tuple[str, str] | None:
    """Return (relative path, source) for an allowlisted module, or None."""
    entry = MODULES.get(name)
    if entry is None:
        return None
    relative = entry[0]
    return relative, (APP_ROOT / relative).read_text(encoding="utf-8")
