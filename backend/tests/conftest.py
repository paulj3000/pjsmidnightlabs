from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import boto3
import pytest
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

from backend_helpers import CLIENT_ID, ISSUER, WEBHOOK_SECRET
from shared import db
from shared.config import get_settings
from shared.schema import create_tables


@pytest.fixture(scope="session")
def rsa_private_key() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    ).decode()


@pytest.fixture
def github_app(monkeypatch, rsa_private_key):
    """GitHub App credentials for tests plus an in-memory fake GitHub (no network)."""
    import json

    from fake_github import APP_ID, APP_SLUG, FakeGitHub
    from github import client as gh
    from github.config import reset_cache

    config = {
        "app_id": APP_ID,
        "app_slug": APP_SLUG,
        "client_id": "Iv1.testclient",
        "client_secret": "test-client-secret",
        "private_key": rsa_private_key,
        "webhook_secret": WEBHOOK_SECRET,
    }
    monkeypatch.setenv("GITHUB_APP_CONFIG", json.dumps(config))
    monkeypatch.setenv("GITHUB_API_URL", "https://api.github.test")
    monkeypatch.setenv("GITHUB_WEB_URL", "https://github.test")
    reset_cache()
    fake = FakeGitHub()
    gh.set_transport(fake)
    yield fake
    gh.set_transport(None)
    reset_cache()


@pytest.fixture
def aws(monkeypatch) -> Iterator[dict[str, Any]]:
    from github.config import reset_cache

    reset_cache()
    monkeypatch.delenv("GITHUB_APP_CONFIG", raising=False)
    monkeypatch.setenv("COGNITO_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("COGNITO_ISSUER", ISSUER)
    monkeypatch.setenv("PML_ENVIRONMENT", "test")
    monkeypatch.delenv("API_KEY_PEPPER", raising=False)
    with mock_aws():
        db.reset_clients()
        sqs = boto3.client("sqs", region_name="us-west-1")
        dlq_url = sqs.create_queue(QueueName="pjsmidnightlabs-agent-events-dlq")["QueueUrl"]
        queue_url = sqs.create_queue(QueueName="pjsmidnightlabs-agent-events")["QueueUrl"]
        gh_dlq_url = sqs.create_queue(QueueName="pjsmidnightlabs-github-events-dlq")["QueueUrl"]
        gh_queue_url = sqs.create_queue(QueueName="pjsmidnightlabs-github-events")["QueueUrl"]
        monkeypatch.setenv("QUEUE_URL", queue_url)
        monkeypatch.setenv("DLQ_URL", dlq_url)
        monkeypatch.setenv("GITHUB_QUEUE_URL", gh_queue_url)
        monkeypatch.setenv("GITHUB_DLQ_URL", gh_dlq_url)
        qa_dlq_url = sqs.create_queue(QueueName="pjsmidnightlabs-qa-reports-dlq")["QueueUrl"]
        qa_queue_url = sqs.create_queue(QueueName="pjsmidnightlabs-qa-reports")["QueueUrl"]
        monkeypatch.setenv("QA_QUEUE_URL", qa_queue_url)
        monkeypatch.setenv("QA_DLQ_URL", qa_dlq_url)
        s3 = boto3.client("s3", region_name="us-west-1")
        s3.create_bucket(Bucket="pml-test-qa-evidence", CreateBucketConfiguration={"LocationConstraint": "us-west-1"})
        monkeypatch.setenv("QA_EVIDENCE_BUCKET", "pml-test-qa-evidence")
        create_tables(boto3.client("dynamodb", region_name="us-west-1"), get_settings())
        yield {
            "sqs": sqs,
            "queue_url": queue_url,
            "dlq_url": dlq_url,
            "github_queue_url": gh_queue_url,
            "github_dlq_url": gh_dlq_url,
            "qa_queue_url": qa_queue_url,
            "qa_dlq_url": qa_dlq_url,
            "s3": s3,
            "qa_bucket": "pml-test-qa-evidence",
        }
        db.reset_clients()


# v0.4 integration engine: the ``trello`` (fake Trello + integration queues) and ``log_lines`` fixtures.
# v0.6 AI Project Manager fixtures (tests/ai_pm_helpers.py)
from ai_pm_helpers import pm_env, recs  # noqa: E402, F401
from ai_qa_helpers import qa_env  # noqa: E402, F401
from fake_trello import log_lines, trello  # noqa: E402, F401
