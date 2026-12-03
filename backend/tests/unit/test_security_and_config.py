"""Unit tests: API-key resolution, role gating and environment configuration checks."""

import pytest

from app.config import Settings
from app.contracts import Principal, Role
from app.errors import AppError
from app.security import principal_for, require_role

KEY = "k" * 40
OTHER = "o" * 40


def keys() -> dict[str, Principal]:
    return {KEY: Principal(tenant_id="t", caller_id="p", role="producer")}


def test_missing_key_is_unauthenticated():
    with pytest.raises(AppError) as info:
        principal_for(keys(), None)
    assert (info.value.status, info.value.code) == (401, "AUTHENTICATION_REQUIRED")


def test_unknown_key_is_unauthenticated():
    with pytest.raises(AppError) as info:
        principal_for(keys(), OTHER)
    assert info.value.status == 401


def test_known_key_resolves_tenant_and_role():
    principal = principal_for(keys(), KEY)
    assert (principal.tenant_id, principal.role) == ("t", Role.producer)


def test_role_gate_denies_other_roles():
    producer = principal_for(keys(), KEY)
    with pytest.raises(AppError) as info:
        require_role(producer, Role.operator)
    assert (info.value.status, info.value.code) == (403, "ROLE_REQUIRED")
    assert require_role(producer, Role.producer, Role.operator) is producer


def test_settings_reject_short_or_placeholder_keys(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://x@y/z")
    monkeypatch.setenv("AUTH_KEYS", '{"short": {"tenant_id":"t","caller_id":"c","role":"producer"}}')
    with pytest.raises(ValueError):
        Settings.from_env()
    monkeypatch.setenv("AUTH_KEYS", '{"replace-with-a-random-key-of-length-40-xxxxx": {"tenant_id":"t","caller_id":"c","role":"producer"}}')
    with pytest.raises(ValueError):
        Settings.from_env()


def test_settings_reject_unknown_broker(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://x@y/z")
    monkeypatch.setenv("AUTH_KEYS", f'{{"{KEY}": {{"tenant_id":"t","caller_id":"c","role":"producer"}}}}')
    monkeypatch.setenv("BROKER", "rabbitmq")
    with pytest.raises(ValueError):
        Settings.from_env()


def test_azure_adapter_refuses_to_start_without_a_connection_string():
    from app.broker import AzureServiceBusBroker, BrokerNotConfigured

    with pytest.raises(BrokerNotConfigured):
        AzureServiceBusBroker("", "agent-integration")
