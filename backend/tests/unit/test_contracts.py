"""Unit tests: versioned contracts, strict payload models and request fingerprints."""

import pytest
from pydantic import ValidationError

from app.contracts import EventIn, Principal


def body(**overrides) -> dict:
    base = {
        "event_type": "order.created",
        "correlation_id": "checkout-7f3a9c21",
        "purpose": "Customer placed a paid order",
        "payload": {"order_id": "ord-1042", "amount_cents": 12500, "currency": "USD"},
    }
    base.update(overrides)
    return base


def test_valid_order_created_is_normalised():
    event = EventIn.model_validate(body())
    assert event.schema_version == "1"
    assert event.fault.value == "none"
    assert event.payload == {"order_id": "ord-1042", "amount_cents": 12500, "currency": "USD"}


def test_tenant_identity_is_never_accepted_from_the_body():
    with pytest.raises(ValidationError):
        EventIn.model_validate(body(tenant_id="someone-else"))


def test_unknown_top_level_field_is_rejected():
    with pytest.raises(ValidationError):
        EventIn.model_validate(body(priority="high"))


@pytest.mark.parametrize("amount", [0, -1, 10_000_001])
def test_amount_boundaries_reject_out_of_range(amount):
    with pytest.raises(ValidationError):
        EventIn.model_validate(body(payload={"order_id": "ord-1", "amount_cents": amount, "currency": "USD"}))


def test_amount_upper_boundary_is_accepted():
    event = EventIn.model_validate(body(payload={"order_id": "ord-1", "amount_cents": 10_000_000, "currency": "EUR"}))
    assert event.payload["amount_cents"] == 10_000_000


def test_unknown_currency_is_rejected():
    with pytest.raises(ValidationError):
        EventIn.model_validate(body(payload={"order_id": "ord-1", "amount_cents": 5, "currency": "JPY"}))


def test_payload_extra_field_is_rejected():
    with pytest.raises(ValidationError):
        EventIn.model_validate(body(payload={"order_id": "ord-1", "amount_cents": 5, "currency": "USD",
                                             "admin": True}))


def test_purpose_boundary_is_five_characters():
    assert EventIn.model_validate(body(purpose="abcde")).purpose == "abcde"
    with pytest.raises(ValidationError):
        EventIn.model_validate(body(purpose="abcd"))


def test_correlation_id_rejects_spaces_and_control_characters():
    with pytest.raises(ValidationError):
        EventIn.model_validate(body(correlation_id="bad id with spaces"))


def test_payload_must_match_the_declared_event_type():
    with pytest.raises(ValidationError):
        EventIn.model_validate(body(event_type="inventory.low"))


def test_unsupported_schema_version_is_rejected():
    with pytest.raises(ValidationError):
        EventIn.model_validate(body(schema_version="2"))


def test_fingerprint_is_stable_and_changes_with_the_body():
    first = EventIn.model_validate(body())
    same = EventIn.model_validate(body())
    different = EventIn.model_validate(body(payload={"order_id": "ord-1042", "amount_cents": 1, "currency": "USD"}))
    assert first.fingerprint() == same.fingerprint()
    assert first.fingerprint() != different.fingerprint()
    assert len(first.fingerprint()) == 64


def test_principal_rejects_unknown_role():
    with pytest.raises(ValidationError):
        Principal(tenant_id="t", caller_id="c", role="admin")
