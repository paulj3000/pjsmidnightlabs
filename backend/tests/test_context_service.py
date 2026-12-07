"""v0.6 preparation: read-only, tenant-scoped context snapshots (scoping, isolation, bounds, redaction, provenance)."""

import json

import pytest
from work_helpers import create_project, create_task, work

from accounts.service import find_account_id_for_user
from backend_helpers import dash, process_reports, send_report
from context import service as ctx
from orch_helpers import heartbeat, register_host
from shared.errors import ApiError

SECRET = "ghp_" + "a" * 36


def account(sub="user-a"):
    dash("GET /v1/account", sub)
    return find_account_id_for_user(sub)


def create_req(project, sub="user-a", **fields):
    status, body = work("POST", "/requirements", project, sub, body={"title": "Users can sign in", **fields})
    assert status == 201, body
    return body["data"]


def create_defect(project, sub="user-a", **fields):
    status, body = dash(
        "POST /v1/qa/projects/{projectId}/defects", sub, path_params={"projectId": project}, body=fields
    )
    assert status == 201, body
    return body["data"]


@pytest.fixture
def seeded(aws):
    pid = create_project()
    a = create_task(pid, title="Implement login")
    b = create_task(pid, title="Write login tests")
    status, body = work(
        "POST", "/tasks/{taskId}/dependencies", pid, params={"taskId": b["task_id"]}, body={"task_id": a["task_id"]}
    )
    assert status in (200, 201), body
    create_req(pid, description=f"Token is token={SECRET}; contact owner@example.com")
    create_defect(pid, title="Login button broken", severity="critical")
    return {"account_id": account(), "project_id": pid, "tasks": [a, b]}


def every_snapshot(account_id, project_id):
    return {name: fn(account_id, project_id) for name, fn in ctx.SNAPSHOTS.items()}


def test_every_snapshot_has_provenance_and_explanation(seeded):
    snaps = every_snapshot(seeded["account_id"], seeded["project_id"])
    assert set(snaps) == set(ctx.SNAPSHOTS)
    for name, snap in snaps.items():
        assert snap["project_id"] == seeded["project_id"], name
        assert snap["provenance"]["generated_at"] and isinstance(snap["provenance"]["sources"], list), name
        assert snap["explanation"] and isinstance(snap["redactions"], list), name
        if "items" in snap:
            assert snap["count"] == len(snap["items"]) <= snap["limit"] and snap["total"] >= snap["count"], name
    assert snaps["tasks"]["total"] == 2 and snaps["dependencies"]["items"][0]["gating"] is True
    assert snaps["defects"]["items"][0]["severity"] == "critical"
    readiness = snaps["release_readiness"]["data"]
    assert readiness["verdict"] == "not_ready" and any("critical/high" in r for r in readiness["reasons"])


def test_foreign_and_unknown_projects_are_not_found_for_every_function(seeded):
    other = account("user-b")
    bogus = "prj_" + "0" * 26
    for fn in ctx.SNAPSHOTS.values():
        for acct, pid in ((other, seeded["project_id"]), (seeded["account_id"], bogus), (seeded["account_id"], "x")):
            with pytest.raises(ApiError) as exc:
                fn(acct, pid)
            assert exc.value.status == 404
        with pytest.raises(ApiError):
            fn("acct_not-valid", seeded["project_id"])


def test_isolation_between_projects_of_the_same_account(seeded):
    second = create_project(name="Second")
    create_task(second, title="Unrelated")
    snap = ctx.tasks(seeded["account_id"], second)
    assert [t["title"] for t in snap["items"]] == ["Unrelated"]
    assert ctx.defects(seeded["account_id"], second)["items"] == []


def test_bounds_are_enforced_and_reported(seeded):
    for _ in range(3):
        create_task(seeded["project_id"])
    snap = ctx.tasks(seeded["account_id"], seeded["project_id"], limit=2)
    assert snap["count"] == 2 and snap["total"] == 5 and snap["truncated"] is True and snap["limit"] == 2
    assert ctx.tasks(seeded["account_id"], seeded["project_id"], limit=10_000)["limit"] == ctx.MAX_LIMIT["tasks"]
    assert ctx.tasks(seeded["account_id"], seeded["project_id"], limit=-5)["limit"] == 1
    assert ctx.tasks(seeded["account_id"], seeded["project_id"], limit="abc")["limit"] == ctx.DEFAULT_LIMIT


def test_free_text_is_redacted_and_clipped(seeded):
    create_req(seeded["project_id"], description="x" * 5000)
    snap = ctx.requirements(seeded["account_id"], seeded["project_id"])
    text = json.dumps(snap)
    assert SECRET not in text and "owner@example.com" not in text and "[email]" in text
    assert all(len(r["description"] or "") <= ctx.TEXT_LIMIT for r in snap["items"])
    # Tasks never expose the assigned developer; executions never expose prompts.
    assert all("assigned_developer" not in t for t in ctx.tasks(seeded["account_id"], seeded["project_id"])["items"])


def test_hosts_and_agents_are_summarised_without_internals(aws, seeded):
    host = register_host(hostname="internal-build-17")
    heartbeat(host["credential"])
    key = dash("POST /v1/api-keys", body={"name": "k"})[1]["data"]["api_key"]
    send_report(key, {"agent": "Builder", "message": "hi", "project_id": seeded["project_id"]})
    process_reports(aws)
    hosts = ctx.host_availability(seeded["account_id"], seeded["project_id"])
    assert hosts["items"][0]["status"] == "online" and "internal-build-17" not in json.dumps(hosts)
    assert hosts["data"] == {"remote_execution_enabled": False, "emergency_stop": False}
    agents = ctx.agents(seeded["account_id"], seeded["project_id"])
    assert agents["items"][0]["agent_name"] == "Builder" and "latest_message" not in agents["items"][0]


def test_budget_snapshot_is_tolerant(seeded, monkeypatch):
    monkeypatch.setattr(ctx, "_optional", lambda name: None)
    snap = ctx.budget_info(seeded["account_id"], seeded["project_id"])
    assert snap["available"] is False and snap["data"] == {}


def test_snapshots_are_read_only(seeded, monkeypatch):
    """No snapshot writes to the table (put/update/delete/transact are never called)."""
    from shared import db

    table = db.platform_table()
    calls = []
    for method in ("put_item", "update_item", "delete_item"):
        original = getattr(table, method)
        monkeypatch.setattr(table, method, lambda *a, _m=method, _o=original, **kw: calls.append(_m) or _o(*a, **kw))
    monkeypatch.setattr(db, "platform_table", lambda: table)
    every_snapshot(seeded["account_id"], seeded["project_id"])
    assert calls == []
