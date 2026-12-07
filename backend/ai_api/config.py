"""AI foundation (v0.5.2) runtime configuration, read lazily from environment variables.

Environment variables set by the ``ai`` stack (amplify/ai/resources.ts):

=========================  ==========================================================================================
PLATFORM_TABLE             shared platform table name (same variable the ``pml`` Lambdas use); AI usage/refusal
                           records live under ``ACCT#<account_id>#AIUSAGE``
ACCOUNTS_TABLE             shared accounts table (read-only: Cognito ``sub`` -> account resolution, API Lambda only)
COGNITO_CLIENT_ID          shared user-pool app client id (defence-in-depth claim check, API Lambda only)
COGNITO_ISSUER             shared user-pool issuer URL (defence-in-depth claim check, API Lambda only)
PML_ENVIRONMENT            environment name (same variable the ``pml`` Lambdas use)
PML_AI_ENABLED             "true" to enable the AI foundation; anything else (default) = disabled
PML_AI_BEDROCK_ENABLED     "true" when the stack granted scoped Bedrock invoke permissions (default off)
PML_AI_QUEUE_URL           AI request queue URL (reported only as configured / not configured)
PML_AI_SECRET_PREFIX       provider credential boundary, ``pjsmidnightlabs/<env>/ai/`` (never returned)
=========================  ==========================================================================================

v0.5.2 ships **no provider integration**: whatever the flags say, no provider is configured, no paid call is made,
and nothing here reads a secret value. The flags only describe what the infrastructure would permit.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

TRUE_VALUES = frozenset({"true", "1", "yes", "on"})
USAGE_PARTITION_SUFFIX = "AIUSAGE"
SUPPORTED_PROVIDERS = ("bedrock", "openai")


def _flag(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in TRUE_VALUES


@dataclass(frozen=True)
class AiSettings:
    enabled: bool
    bedrock_enabled: bool
    queue_url: str
    secret_prefix: str
    environment: str

    @property
    def queue_configured(self) -> bool:
        return bool(self.queue_url)

    @property
    def configured_providers(self) -> tuple[str, ...]:
        """Providers with working credentials and code. Always empty in v0.5.2 (no provider integration ships)."""
        return ()

    @property
    def processing_available(self) -> bool:
        return self.enabled and bool(self.configured_providers)


def get_ai_settings() -> AiSettings:
    env = os.environ
    environment = env.get("PML_ENVIRONMENT", "dev")
    return AiSettings(
        enabled=_flag("PML_AI_ENABLED"),
        bedrock_enabled=_flag("PML_AI_BEDROCK_ENABLED"),
        queue_url=(env.get("PML_AI_QUEUE_URL") or "").strip(),
        secret_prefix=(env.get("PML_AI_SECRET_PREFIX") or f"pjsmidnightlabs/{environment}/ai/").strip(),
        environment=environment,
    )


def usage_partition(account_id: str) -> str:
    return f"ACCT#{account_id}#{USAGE_PARTITION_SUFFIX}"
