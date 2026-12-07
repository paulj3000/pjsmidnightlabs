"""Server-side credential storage for integration connections (AWS Secrets Manager).

Each connection has exactly one secret named
``<INTEGRATION_SECRET_PREFIX>/integrations/<account_id>/<connection_id>`` whose
value is a small JSON object (for Trello: ``api_key``, ``token`` and optionally
``app_secret``). Credentials are never written to DynamoDB, SQS, S3 or logs and
never returned by any API. Disconnecting a connection *schedules* deletion of the
secret (Secrets Manager recovery window) instead of deleting it immediately.

Secret values are cached in memory for a short time per Lambda container so a
burst of webhooks does not read the secret for every delivery; the cache is
cleared whenever a secret is rotated or deleted.
"""

from __future__ import annotations

import json
import time
from typing import Any

from botocore.exceptions import ClientError

from shared import db
from shared.config import get_settings
from shared.ids import ACCOUNT_ID_RE

from .common import is_id

CACHE_SECONDS = 300
RECOVERY_WINDOW_DAYS = 7
ALLOWED_FIELDS = ("api_key", "token", "app_secret")

_cache: dict[str, tuple[float, dict[str, str]]] = {}


class CredentialsUnavailable(Exception):
    """The secret does not exist, is scheduled for deletion or is unreadable."""


def secret_name(account_id: str, connection_id: str) -> str:
    if not ACCOUNT_ID_RE.match(account_id or "") or not is_id("connection", connection_id):
        raise ValueError("invalid account or connection id")
    return f"{get_settings().integration_secret_prefix}/integrations/{account_id}/{connection_id}"


def _payload(credentials: dict[str, Any]) -> str:
    return json.dumps({k: str(v) for k, v in credentials.items() if k in ALLOWED_FIELDS and v})


def create(account_id: str, connection_id: str, provider: str, credentials: dict[str, Any]) -> None:
    name = secret_name(account_id, connection_id)
    db.secrets_client().create_secret(
        Name=name,
        Description=f"Integration credentials ({provider})",
        SecretString=_payload(credentials),
        Tags=[
            {"Key": "pml:account", "Value": account_id},
            {"Key": "pml:connection", "Value": connection_id},
            {"Key": "pml:provider", "Value": provider},
        ],
    )
    _cache.pop(name, None)


def rotate(account_id: str, connection_id: str, credentials: dict[str, Any]) -> None:
    name = secret_name(account_id, connection_id)
    db.secrets_client().put_secret_value(SecretId=name, SecretString=_payload(credentials))
    _cache.pop(name, None)


def read(account_id: str, connection_id: str, *, fresh: bool = False) -> dict[str, str]:
    name = secret_name(account_id, connection_id)
    cached = _cache.get(name)
    if cached and not fresh and cached[0] > time.monotonic():
        return dict(cached[1])
    try:
        raw = db.secrets_client().get_secret_value(SecretId=name)["SecretString"]
        value = json.loads(raw)
    except ClientError as exc:
        raise CredentialsUnavailable(exc.response.get("Error", {}).get("Code", "error")) from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise CredentialsUnavailable("malformed") from exc
    if not isinstance(value, dict):
        raise CredentialsUnavailable("malformed")
    creds = {k: str(v) for k, v in value.items() if k in ALLOWED_FIELDS and v}
    _cache[name] = (time.monotonic() + CACHE_SECONDS, creds)
    return dict(creds)


def schedule_delete(account_id: str, connection_id: str, *, force: bool = False) -> bool:
    """Schedule deletion (recovery window); ``force`` deletes at once (rollback of a failed connect)."""
    name = secret_name(account_id, connection_id)
    _cache.pop(name, None)
    kwargs: dict[str, Any] = {"SecretId": name}
    if force:
        kwargs["ForceDeleteWithoutRecovery"] = True
    else:
        kwargs["RecoveryWindowInDays"] = RECOVERY_WINDOW_DAYS
    try:
        db.secrets_client().delete_secret(**kwargs)
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("ResourceNotFoundException", "InvalidRequestException"):
            return False
        raise


def clear_cache() -> None:
    _cache.clear()
