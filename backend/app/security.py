"""API-key authentication and role gating. Tenant and caller come from the key, never from the body."""

import secrets

from .contracts import Principal, Role
from .errors import AppError


def principal_for(auth_keys: dict[str, Principal], presented: str | None) -> Principal:
    if not presented:
        raise AppError(401, "AUTHENTICATION_REQUIRED", "Send the X-API-Key header")
    match: Principal | None = None
    # Compare every configured key so timing does not reveal which key prefix matched.
    for known, principal in auth_keys.items():
        if secrets.compare_digest(known.encode(), presented.encode()):
            match = principal
    if match is None:
        raise AppError(401, "AUTHENTICATION_REQUIRED", "The API key is not recognised")
    return match


def require_role(principal: Principal, *allowed: Role) -> Principal:
    if principal.role not in allowed:
        names = ", ".join(role.value for role in allowed)
        raise AppError(403, "ROLE_REQUIRED", f"This operation needs the role: {names}")
    return principal
