"""Process configuration. Secrets come from the environment, never from source."""

import json
import os
from dataclasses import dataclass, field

from .contracts import Principal

BROKERS = frozenset({"postgres", "azure_service_bus"})


@dataclass(frozen=True)
class Settings:
    database_url: str
    auth_keys: dict[str, Principal]
    broker: str = "postgres"
    # Retry and timeout policy. Versioned with the pipeline in docs/architecture.md.
    max_attempts: int = 4
    backoff_base_seconds: float = 1.0
    backoff_cap_seconds: float = 60.0
    handler_deadline_seconds: float = 5.0
    lease_seconds: float = 30.0
    batch_size: int = 20
    # 0 disables the background pipeline loop (tests drive ticks explicitly).
    auto_tick_seconds: float = 1.0
    # Fault simulation is for the learning fixture only. Disable it in shared environments.
    faults_enabled: bool = True
    service_bus_connection: str = field(default="", repr=False)
    service_bus_queue: str = "agent-integration"

    @classmethod
    def from_env(cls) -> "Settings":
        keys = json.loads(os.environ["AUTH_KEYS"])
        if not isinstance(keys, dict) or not keys:
            raise ValueError("AUTH_KEYS must be a non-empty object")
        if any(len(key) < 32 or key.startswith("replace-") for key in keys):
            raise ValueError("Every API key must be random and at least 32 characters")
        broker = os.getenv("BROKER", "postgres")
        if broker not in BROKERS:
            raise ValueError("BROKER must be postgres or azure_service_bus")
        return cls(
            database_url=os.environ["DATABASE_URL"],
            auth_keys={key: Principal.model_validate(value) for key, value in keys.items()},
            broker=broker,
            max_attempts=int(os.getenv("MAX_ATTEMPTS", "4")),
            backoff_base_seconds=float(os.getenv("BACKOFF_BASE_SECONDS", "1")),
            backoff_cap_seconds=float(os.getenv("BACKOFF_CAP_SECONDS", "60")),
            handler_deadline_seconds=float(os.getenv("HANDLER_DEADLINE_SECONDS", "5")),
            auto_tick_seconds=float(os.getenv("AUTO_TICK_SECONDS", "1")),
            faults_enabled=os.getenv("FAULTS_ENABLED", "true").lower() == "true",
            service_bus_connection=os.getenv("AZURE_SERVICE_BUS_CONNECTION", ""),
            service_bus_queue=os.getenv("AZURE_SERVICE_BUS_QUEUE", "agent-integration"),
        )
