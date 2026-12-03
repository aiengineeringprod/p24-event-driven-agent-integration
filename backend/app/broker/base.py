"""Broker port. The consumer and relay depend only on this interface.

Adapters: PostgresBroker (default, transactional with the outbox) and AzureServiceBusBroker
(optional extra; implements the same port over one Service Bus queue, see docs/ADR/0002).
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncConnection

from ..contracts import EventEnvelope


@dataclass(frozen=True)
class BrokerMessage:
    id: int
    event_id: UUID
    tenant_id: str
    envelope: EventEnvelope
    attempts: int
    max_attempts: int
    lease_owner: str


class Broker(ABC):
    name: str

    @abstractmethod
    async def publish(self, conn: AsyncConnection, envelope: EventEnvelope, *, now: datetime,
                      max_attempts: int) -> bool:
        """Store or send the event. Returns False when this event_id was already accepted."""

    @abstractmethod
    async def lease(self, conn: AsyncConnection, *, owner: str, now: datetime, limit: int,
                    lease_seconds: float, tenant_id: str | None) -> list[BrokerMessage]:
        """Lease deliverable messages. Expired leases are redelivered (at-least-once)."""

    @abstractmethod
    async def sweep_expired(self, conn: AsyncConnection, *, now: datetime, tenant_id: str | None) -> int:
        """Dead-letter expired leases that have no attempts left. Returns the count."""

    @abstractmethod
    async def ack(self, conn: AsyncConnection, message: BrokerMessage, *, owner: str, now: datetime) -> bool:
        """Mark delivered. False means the lease was lost (the message may be redelivered)."""

    @abstractmethod
    async def nack(self, conn: AsyncConnection, message: BrokerMessage, *, owner: str, now: datetime,
                   delay_seconds: float, error: str) -> str:
        """Schedule a retry after delay_seconds, or dead-letter when attempts are exhausted."""

    @abstractmethod
    async def dead_letter(self, conn: AsyncConnection, message: BrokerMessage, *, owner: str, now: datetime,
                          reason: str, error: str) -> bool:
        """Route a permanently failed message to the DLQ."""

    @abstractmethod
    async def replay(self, conn: AsyncConnection, *, tenant_id: str, now: datetime,
                     message_id: int | None = None) -> list[int]:
        """Return dead messages to the ready state with a fresh attempt budget."""

    async def close(self) -> None:
        """Release SDK handles or connections. The default adapter holds none."""
        return None

    @abstractmethod
    async def count_states(self, conn: AsyncConnection, *, tenant_id: str | None) -> dict[str, int]:
        """Message counts by state (ready, leased, acked, dead)."""
