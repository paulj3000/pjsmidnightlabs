"""AI Engine runtime configuration (v0.5.2 foundation, v0.6 engine), read lazily from environment variables.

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
PML_AI_QUEUE_URL           AI request queue URL (API Lambda: where runs are enqueued; never returned)
PML_AI_SECRET_PREFIX       provider credential boundary, ``pjsmidnightlabs/<env>/ai/`` (never returned)
AGENTS_TABLE               agents table (worker only, read-only: the context service's agent snapshot)
PML_AI_BEDROCK_REGION      Bedrock runtime Region for ``us.`` inference profiles (worker only; default: AWS_REGION)
=========================  ==========================================================================================

v0.6: provider calls happen only in the AI worker (``ai_engine``), only when the platform flag and the account's own
setting enable AI, and paid providers additionally need an allowed + acknowledged provider, a credential (or the
Bedrock flag) and daily and monthly budgets. ``SUPPORTED_PROVIDERS`` are the fully supported providers; the engine also
has unverified adapters (see ``ai_engine.catalog``) and the always-labelled simulated provider.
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
