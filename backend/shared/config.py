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
    )
