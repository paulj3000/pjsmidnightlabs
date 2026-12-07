"""Host Manager: status, eligibility, heartbeats, dashboard routes, worktrees, health evaluator, isolation."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from backend_helpers import dash
from execution.common import DEFAULT_SETTINGS
from orch_helpers import (
    CONFIRM,
    ORCH,
    account_id_for,
    create_project,
    enable_execution,
    enable_host,
    get_host,
    heartbeat,
    orch,
    register_host,
    setup_executable_host,
)

JOB_ID = "job_" + "0" * 26
OTHER_JOB = "job_" + "1" * 26


def _iso(seconds_ago: int) -> str:
    from shared.timeutil import iso, now

    return iso(now() - timedelta(seconds=seconds_ago))


# ---------------------------------------------------------------- status / eligibility (pure)


def _host(**kw):
    base = {
        "host_id": "hst_" + "0" * 26,
        "enabled": True,
        "maintenance": False,
        "execution_enabled": True,
        "local_execution_enabled": True,
        "orchestrator_version": "0.5.0",
        "max_concurrent": 2,
        "running_jobs": 0,
        "last_heartbeat_at": _iso(5),
    }
    base.update(kw)
    return base


@pytest.mark.parametrize(
    "overrides,expected",
    [
        ({}, "online"),
        ({"enabled": False, "maintenance": True}, "disabled"),
        ({"maintenance": True, "last_heartbeat_at": None}, "maintenance"),
        ({"last_heartbeat_at": None}, "unknown"),
        ({"last_heartbeat_at": 601}, "offline"),
        ({"last_heartbeat_at": 181}, "delayed"),
        ({"running_jobs": 2}, "busy"),
        ({"running_jobs": 1, "reported_max_concurrent": 1}, "busy"),
        ({"running_jobs": 5, "last_heartbeat_at": 700}, "offline"),
    ],
)
def test_host_status(overrides, expected):
    from hosts.hosts import host_status

    # Heartbeat ages are given in seconds and turned into timestamps here, at run time: timestamps computed at
    # collection time drift past the thresholds when the full suite runs for several minutes.
    if isinstance(overrides.get("last_heartbeat_at"), int):
        overrides = {**overrides, "last_heartbeat_at": _iso(overrides["last_heartbeat_at"])}
    assert host_status(_host(**overrides), DEFAULT_SETTINGS) == expected


def test_host_status_uses_account_thresholds():
    from hosts.hosts import host_status

    settings = {**DEFAULT_SETTINGS, "delayed_after_seconds": 30, "offline_after_seconds": 60}
    assert host_status(_host(last_heartbeat_at=_iso(45)), settings) == "delayed"
    assert host_status(_host(last_heartbeat_at=_iso(61)), settings) == "offline"


def test_host_eligibility():
    from hosts.hosts import host_eligibility

    on = {**DEFAULT_SETTINGS, "remote_execution_enabled": True}
    assert host_eligibility(_host(), on) == []
    assert host_eligibility(_host(), DEFAULT_SETTINGS) == ["remote_execution_disabled"]
    assert "emergency_stop" in host_eligibility(_host(), {**on, "emergency_stop": True})
    assert "host_execution_disabled" in host_eligibility(_host(execution_enabled=False), on)
    assert "local_execution_disabled" in host_eligibility(_host(local_execution_enabled=False), on)
    assert "host_maintenance" in host_eligibility(_host(maintenance=True), on)
    assert "host_disabled" in host_eligibility(_host(enabled=False), on)
    assert "version_incompatible" in host_eligibility(_host(orchestrator_version="0.4.0"), on)
    assert "host_offline" in host_eligibility(_host(last_heartbeat_at=_iso(900)), on)
    assert "host_unknown" in host_eligibility(_host(last_heartbeat_at=None), on)
    assert "host_busy" in host_eligibility(_host(running_jobs=2), on)
    restricted = _host(supported_project_ids=["prj_a"])
    assert host_eligibility(restricted, on, project_id="prj_a") == []
    assert host_eligibility(restricted, on, project_id="prj_b") == ["project_not_supported"]


def test_new_host_not_eligible_by_default(aws):
    from execution import settings
    from hosts import hosts

    host = register_host()
    heartbeat(host["credential"])
    account = account_id_for()
    item = hosts.get_host(account, host["host_id"])
    reasons = hosts.host_eligibility(item, settings.get_settings(account))
    assert "remote_execution_disabled" in reasons and "host_execution_disabled" in reasons


def test_get_host_rejects_foreign_and_malformed(aws):
    from hosts import hosts
    from shared.errors import ApiError

    host = register_host("user-a")
    with pytest.raises(ApiError) as err:
        hosts.get_host(account_id_for("user-b"), host["host_id"])
    assert err.value.status == 404
    with pytest.raises(ApiError):
        hosts.get_host(account_id_for("user-a"), "../etc")


# ---------------------------------------------------------------- heartbeat


def test_heartbeat_updates_host_and_samples(aws, monkeypatch):
    from hosts import health

    host = register_host()
    status, data = heartbeat(
        host["credential"],
        cpu_percent=95.5,
        memory_percent=40,
        disk_percent=50,
        disk_free_mb=1000,
        providers=[{"provider": "codex", "available": True, "authenticated": False}],
        conflicts=[{"kind": "tmux_session", "description": "session pml-1 exists"}],
        errors=[{"at": _iso(1), "message": "token Bearer abcdefghijklmnop leaked"}],
    )
    assert status == 200, data
    assert data["data"]["status"] == "online" and data["data"]["cancel_job_ids"] == []
    assert data["data"]["emergency_stop"] is False and data["data"]["config_version"]
    detail = get_host(host["host_id"])
    assert detail["utilization"]["cpu_percent"] == 95.5 and detail["disk_free_mb"] == 1000
    assert detail["providers"][0]["provider"] == "codex"
    assert detail["conflicts"][0]["kind"] == "tmux_session"
    assert "abcdefghijklmnop" not in str(detail["recent_errors"])
    assert any("CPU" in w for w in detail["warnings"])
    assert any("not authenticated" in w for w in detail["warnings"])
    assert detail["display_name"] == "Build host 01"
    # Sampling: at most one sample per 5 minutes.
    heartbeat(host["credential"])
    samples = dash("GET /v1/hosts/{hostId}/heartbeats", path_params={"hostId": host["host_id"]})[1]["data"]["items"]
    assert len(samples) == 1 and samples[0]["cpu_percent"] == 95.5
    later = health.now() + timedelta(seconds=301)
    monkeypatch.setattr(health, "now", lambda: later)
    heartbeat(host["credential"], cpu_percent=12.0)
    samples = dash("GET /v1/hosts/{hostId}/heartbeats", path_params={"hostId": host["host_id"]})[1]["data"]["items"]
    assert [s["cpu_percent"] for s in samples] == [95.5, 12.0]


def test_heartbeat_rejects_unknown_and_sensitive_fields(aws):
    host = register_host()
    for extra in ({"username": "alice"}, {"env": {"HOME": "/home/alice"}}, {"ip_address": "10.0.0.1"}):
        assert heartbeat(host["credential"], **extra)[0] == 422
    assert heartbeat(host["credential"], cpu_percent=101)[0] == 422
    assert heartbeat(host["credential"], running_jobs=[{"job_id": "rm -rf"}])[0] == 422


def test_heartbeat_sets_health_index(aws):
    from boto3.dynamodb.conditions import Key

    from execution.keys import health_gsi
    from shared import db

    host = register_host()
    heartbeat(host["credential"])
    items = db.platform_table().query(
        IndexName="gsi1", KeyConditionExpression=Key("gsi1pk").eq(health_gsi(host["host_id"]))
    )["Items"]
    assert [i["host_id"] for i in items] == [host["host_id"]]
    assert items[0]["gsi1sk"].endswith(f"#{account_id_for()}#{host['host_id']}")


def test_heartbeat_cancel_job_ids_and_hook(aws, monkeypatch):
    from execution import jobs
    from hosts import health

    host = register_host()
    jobs_seen = {}

    def fake_load(account_id, ids):
        jobs_seen["ids"] = ids
        return [
            {"job_id": JOB_ID, "host_id": host["host_id"], "status": "running", "cancel_requested": True},
            {"job_id": OTHER_JOB, "host_id": "hst_" + "9" * 26, "status": "running", "cancel_requested": True},
        ]

    hook_calls = []
    monkeypatch.setattr(health, "load_jobs", fake_load)
    monkeypatch.setattr(jobs, "on_heartbeat", lambda *a: hook_calls.append(a), raising=False)
    running = [{"job_id": JOB_ID, "attempt": 1, "lease_id": "lease-1", "fence": 1, "stage": "running"}]
    status, data = heartbeat(host["credential"], running_jobs=running)
    assert status == 200
    assert data["data"]["cancel_job_ids"] == [JOB_ID]
    assert hook_calls == [(account_id_for(), host["host_id"], running)]
    assert get_host(host["host_id"])["running_jobs"] == 1


def test_heartbeat_hook_failure_does_not_fail_heartbeat(aws, monkeypatch):
    from execution import jobs

    def boom(*_a):
        raise RuntimeError("bug")

    monkeypatch.setattr(jobs, "on_heartbeat", boom, raising=False)
    host = register_host()
    assert heartbeat(host["credential"])[0] == 200


def test_heartbeat_reads_real_job_items(aws):
    from shared import db

    host = register_host()
    account = account_id_for()
    db.platform_table().put_item(
        Item={
            "pk": f"ACCT#{account}#JOBS",
            "sk": f"JOB#{JOB_ID}",
            "account_id": account,
            "job_id": JOB_ID,
            "host_id": host["host_id"],
            "status": "cancelling",
        }
    )
    _status, data = heartbeat(host["credential"], running_jobs=[{"job_id": JOB_ID}])
    assert data["data"]["cancel_job_ids"] == [JOB_ID]


# ---------------------------------------------------------------- PATCH


def test_patch_execution_enabled_requires_confirm(aws):
    host = register_host()
    path = {"hostId": host["host_id"]}
    status, data = dash("PATCH /v1/hosts/{hostId}", path_params=path, body={"execution_enabled": True})
    assert status == 422 and data["error"]["code"] == "confirmation_required"
    status, data = dash(
        "PATCH /v1/hosts/{hostId}", path_params=path, body={"execution_enabled": True, "confirm": "yes"}
    )
    assert status == 422
    assert get_host(host["host_id"])["execution_enabled"] is False
    enabled = enable_host(host["host_id"])
    assert enabled["execution_enabled"] is True and enabled["version"] == 2
    # Disabling needs no confirmation.
    status, data = dash("PATCH /v1/hosts/{hostId}", path_params=path, body={"execution_enabled": False})
    assert status == 200 and data["data"]["execution_enabled"] is False
    status, audit = dash("GET /v1/audit")
    actions = [a["action"] for a in audit["data"]["items"]]
    assert actions.count("host.updated") == 2
    host_audit = dash("GET /v1/hosts/{hostId}/audit", path_params=path)[1]["data"]["items"]
    assert [a["action"] for a in host_audit][:2] == ["host.updated", "host.updated"]


def test_patch_fields_validation_and_concurrency(aws):
    project = create_project()
    host = register_host()
    path = {"hostId": host["host_id"]}
    body = {
        "display_name": "Renamed",
        "tags": ["gpu", "linux"],
        "maintenance": True,
        "max_concurrent": 4,
        "supported_project_ids": [project],
        "thresholds": {"cpu_warning_percent": 80},
        "expected_version": 1,
    }
    status, data = dash("PATCH /v1/hosts/{hostId}", path_params=path, body=body)
    assert status == 200, data
    data = data["data"]
    assert data["display_name"] == "Renamed" and data["status"] == "maintenance"
    assert data["thresholds"]["cpu_warning_percent"] == 80 and data["supported_project_ids"] == [project]
    status, data = dash(
        "PATCH /v1/hosts/{hostId}", path_params=path, body={"maintenance": False, "expected_version": 1}
    )
    assert status == 409 and data["error"]["code"] == "version_conflict"
    for bad in (
        {"max_concurrent": 0},
        {"tags": ["bad tag!"]},
        {"thresholds": {"gpu": 1}},
        {"supported_project_ids": ["prj_" + "z" * 26]},
        {"hostname": "x"},
        {"enabled": "yes"},
    ):
        assert dash("PATCH /v1/hosts/{hostId}", path_params=path, body=bad)[0] == 422, bad


def test_heartbeat_does_not_conflict_with_user_edits(aws):
    host = register_host()
    heartbeat(host["credential"])
    status, _data = dash(
        "PATCH /v1/hosts/{hostId}", path_params={"hostId": host["host_id"]}, body={"tags": ["a"], "expected_version": 1}
    )
    assert status == 200


# ---------------------------------------------------------------- revoke / deregister


def test_deregister_revokes_disables_and_cancels(aws, monkeypatch):
    from execution import jobs

    calls = []
    monkeypatch.setattr(jobs, "on_host_deregistered", lambda *a: calls.append(a) or 1, raising=False)
    host = register_host()
    heartbeat(host["credential"])
    status, data = dash("POST /v1/hosts/{hostId}/deregister", path_params={"hostId": host["host_id"]})
    assert status == 200
    assert data["data"]["status"] == "disabled" and data["data"]["deregistered_at"]
    assert calls and calls[0][1] == host["host_id"]
    assert orch(f"GET {ORCH}/config", host["credential"])[0] == 401
    status, data = dash("PATCH /v1/hosts/{hostId}", path_params={"hostId": host["host_id"]}, body={"enabled": True})
    assert status == 409
    overview = dash("GET /v1/infrastructure/overview")[1]["data"]
    assert overview["hosts"]["total"] == 0


def test_revoke_credentials_route(aws):
    host = register_host()
    status, data = dash("POST /v1/hosts/{hostId}/revoke-credentials", path_params={"hostId": host["host_id"]})
    assert status == 200 and data["data"]["host_id"] == host["host_id"]
    assert orch(f"GET {ORCH}/config", host["credential"])[0] == 401
    assert host["credential"] not in str(data)


# ---------------------------------------------------------------- worktrees


def test_worktrees_report_and_list(aws):
    host = register_host()
    report = {
        "worktrees": [
            {
                "worktree_id": "wt-1",
                "repository_ref": "app",
                "branch": "task/pml-1",
                "head_sha": "a" * 40,
                "dirty": True,
                "stale": False,
                "job_id": JOB_ID,
                "owner": "orchestrator",
            },
            {"worktree_id": "wt-2", "repository_ref": "app", "owner": "owner"},
        ]
    }
    status, data = orch(f"POST {ORCH}/worktrees", host["credential"], body=report)
    assert status == 200 and data["data"]["accepted"] == 2
    items = dash("GET /v1/hosts/{hostId}/worktrees", path_params={"hostId": host["host_id"]})[1]["data"]["items"]
    assert [w["worktree_id"] for w in items] == ["wt-1", "wt-2"]
    assert items[0]["dirty"] is True and items[0]["job_id"] == JOB_ID
    bad = {"worktrees": [{"worktree_id": "wt", "repository_ref": "app", "path": "/home/alice/app"}]}
    assert orch(f"POST {ORCH}/worktrees", host["credential"], body=bad)[0] == 422
    bad = {"worktrees": [{"worktree_id": "../x", "repository_ref": "app"}]}
    assert orch(f"POST {ORCH}/worktrees", host["credential"], body=bad)[0] == 422


# ---------------------------------------------------------------- list / overview


def test_list_and_overview(aws, monkeypatch):
    from hosts import health

    env = setup_executable_host(max_concurrent=3)
    second = register_host(hostname="build-02", orchestrator_version="0.4.0")
    heartbeat(second["credential"])
    status, data = dash("GET /v1/hosts")
    assert status == 200
    by_id = {h["host_id"]: h for h in data["data"]["items"]}
    assert by_id[env["host_id"]]["available_slots"] == 3
    assert by_id[second["host_id"]]["version_compatible"] is False
    counts = {"queued": 2, "running": 1, "failed_recent": 0, "recovery_required": 1}
    monkeypatch.setattr(health, "job_counts", lambda _a: counts)
    overview = dash("GET /v1/infrastructure/overview")[1]["data"]
    assert overview["hosts"]["total"] == 2 and overview["hosts"]["online"] == 2
    assert overview["jobs"]["queued"] == 2
    assert overview["remote_execution_enabled"] is True and overview["emergency_stop"] is False
    versions = {v["version"]: v["compatible"] for v in overview["versions"]}
    assert versions == {"0.5.0": True, "0.4.0": False}
    assert any("older than the minimum" in w["message"] for w in overview["warnings"])
    assert overview["recent_activity"]


def test_job_counts_reads_job_partition(aws):
    from hosts import health
    from shared import db

    account = account_id_for()
    table = db.platform_table()
    for idx, status in enumerate(["queued", "running", "failed", "recovery_required", "completed"]):
        table.put_item(
            Item={
                "pk": f"ACCT#{account}#JOBS",
                "sk": f"JOB#job_{idx:026d}",
                "account_id": account,
                "status": status,
                "finished_at": _iso(10),
            }
        )
    assert health.job_counts(account) == {"queued": 1, "running": 1, "failed_recent": 1, "recovery_required": 1}


# ---------------------------------------------------------------- health evaluator


def test_evaluate_hosts_marks_offline_once(aws, monkeypatch):
    from hosts import health

    host = register_host()
    heartbeat(host["credential"])
    assert health.evaluate_hosts() == {"checked": 0, "offline": 0}
    later = health.now() + timedelta(seconds=601)
    result = health.evaluate_hosts(at=later)
    assert result["offline"] == 1
    assert health.evaluate_hosts(at=later + timedelta(minutes=5))["offline"] == 0  # once
    activity = dash("GET /v1/activity", query={"type": "host.offline"})[1]["data"]["items"]
    assert len(activity) == 1
    # A heartbeat puts the host back on the index and records the reconnection.
    heartbeat(host["credential"])
    assert dash("GET /v1/activity", query={"type": "host.online"})[1]["data"]["items"]
    assert health.evaluate_hosts(at=health.now() + timedelta(seconds=601))["offline"] == 1


def test_evaluate_hosts_respects_account_threshold(aws):
    from hosts import health

    host = register_host()
    enable_execution(delayed_after_seconds=1000, offline_after_seconds=3600)
    heartbeat(host["credential"])
    assert health.evaluate_hosts(at=health.now() + timedelta(seconds=700))["offline"] == 0
    assert health.evaluate_hosts(at=health.now() + timedelta(seconds=3700))["offline"] == 1


def test_evaluate_hosts_skips_heartbeat_race(aws, monkeypatch):
    from hosts import health
    from shared import db

    host = register_host()
    heartbeat(host["credential"])
    original = health._evaluate_one

    def racing(entry, at, cache):
        heartbeat(host["credential"])  # a heartbeat lands between the read and the update
        return original(entry, at, cache)

    monkeypatch.setattr(health, "_evaluate_one", racing)
    assert health.evaluate_hosts(at=health.now() + timedelta(seconds=601))["offline"] == 0
    item = db.platform_table().get_item(Key={"pk": f"ACCT#{account_id_for()}#ORCH", "sk": f"HOST#{host['host_id']}"})
    assert item["Item"].get("offline_notified") is False


# ---------------------------------------------------------------- isolation


HOST_ROUTES = [
    ("GET /v1/hosts/{hostId}", None),
    ("PATCH /v1/hosts/{hostId}", {"display_name": "x"}),
    ("POST /v1/hosts/{hostId}/revoke-credentials", {}),
    ("POST /v1/hosts/{hostId}/deregister", {}),
    ("GET /v1/hosts/{hostId}/heartbeats", None),
    ("GET /v1/hosts/{hostId}/audit", None),
    ("GET /v1/hosts/{hostId}/worktrees", None),
]


@pytest.mark.parametrize("route,body", HOST_ROUTES)
def test_cross_account_host_routes_404(aws, route, body):
    host = register_host("user-a")
    status, data = dash(route, "user-b", path_params={"hostId": host["host_id"]}, body=body)
    assert status == 404, data
    status, _ = dash(route, "user-b", path_params={"hostId": "hst_bogus"}, body=body)
    assert status == 404
    # user-a's host is untouched.
    detail = get_host(host["host_id"], "user-a")
    assert detail["enabled"] is True and detail["display_name"] == "Build host 01"
    assert orch(f"GET {ORCH}/config", host["credential"])[0] == 200


def test_cross_account_lists_and_overview(aws):
    setup_executable_host("user-a")
    assert dash("GET /v1/hosts", "user-b")[1]["data"]["items"] == []
    overview = dash("GET /v1/infrastructure/overview", "user-b")[1]["data"]
    assert overview["hosts"]["total"] == 0 and overview["remote_execution_enabled"] is False


def test_no_secret_in_dashboard_responses(aws):
    host = register_host()
    orch(f"POST {ORCH}/credentials/rotate", host["credential"], request_id=str(uuid.uuid4()))
    for route in ("GET /v1/hosts", "GET /v1/hosts/enrollment-tokens", "GET /v1/infrastructure/overview"):
        text = str(dash(route)[1])
        assert "pmlh_" not in text and "pmle_" not in text and "key_hash" not in text
    text = str(get_host(host["host_id"])) + str(
        dash("GET /v1/hosts/{hostId}/audit", path_params={"hostId": host["host_id"]})[1]
    )
    assert "pmlh_" not in text and "hash" not in text
    assert CONFIRM  # imported for completeness


# ---------------------------------------------------------------- host package compatibility (v0.5 integration)


def test_raw_provider_version_lines_are_reduced_to_a_token(aws):
    providers = [
        {"provider": "claude_code", "available": True, "version": "2.1.0 (Claude Code)", "authenticated": None},
        {"provider": "simulated", "available": True, "version": "simulated 0.5.0", "authenticated": None},
        {"provider": "codex", "available": True, "version": "no digits here", "authenticated": None},
    ]
    host = register_host(providers=providers)
    status, data = heartbeat(host["credential"], providers=providers)
    assert status == 200, data
    stored = {p["provider"]: p["version"] for p in get_host(host["host_id"])["providers"]}
    assert stored == {"claude_code": "2.1.0", "simulated": "0.5.0", "codex": None}
    bad = [{"provider": "simulated", "available": True, "version": 5}]
    assert heartbeat(host["credential"], providers=bad)[0] == 422


def test_worktree_reports_ignore_reported_at(aws):
    host = register_host()
    report = {
        "worktree_id": "wtr_abc",
        "repository_ref": "app",
        "branch": "pml/task-1",
        "dirty": False,
        "stale": False,
        "owner": "orchestrator",
        "reported_at": "2026-12-07T00:00:00.000Z",
    }
    status, data = orch(f"POST {ORCH}/worktrees", host["credential"], body={"worktrees": [report]})
    assert status == 200 and data["data"] == {"accepted": 1}, data
    status, data = orch(f"POST {ORCH}/worktrees", host["credential"], body={"worktrees": [{**report, "path": "/x"}]})
    assert status == 422


def test_heartbeat_tells_the_host_to_stop_jobs_it_no_longer_owns(aws, monkeypatch):
    from hosts import health

    host = register_host()
    jobs = [
        {"job_id": JOB_ID, "host_id": host["host_id"], "status": "recovery_required"},
        {"job_id": OTHER_JOB, "host_id": host["host_id"], "status": "running", "lease_id": "lse_new"},
    ]
    monkeypatch.setattr(health, "load_jobs", lambda _a, _ids: jobs)
    running = [{"job_id": JOB_ID, "lease_id": "lse_old"}, {"job_id": OTHER_JOB, "lease_id": "lse_new"}]
    assert heartbeat(host["credential"], running_jobs=running)[1]["data"]["cancel_job_ids"] == [JOB_ID]
    running[1]["lease_id"] = "lse_old"  # an older lease of a re-claimed job
    assert heartbeat(host["credential"], running_jobs=running)[1]["data"]["cancel_job_ids"] == [JOB_ID, OTHER_JOB]


def test_provider_capabilities_are_stored_and_unknown_keys_dropped(aws):
    caps = {
        "installed": True,
        "enabled": True,
        "verified": True,
        "version": "2.1.300 (Claude Code)",
        "auth_status": "unauthenticated",
        "execution_available": True,
        "cost_enforcement": "provider_reported",
        "usage_reporting": "tokens_and_cost",
        "live_usage": True,
        "cancellation": "process_group",
        "resource_isolation": "none",
        "future_field": {"nested": "x"},  # a newer host: dropped, never a 422
        "home": "/home/someone",
    }
    providers = [
        {
            "provider": "claude_code",
            "available": True,
            "version": "2.1.300",
            "authenticated": False,
            "capabilities": caps,
        },
        {"provider": "codex", "available": False, "capabilities": {"cost_enforcement": "bogus", "installed": "yes"}},
    ]
    host = register_host(providers=providers)
    status, data = heartbeat(host["credential"], providers=providers)
    assert status == 200, data
    stored = {p["provider"]: p for p in get_host(host["host_id"])["providers"]}
    got = stored["claude_code"]["capabilities"]
    assert got["auth_status"] == "unauthenticated" and got["version"] == "2.1.300" and got["live_usage"] is True
    assert "future_field" not in got and "home" not in got
    assert "capabilities" not in stored["codex"]  # only invalid values: nothing stored
    assert heartbeat(host["credential"], providers=[{**providers[0], "capabilities": "x"}])[0] == 200
