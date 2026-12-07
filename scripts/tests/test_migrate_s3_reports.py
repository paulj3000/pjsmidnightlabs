import io
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

import migrate_s3_reports as mig

from accounts.service import provision_account
from shared import db
from shared.config import get_settings
from shared.schema import create_tables

LEGACY = {
    "agent": "LAI-15",
    "state": "released",
    "ticket": "LAI-JMP-06",
    "code": "JMP",
    "said": "Platforming QA completed\nAll jump arcs verified.",
    "activity": ["step 1", {"tool": "run"}],
    "steps": 107,
    "refused": 2,
    "outcome": {"turns": 61, "outcome": "success"},
    "since": "2025-05-01T10:00:00Z",
    "updated": "2025-05-01T12:30:00Z",
}


@pytest.fixture
def env():
    with mock_aws():
        db.reset_clients()
        create_tables(boto3.client("dynamodb"), get_settings())
        s3 = boto3.client("s3")
        s3.create_bucket(
            Bucket="pjsmidnightlabs",
            CreateBucketConfiguration={"LocationConstraint": os.environ["AWS_DEFAULT_REGION"]},
        )
        s3.put_object(Bucket="pjsmidnightlabs", Key="agents/LAI/LAI-15/report-1.json", Body=json.dumps(LEGACY))
        s3.put_object(
            Bucket="pjsmidnightlabs",
            Key="agents/LAI/LAI-15/report-0.json",
            Body=json.dumps({**LEGACY, "state": "started", "updated": "2025-04-30T09:00:00Z", "said": "Started"}),
        )
        s3.put_object(Bucket="pjsmidnightlabs", Key="agents/Stocks/Stocks-03/a.json", Body=json.dumps({"note": "hi"}))
        s3.put_object(Bucket="pjsmidnightlabs", Key="agents/bad/agent/broken.json", Body=b"{not json")
        s3.put_object(Bucket="pjsmidnightlabs", Key="agents/README.txt", Body=b"ignored")
        account = provision_account("owner-sub", email="owner@example.com")
        yield {"s3": s3, "account_id": account["account_id"]}
        db.reset_clients()


def objects(s3):
    return {o["Key"]: o["ETag"] for o in s3.list_objects_v2(Bucket="pjsmidnightlabs")["Contents"]}


def items(table, account_id):
    t = boto3.resource("dynamodb").Table(table)
    return t.query(KeyConditionExpression="account_id = :a", ExpressionAttributeValues={":a": account_id})["Items"]


def test_convert_report_preserves_fields_and_timestamp():
    env = mig.convert_report(
        "agents/LAI/LAI-15/report-1.json", "etag1", datetime(2026, 1, 1, tzinfo=UTC), LEGACY, "acct_" + "0" * 32, "b"
    )
    assert env["agent"] == "LAI-15"
    assert env["received_at"] == "2025-05-01T12:30:00.000Z"
    assert env["message"].startswith("Platforming QA completed")
    assert env["data"]["project"] == "LAI"
    assert env["data"]["ticket"] == "LAI-JMP-06"
    assert env["data"]["status"] == "released"
    assert env["data"]["outcome"] == {"turns": 61, "outcome": "success"}
    assert env["data"]["legacy"]["s3_key"] == "agents/LAI/LAI-15/report-1.json"
    assert env["source"] == "legacy-s3"
    again = mig.convert_report(
        "agents/LAI/LAI-15/report-1.json", "etag1", datetime(2026, 1, 1, tzinfo=UTC), LEGACY, "acct_" + "0" * 32, "b"
    )
    assert again["message_id"] == env["message_id"]


def test_convert_falls_back_to_last_modified_and_path():
    lm = datetime(2024, 2, 3, 4, 5, 6, tzinfo=UTC)
    env = mig.convert_report("agents/P/Agent-X/f.json", "e", lm, {"state": "ok"}, "acct_" + "0" * 32, "b")
    assert env["agent"] == "Agent-X" and env["received_at"].startswith("2024-02-03T04:05:06")
    assert env["message"] == "ok"
    with pytest.raises(ValueError):
        mig.convert_report("agents/x.json", "e", lm, {}, "acct_" + "0" * 32, "b")
    with pytest.raises(ValueError):
        mig.convert_report("agents/P/A/f.json", "e", lm, [1], "acct_" + "0" * 32, "b")


def test_dry_run_writes_nothing(env):
    before = objects(env["s3"])
    out = io.StringIO()
    stats = mig.run(mig.parse_args(["--account-id", env["account_id"]]), s3=env["s3"], out=out)
    assert stats.matched == 4 and stats.converted == 3 and stats.skipped == 1 and stats.imported == 0
    assert items("pml-messages", env["account_id"]) == []
    assert "Dry run only" in out.getvalue()
    assert objects(env["s3"]) == before


def test_apply_imports_once_and_preserves_s3(env):
    before = objects(env["s3"])
    args = mig.parse_args(["--account-id", env["account_id"], "--expected-email", "owner@example.com", "--apply"])
    stats = mig.run(args, s3=env["s3"], out=io.StringIO())
    assert stats.imported == 3
    messages = items("pml-messages", env["account_id"])
    assert len(messages) == 3
    agents = {a["agent_name"]: a for a in items("pml-agents", env["account_id"])}
    assert agents["LAI-15"]["message_count"] == 2
    assert agents["LAI-15"]["latest_status"] == "released"  # newer historical report wins
    assert agents["LAI-15"]["first_reported_at"] == "2025-04-30T09:00:00.000Z"
    assert agents["LAI-15"]["last_reported_at"] == "2025-05-01T12:30:00.000Z"

    stats2 = mig.run(args, s3=env["s3"], out=io.StringIO())
    assert stats2.imported == 0 and stats2.duplicates == 3
    assert len(items("pml-messages", env["account_id"])) == 3
    assert objects(env["s3"]) == before


def test_requires_existing_account_and_matching_email(env):
    with pytest.raises(SystemExit):
        mig.run(mig.parse_args(["--account-id", "acct_" + "f" * 32]), s3=env["s3"], out=io.StringIO())
    with pytest.raises(SystemExit):
        mig.run(
            mig.parse_args(["--account-id", env["account_id"], "--expected-email", "x@example.com"]),
            s3=env["s3"],
            out=io.StringIO(),
        )
    with pytest.raises(SystemExit):
        mig.run(mig.parse_args(["--account-id", "not-an-account"]), s3=env["s3"], out=io.StringIO())
