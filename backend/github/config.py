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

import json
import os
import time
from dataclasses import dataclass

from botocore.exceptions import BotoCoreError, ClientError

from shared import db
from shared.config import get_settings

CACHE_SECONDS = 300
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

    @property
    def configured(self) -> bool:
        """True when users can connect installations (all App credentials present)."""
        return all(getattr(self, name) for name in REQUIRED)

    @property
    def webhooks_enabled(self) -> bool:
        return len(self.webhook_secret) >= 16

    @property
    def signing_secret(self) -> str:
        return self.state_secret or self.webhook_secret or self.client_secret

    def missing(self) -> list[str]:
        missing = [name for name in REQUIRED if not getattr(self, name)]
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
    fields = GitHubAppConfig.__dataclass_fields__
    return GitHubAppConfig(**{k: str(v).strip() for k, v in data.items() if k in fields and v is not None})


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
        except (ClientError, BotoCoreError, KeyError):
            config = GitHubAppConfig()
    elif settings.is_local and os.environ.get("GITHUB_APP_CONFIG"):
        config = _parse(os.environ["GITHUB_APP_CONFIG"])
    else:
        config = GitHubAppConfig()
    _cache[cache_key] = (time.monotonic(), config)
    return config


def reset_cache() -> None:
    _cache.clear()
