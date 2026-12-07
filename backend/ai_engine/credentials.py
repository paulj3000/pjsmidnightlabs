"""Provider credentials: AWS Secrets Manager only, at ``pjsmidnightlabs/<env>/ai/<account_id>/<provider>``.

* The AI API (owner actions) can create, replace and delete a secret and read its *metadata*; it never reads a
  secret value (its IAM role has no ``GetSecretValue``) and never returns one — only a masked status.
* The AI worker reads the value (``GetSecretValue`` scoped to the ``…/ai/`` prefix) right before a provider call and
  keeps it in memory for that call only.
* The platform table holds only credential metadata (``ACCT#<a>#AI`` / ``CRED#<provider>``: configured, updated
  at/by). Keys are never written to DynamoDB, SQS, logs, audit details or API responses.
* Bedrock has no stored credential: it uses the worker's IAM role.
"""

from __future__ import annotations

import json
import re
from typing import Any

from botocore.exceptions import ClientError

from ai_api.config import get_ai_settings
from ai_engine import catalog
from ai_engine.errors import AiEngineError, credentials_missing
from ai_engine.providers.base import ProviderCredential
from ai_engine.settings import CRED_PREFIX, get_settings, partition
from shared import db
from shared.errors import bad_request, validation_error
from shared.timeutil import now_iso

MASK = "********"
KEY_RE = re.compile(r"^[\x21-\x7e]{8,4096}$")  # printable, no whitespace
ACCOUNT_RE = re.compile(r"^acct_[0-9a-f]{32}$")


def secret_name(account_id: str, provider: str) -> str:
    if not ACCOUNT_RE.match(account_id or "") or provider not in catalog.KEY_PROVIDERS:
        raise ValueError("invalid credential scope")
    return f"{get_ai_settings().secret_prefix}{account_id}/{provider}"


def _require_key_provider(provider: str) -> None:
    if provider == "bedrock":
        raise bad_request("Amazon Bedrock uses the platform's IAM role; no key is stored.", "ai_no_credential_needed")
    if provider == "simulated":
        raise bad_request("The simulated provider needs no credential.", "ai_no_credential_needed")
    if provider not in catalog.KEY_PROVIDERS:
        raise AiEngineError(404, "not_found", "Unknown provider.")


def _meta_key(account_id: str, provider: str) -> dict[str, str]:
    return {"pk": partition(account_id), "sk": f"{CRED_PREFIX}{provider}"}


def status(account_id: str, provider: str) -> dict[str, Any]:
    """Masked status for the API. Never includes the secret name, ARN or value."""
    if provider == "bedrock":
        return {
            "provider": provider,
            "configured": get_ai_settings().bedrock_enabled,
            "auth": "iam_role",
            "detail": "Uses the AI worker's IAM role (enabled by the platform operator); no stored key.",
        }
    if provider == "simulated":
        return {"provider": provider, "configured": True, "auth": "none", "detail": "No credential needed."}
    item = db.platform_table().get_item(Key=_meta_key(account_id, provider), ConsistentRead=True).get("Item") or {}
    configured = bool(item.get("configured")) and item.get("account_id") == account_id
    return {
        "provider": provider,
        "configured": configured,
        "auth": "api_key" if provider != "openai_compatible" else "api_key_optional",
        "masked": MASK if configured else None,
        "updated_at": item.get("updated_at") if configured else None,
        "updated_by": item.get("updated_by") if configured else None,
    }


def put(account_id: str, provider: str, payload: Any, actor: str) -> dict[str, Any]:
    _require_key_provider(provider)
    if not isinstance(payload, dict) or set(payload) - {"api_key"}:
        raise bad_request('Send exactly {"api_key": "..."}.')
    key = payload.get("api_key")
    if not isinstance(key, str) or not KEY_RE.match(key):
        raise validation_error([{"field": "api_key", "message": "must be 8-4096 printable characters without spaces"}])
    name = secret_name(account_id, provider)
    value = json.dumps({"api_key": key})
    client = db.secrets_client()
    try:
        client.put_secret_value(SecretId=name, SecretString=value)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
            raise
        try:
            client.create_secret(
                Name=name,
                SecretString=value,
                Description="PJS Midnight Labs AI provider credential (account-scoped). Managed by the AI API.",
            )
        except ClientError as inner:
            if inner.response.get("Error", {}).get("Code") == "InvalidRequestException":
                raise AiEngineError(
                    409,
                    "ai_credential_pending_deletion",
                    "The previous credential is still being deleted. Retry shortly.",
                ) from inner
            raise
    db.platform_table().put_item(
        Item={
            **_meta_key(account_id, provider),
            "account_id": account_id,
            "provider": provider,
            "configured": True,
            "updated_at": now_iso(),
            "updated_by": str(actor)[:200],
        }
    )
    from activity.service import record_audit

    record_audit(account_id, actor, "ai.credential.updated", "ai_credential", provider, {"provider": provider})
    return status(account_id, provider)


def delete(account_id: str, provider: str, actor: str) -> dict[str, Any]:
    _require_key_provider(provider)
    try:
        db.secrets_client().delete_secret(SecretId=secret_name(account_id, provider), ForceDeleteWithoutRecovery=True)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
            raise
    db.platform_table().delete_item(Key=_meta_key(account_id, provider))
    from activity.service import record_audit

    record_audit(account_id, actor, "ai.credential.revoked", "ai_credential", provider, {"provider": provider})
    return status(account_id, provider)


def load(account_id: str, provider: str) -> ProviderCredential:
    """Credential + options for one provider call (worker only)."""
    options = dict((get_settings(account_id).get("provider_options") or {}).get(provider) or {})
    if provider in ("bedrock", "simulated"):
        return ProviderCredential(None, options)
    if provider == "openai_compatible" and options.get("auth_style") == "none":
        return ProviderCredential(None, options)
    try:
        raw = db.secrets_client().get_secret_value(SecretId=secret_name(account_id, provider))["SecretString"]
        key = json.loads(raw).get("api_key")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("ResourceNotFoundException", "InvalidRequestException"):
            raise credentials_missing(provider) from exc
        raise
    except (ValueError, KeyError, AttributeError) as exc:
        raise credentials_missing(provider) from exc
    if not isinstance(key, str) or not key:
        raise credentials_missing(provider)
    return ProviderCredential(key, options)


def configured(account_id: str, provider: str) -> bool:
    if provider == "simulated":
        return True
    if provider == "bedrock":
        return get_ai_settings().bedrock_enabled
    if provider == "openai_compatible":
        opts = (get_settings(account_id).get("provider_options") or {}).get(provider) or {}
        if opts.get("auth_style") == "none":
            return bool(opts.get("base_url"))
    return bool(status(account_id, provider).get("configured"))
