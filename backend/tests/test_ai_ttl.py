"""Retention of AI items (v0.6): every AI item that is meant to expire must carry a NUMBER epoch in the platform
table's actual TTL attribute (DynamoDB ignores any other attribute and any non-number value, so such an item would
never be deleted). The attribute name is read from the infrastructure definition and pinned to the shared constant
``shared.platform_keys.TTL_ATTRIBUTE``."""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pytest
from work_helpers import create_project

from accounts.service import find_account_id_for_user
from ai_api import handler as ai_handler
from ai_engine.testing import enable_simulated
from ai_features import _pm_schedule as schedule
from ai_features import recommendations as recs
from backend_helpers import api_event, body, dash
from shared import db
from shared.platform_keys import TTL_ATTRIBUTE
from shared.timeutil import now

RESOURCES = Path(__file__).resolve().parents[2] / "amplify" / "pml" / "resources.ts"

# sk prefixes of every AI item that is meant to expire (one of each is produced below)
EXPIRING = (
    "RUN#",  # run record (run retention)
    "BODY#",  # prompt/response bodies (prompt retention)
    "IDEM#",  # idempotency key (24 h)
    "RES#",  # budget reservation
    "USE#",  # usage record
    "CTR#",  # budget counters
    "REC#",  # recommendation (business expiry + retention; terminal: retention)
    "REPORTRUN#",  # scheduled report claim
    "CONV#",  # Command Center conversation
    "MSG#",  # Command Center message
    "DOC#",  # knowledge document with a retention period
)


def call(route_key, sub="user-a", **kw):
    resp = ai_handler.handler(api_event(route_key, sub, **kw), None)
    return resp["statusCode"], body(resp)


def platform_ttl_attribute() -> str:
    text = RESOURCES.read_text()
    match = re.search(r"new dynamodb\.Table\(this, 'PlatformTable', \{(.*?)\n    \}\);", text, re.S)
    assert match, "PlatformTable not found in amplify/pml/resources.ts"
    ttl = re.search(r"timeToLiveAttribute: '([^']+)'", match.group(1))
    assert ttl, "the platform table has no TTL attribute"
    return ttl.group(1)


def test_shared_ttl_constant_is_the_platform_tables_ttl_attribute():
    assert TTL_ATTRIBUTE == platform_ttl_attribute() == "expires_at"


@pytest.fixture
def acct(aws, monkeypatch):
    monkeypatch.setenv("PML_AI_ENABLED", "true")
    monkeypatch.setenv("PML_AI_SCHEDULED_REPORTS_ENABLED", "true")
    monkeypatch.delenv("PML_AI_QUEUE_URL", raising=False)
    dash("GET /v1/account", "user-a")
    account_id = find_account_id_for_user("user-a")
    enable_simulated(account_id)
    return account_id


def test_every_expiring_ai_item_has_a_numeric_ttl_epoch(acct):
    pid = create_project()
    status, data = call(
        "POST /v1/ai/runs",
        body={"feature": "engine.project_brief", "project_id": pid, "input": {}, "idempotency_key": "ttl-1"},
    )
    assert status in (200, 202) and data["data"]["status"] == "succeeded", data
    status, data = call("POST /v1/ai/command", body={"message": "What is the status?", "project_id": pid})
    assert status in (200, 202), data
    status, data = call(
        "POST /v1/ai/projects/{projectId}/knowledge",
        path_params={"projectId": pid},
        body={"title": "Runbook", "kind": "runbook", "content": "Deploy carefully.", "retention_days": 30},
    )
    assert status == 201, data
    entry = {"report_type": "daily_summary", "project_id": pid, "cadence": "daily"}
    assert schedule.claim(acct, "2026-12-07", entry, "pm.report")
    open_rec = recs.create(
        acct,
        kind="task",
        title="Open",
        summary="s",
        action={"type": "create_task", "params": {"title": "Open"}},
        targets=[],
        evidence=[],
        risks=[],
        costs=None,
        expected_outcome="",
        impact="low",
        project_id=pid,
        source_run_id=None,
        feature="coord.test",
    )
    closed = recs.create(
        acct,
        kind="task",
        title="Closed",
        summary="s",
        action={"type": "create_task", "params": {"title": "Closed"}},
        targets=[],
        evidence=[],
        risks=[],
        costs=None,
        expected_outcome="",
        impact="low",
        project_id=pid,
        source_run_id=None,
        feature="coord.test",
    )
    recs.reject(acct, closed["recommendation_id"], "u")
    assert open_rec["status"] == "proposed"

    items = [
        i
        for i in db.platform_table().scan()["Items"]
        if str(i.get("pk", "")).startswith(f"ACCT#{acct}#AI") and i.get("sk") not in ("INFLIGHT",)
    ]
    stamp = int(now().timestamp())
    seen = set()
    for item in items:
        assert "ttl_epoch" not in item, item["sk"]
        prefix = next((p for p in EXPIRING if str(item["sk"]).startswith(p)), None)
        if TTL_ATTRIBUTE in item and item[TTL_ATTRIBUTE] is not None:
            value = item[TTL_ATTRIBUTE]
            # a string (or any non-number) in the TTL attribute is silently ignored by DynamoDB
            assert isinstance(value, Decimal | int) and not isinstance(value, bool), (item["sk"], value)
            assert int(value) > stamp, item["sk"]
        if prefix:
            assert TTL_ATTRIBUTE in item, f"{item['sk']} is meant to expire but has no {TTL_ATTRIBUTE}"
            seen.add(prefix)
    assert seen == set(EXPIRING), sorted(set(EXPIRING) - seen)
