"""GitHub App configuration, loaded from AWS Secrets Manager.

The secret (``GITHUB_APP_SECRET_ARN``) is a JSON document::

    {"app_id": "123456", "app_slug": "pjs-midnight-labs", "client_id": "Iv23…",
     "client_secret": "…", "private_key": "-----BEGIN RSA PRIVATE KEY-----…",
     "webhook_secret": "…", "state_secret": "…(optional)"}

The infrastructure creates the secret with a random ``webhook_secret`` and
empty values for the rest; the owner fills them in after registering the
GitHub App (docs/github/github-app-setup.md). Nothing here is ever sent to the
browser. In local development and tests only, ``GITHUB_APP_CONFIG`` may hold
the same JSON directly.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field

from botocore.exceptions import BotoCoreError, ClientError

from shared import db
from shared.config import get_settings
from shared.logs import get_logger

from .app_auth import KeyFormatError, load_private_key

logger = get_logger("github-config")

CACHE_SECONDS = 300
FAILURE_CACHE_SECONDS = 30  # a failed read is retried soon, so a transient error does not disable GitHub for long
STATE_KEY_LABEL = b"pml-github-oauth-state-v1"
REQUIRED = ("app_id", "app_slug", "client_id", "client_secret", "private_key")


@dataclass(frozen=True)
class GitHubAppConfig:
    app_id: str = ""
    app_slug: str = ""
    client_id: str = ""
    client_secret: str = ""
    private_key: str = ""
    webhook_secret: str = ""
    state_secret: str = ""
    # Fields present but unusable (e.g. a private key that does not parse). Never read from the secret.
    invalid: tuple[str, ...] = field(default=())

    @property
    def configured(self) -> bool:
        """True when users can connect installations (all App credentials present and usable)."""
        return all(getattr(self, name) for name in REQUIRED) and not self.invalid

    @property
    def webhooks_enabled(self) -> bool:
        return len(self.webhook_secret) >= 16

    @property
    def signing_secret(self) -> str:
        """Key for signing OAuth state. Without a dedicated ``state_secret`` it is derived (HMAC with a fixed
        label) from the webhook or client secret, so the same key is never used for two purposes."""
        if self.state_secret:
            return self.state_secret
        base = self.webhook_secret or self.client_secret
        if not base:
            return ""
        return hmac.new(base.encode(), STATE_KEY_LABEL, hashlib.sha256).hexdigest()

    def missing(self) -> list[str]:
        missing = [name for name in REQUIRED if not getattr(self, name) or name in self.invalid]
        if not self.webhooks_enabled:
            missing.append("webhook_secret")
        return missing


_cache: dict[str, tuple[float, GitHubAppConfig]] = {}


def _parse(raw: str) -> GitHubAppConfig:
    try:
        data = json.loads(raw)
    except ValueError:
        return GitHubAppConfig()
    if not isinstance(data, dict):
        return GitHubAppConfig()
    fields = set(GitHubAppConfig.__dataclass_fields__) - {"invalid"}
    values = {k: str(v).strip() for k, v in data.items() if k in fields and v is not None}
    invalid: list[str] = []
    if values.get("private_key"):
        try:
            load_private_key(values["private_key"])
        except KeyFormatError as exc:
            # Never log the key itself; the reason is a fixed, key-free string.
            logger.error("GitHub App private_key is not usable", extra={"fields": {"reason": str(exc)}})
            invalid.append("private_key")
    return GitHubAppConfig(**values, invalid=tuple(invalid))


def load_config(force: bool = False) -> GitHubAppConfig:
    settings = get_settings()
    cache_key = settings.github_secret_arn or "local"
    cached = _cache.get(cache_key)
    if cached and not force and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    if settings.github_secret_arn:
        try:
            raw = db.secrets_client().get_secret_value(SecretId=settings.github_secret_arn)["SecretString"]
            config = _parse(raw)
        except (ClientError, BotoCoreError, KeyError) as exc:
            logger.error("GitHub App secret could not be read", extra={"fields": {"error": type(exc).__name__}})
            _cache[cache_key] = (time.monotonic() - CACHE_SECONDS + FAILURE_CACHE_SECONDS, GitHubAppConfig())
            return GitHubAppConfig()
    elif settings.is_local and os.environ.get("GITHUB_APP_CONFIG"):
        config = _parse(os.environ["GITHUB_APP_CONFIG"])
    else:
        config = GitHubAppConfig()
    _cache[cache_key] = (time.monotonic(), config)
    return config


def reset_cache() -> None:
    _cache.clear()
