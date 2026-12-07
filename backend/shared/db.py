"""DynamoDB resource accessors (created lazily so tests can mock AWS)."""

from __future__ import annotations

from functools import lru_cache

import boto3
from botocore.config import Config

from .config import get_settings

_BOTO_CONFIG = Config(retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=3, read_timeout=5)


@lru_cache(maxsize=1)
def dynamodb():
    return boto3.resource("dynamodb", config=_BOTO_CONFIG)


@lru_cache(maxsize=1)
def dynamodb_client():
    return boto3.client("dynamodb", config=_BOTO_CONFIG)


@lru_cache(maxsize=1)
def sqs_client():
    return boto3.client("sqs", config=_BOTO_CONFIG)


def accounts_table():
    return dynamodb().Table(get_settings().accounts_table)


def api_keys_table():
    return dynamodb().Table(get_settings().api_keys_table)


def agents_table():
    return dynamodb().Table(get_settings().agents_table)


def messages_table():
    return dynamodb().Table(get_settings().messages_table)


@lru_cache(maxsize=1)
def secrets_client():
    return boto3.client("secretsmanager", config=_BOTO_CONFIG)


@lru_cache(maxsize=1)
def s3_client():
    # SigV4 is required for pre-signed URLs on KMS/SSE buckets and newer regions.
    return boto3.client("s3", config=_BOTO_CONFIG.merge(Config(signature_version="s3v4")))


def platform_table():
    return dynamodb().Table(get_settings().platform_table)


def reset_clients() -> None:
    """Clear cached clients (used by tests after changing mocks or env)."""
    dynamodb.cache_clear()
    dynamodb_client.cache_clear()
    sqs_client.cache_clear()
    secrets_client.cache_clear()
    s3_client.cache_clear()
