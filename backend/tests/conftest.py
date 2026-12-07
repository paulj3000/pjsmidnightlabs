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

from backend_helpers import CLIENT_ID, ISSUER
from shared import db
from shared.config import get_settings
from shared.schema import create_tables


@pytest.fixture
def aws(monkeypatch) -> Iterator[dict[str, Any]]:
    monkeypatch.setenv("COGNITO_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("COGNITO_ISSUER", ISSUER)
    monkeypatch.setenv("PML_ENVIRONMENT", "test")
    monkeypatch.delenv("API_KEY_PEPPER", raising=False)
    with mock_aws():
        db.reset_clients()
        sqs = boto3.client("sqs", region_name="us-west-1")
        dlq_url = sqs.create_queue(QueueName="pjsmidnightlabs-agent-events-dlq")["QueueUrl"]
        queue_url = sqs.create_queue(QueueName="pjsmidnightlabs-agent-events")["QueueUrl"]
        monkeypatch.setenv("QUEUE_URL", queue_url)
        monkeypatch.setenv("DLQ_URL", dlq_url)
        create_tables(boto3.client("dynamodb", region_name="us-west-1"), get_settings())
        yield {"sqs": sqs, "queue_url": queue_url, "dlq_url": dlq_url}
        db.reset_clients()
