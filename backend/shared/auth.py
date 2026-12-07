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
