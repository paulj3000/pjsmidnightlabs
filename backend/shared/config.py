"""Runtime configuration loaded from environment variables.

All limits are configurable so that operators can tune them per environment
without code changes. Values are read lazily so tests can override them.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _int(name: str, default: int, minimum: int = 0, maximum: int | None = None) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    if value < minimum:
        return minimum
    if maximum is not None and value > maximum:
        return maximum
    return value


@dataclass(frozen=True)
class Settings:
    accounts_table: str
    api_keys_table: str
    agents_table: str
    messages_table: str
    queue_url: str
    dlq_url: str
    environment: str
    max_agent_name_length: int
    max_message_length: int
    max_request_bytes: int
    max_data_depth: int
    default_rate_limit_per_minute: int
    default_daily_message_quota: int
    default_max_agents: int
    default_max_api_keys: int
    message_retention_days: int
    last_used_update_seconds: int
    idempotency_ttl_seconds: int
    cognito_client_id: str
    cognito_issuer: str
    # v0.2: projects, GitHub, activity
    platform_table: str = "pml-platform"
    github_queue_url: str = ""
    github_dlq_url: str = ""
    github_secret_arn: str = ""
    github_api_url: str = "https://api.github.com"
    github_web_url: str = "https://github.com"
    default_max_projects: int = 200
    max_repositories_per_account: int = 100
    activity_retention_days: int = 365
    audit_retention_days: int = 730
    github_data_retention_days: int = 180
    max_webhook_bytes: int = 5 * 1024 * 1024
    # v0.3: QA Manager
    qa_evidence_bucket: str = ""
    qa_queue_url: str = ""
    qa_dlq_url: str = ""
    qa_evidence_max_bytes: int = 25 * 1024 * 1024
    qa_evidence_retention_days: int = 365
    qa_report_inline_max_bytes: int = 200 * 1024
    qa_report_upload_max_bytes: int = 20 * 1024 * 1024
    qa_report_rate_limit_per_minute: int = 60
    qa_results_per_report_max: int = 5000
    qa_report_retention_days: int = 180
    # v0.4: Universal Integration Engine
    integration_queue_url: str = ""
    integration_dlq_url: str = ""
    integration_secret_prefix: str = "pml"
    integration_webhook_base_url: str = ""
    trello_api_url: str = "https://api.trello.com/1"
    max_integration_webhook_bytes: int = 1024 * 1024

    @property
    def is_local(self) -> bool:
        """Local development and automated tests (never a deployed environment)."""
        return self.environment in {"local", "test"}


def get_settings() -> Settings:
    env = os.environ
    return Settings(
        accounts_table=env.get("ACCOUNTS_TABLE", "pml-accounts"),
        api_keys_table=env.get("API_KEYS_TABLE", "pml-api-keys"),
        agents_table=env.get("AGENTS_TABLE", "pml-agents"),
        messages_table=env.get("MESSAGES_TABLE", "pml-messages"),
        queue_url=env.get("QUEUE_URL", ""),
        dlq_url=env.get("DLQ_URL", ""),
        environment=env.get("PML_ENVIRONMENT", "dev"),
        max_agent_name_length=_int("MAX_AGENT_NAME_LENGTH", 128, 1, 1024),
        max_message_length=_int("MAX_MESSAGE_LENGTH", 8192, 1, 65536),
        max_request_bytes=_int("MAX_REQUEST_BYTES", 32768, 256, 262144),
        max_data_depth=_int("MAX_DATA_DEPTH", 10, 1, 32),
        default_rate_limit_per_minute=_int("DEFAULT_RATE_LIMIT_PER_MINUTE", 600, 1),
        default_daily_message_quota=_int("DEFAULT_DAILY_MESSAGE_QUOTA", 100000, 1),
        default_max_agents=_int("DEFAULT_MAX_AGENTS", 1000, 1, 10000),
        default_max_api_keys=_int("DEFAULT_MAX_API_KEYS", 25, 1, 500),
        message_retention_days=_int("MESSAGE_RETENTION_DAYS", 0, 0),
        last_used_update_seconds=_int("LAST_USED_UPDATE_SECONDS", 60, 0),
        idempotency_ttl_seconds=_int("IDEMPOTENCY_TTL_SECONDS", 86400, 60),
        cognito_client_id=env.get("COGNITO_CLIENT_ID", ""),
        cognito_issuer=env.get("COGNITO_ISSUER", ""),
        platform_table=env.get("PLATFORM_TABLE", "pml-platform"),
        github_queue_url=env.get("GITHUB_QUEUE_URL", ""),
        github_dlq_url=env.get("GITHUB_DLQ_URL", ""),
        github_secret_arn=env.get("GITHUB_APP_SECRET_ARN", ""),
        # API/web base URLs can only be redirected (to a fake GitHub) in local development and tests.
        github_api_url=_local_override(env, "GITHUB_API_URL", "https://api.github.com"),
        github_web_url=_local_override(env, "GITHUB_WEB_URL", "https://github.com"),
        default_max_projects=_int("DEFAULT_MAX_PROJECTS", 200, 1, 10000),
        max_repositories_per_account=_int("MAX_REPOSITORIES_PER_ACCOUNT", 100, 1, 2000),
        activity_retention_days=_int("ACTIVITY_RETENTION_DAYS", 365, 1, 3650),
        audit_retention_days=_int("AUDIT_RETENTION_DAYS", 730, 30, 3650),
        github_data_retention_days=_int("GITHUB_DATA_RETENTION_DAYS", 180, 7, 3650),
        max_webhook_bytes=_int("MAX_WEBHOOK_BYTES", 5 * 1024 * 1024, 1024, 26 * 1024 * 1024),
        qa_evidence_bucket=env.get("QA_EVIDENCE_BUCKET", ""),
        qa_queue_url=env.get("QA_QUEUE_URL", ""),
        qa_dlq_url=env.get("QA_DLQ_URL", ""),
        qa_evidence_max_bytes=_int("QA_EVIDENCE_MAX_BYTES", 25 * 1024 * 1024, 1024, 100 * 1024 * 1024),
        qa_evidence_retention_days=_int("QA_EVIDENCE_RETENTION_DAYS", 365, 1, 3650),
        qa_report_inline_max_bytes=_int("QA_REPORT_INLINE_MAX_BYTES", 200 * 1024, 1024, 230 * 1024),
        qa_report_upload_max_bytes=_int("QA_REPORT_UPLOAD_MAX_BYTES", 20 * 1024 * 1024, 1024, 50 * 1024 * 1024),
        qa_report_rate_limit_per_minute=_int("QA_REPORT_RATE_LIMIT_PER_MINUTE", 60, 1, 10000),
        qa_results_per_report_max=_int("QA_RESULTS_PER_REPORT_MAX", 5000, 10, 20000),
        qa_report_retention_days=_int("QA_REPORT_RETENTION_DAYS", 180, 7, 3650),
        integration_queue_url=env.get("INTEGRATION_QUEUE_URL", ""),
        integration_dlq_url=env.get("INTEGRATION_DLQ_URL", ""),
        integration_secret_prefix=(env.get("INTEGRATION_SECRET_PREFIX") or "pml").strip().strip("/"),
        integration_webhook_base_url=(env.get("INTEGRATION_WEBHOOK_BASE_URL") or "").strip().rstrip("/"),
        # The Trello API base can only be redirected (to a fake Trello) in local development and tests.
        trello_api_url=_local_override(env, "TRELLO_API_URL", "https://api.trello.com/1"),
        max_integration_webhook_bytes=_int("MAX_INTEGRATION_WEBHOOK_BYTES", 1024 * 1024, 1024, 5 * 1024 * 1024),
    )


def _local_override(env, name: str, default: str) -> str:
    value = (env.get(name) or "").strip().rstrip("/")
    if value and env.get("PML_ENVIRONMENT", "dev") in {"local", "test"}:
        return value
    return default
