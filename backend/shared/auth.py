"""Cognito access-token claims handling for dashboard endpoints.

API Gateway's JWT authorizer verifies the token signature, expiry, issuer and
audience/client before the Lambda runs. As defence in depth the Lambda
re-checks the verified claims: the token must be an *access* token issued by
the configured user pool to the configured app client.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from .config import Settings
from .errors import unauthorized


@dataclass(frozen=True)
class Principal:
    sub: str
    username: str
    email: str | None


def claims_from_event(event: dict[str, Any]) -> dict[str, Any]:
    ctx = event.get("requestContext") or {}
    authorizer = ctx.get("authorizer") or {}
    jwt = authorizer.get("jwt") or {}
    claims = jwt.get("claims")
    if not isinstance(claims, dict):
        raise unauthorized()
    return claims


def principal_from_claims(claims: dict[str, Any], settings: Settings, now: float | None = None) -> Principal:
    if claims.get("token_use") != "access":
        raise unauthorized("An access token is required.", "invalid_token")
    if settings.cognito_client_id and claims.get("client_id") != settings.cognito_client_id:
        raise unauthorized("Token was issued to a different client.", "invalid_token")
    if settings.cognito_issuer and claims.get("iss") != settings.cognito_issuer:
        raise unauthorized("Token issuer is not trusted.", "invalid_token")
    exp = claims.get("exp")
    try:
        if exp is not None and float(exp) < (now if now is not None else time.time()):
            raise unauthorized("Token has expired.", "token_expired")
    except (TypeError, ValueError) as exc:
        raise unauthorized("Token is malformed.", "invalid_token") from exc
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise unauthorized("Token is missing a subject.", "invalid_token")
    username = claims.get("username") or claims.get("cognito:username") or sub
    email = claims.get("email")
    return Principal(sub=sub, username=str(username), email=email if isinstance(email, str) else None)


PLATFORM_OPERATORS_GROUP = "platform-operators"
_MAX_GROUPS = 100


def groups_from_claims(claims: dict[str, Any] | None) -> frozenset[str]:
    """Cognito groups from verified access-token claims (``cognito:groups``).

    The HTTP API JWT authorizer forwards array claims either as a real list (tests, some integrations) or as a
    bracketed, space-separated string such as ``"[platform-operators other]"``. Both are accepted; anything else
    (missing, numbers, nested objects) yields no groups, so a malformed claim can never grant a privilege.
    """
    if not isinstance(claims, dict):
        return frozenset()
    raw = claims.get("cognito:groups")
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("[") and text.endswith("]"):
            text = text[1:-1]
        parts: list[Any] = text.replace(",", " ").split()
    elif isinstance(raw, list | tuple):
        parts = list(raw)
    else:
        return frozenset()
    groups = {p.strip().strip('"') for p in parts[:_MAX_GROUPS] if isinstance(p, str)}
    return frozenset(g for g in groups if g and len(g) <= 128)


def is_platform_operator(claims: dict[str, Any] | None) -> bool:
    return PLATFORM_OPERATORS_GROUP in groups_from_claims(claims)
