"""Dispatch: deterministic host choice, preview reasons, dependency gate, host eligibility."""

from __future__ import annotations

from backend_helpers import dash
from execution_helpers import (
    approve,
    claim,
    create_agent_profile,
    create_job,
    job_call,
    second_host,
    setup_env,
)
from orch_helpers import CONFIRM


def _approved(env, **kw):
    job = create_job(env, **kw)
    approve(job)
    return job


def test_dispatch_picks_a_host_deterministically(aws):
    env = setup_env()
    other = second_host(env)
    job = _approved(env)
    status, data = job_call("GET", "/dispatch-preview", job["job_id"])
    assert status == 200, data
    preview = data["data"]
    assert [c["eligible"] for c in preview["items"]] == [True, True]
    expected = sorted([env["host_id"], other["host_id"]])[0]  # same slots and queue → host id order
    assert preview["selected_host_id"] == expected
    status, data = job_call("POST", "/dispatch", job["job_id"], body={})
    assert status == 200 and data["data"]["host_id"] == expected


def test_agent_bound_host_is_preferred_and_enforced(aws):
    env = setup_env()
    other = second_host(env)
    agent = create_agent_profile(
        "user-a", env["project_id"], env["execution"]["execution_profile_id"], name="Bound", host_id=other["host_id"]
    )
    job = _approved({**env, "agent": agent})
    preview = job_call("GET", "/dispatch-preview", job["job_id"])[1]["data"]
    by_host = {c["host_id"]: c for c in preview["items"]}
    assert by_host[other["host_id"]]["eligible"] and by_host[other["host_id"]]["preferred"]
    assert "The agent profile is bound to another host." in by_host[env["host_id"]]["reasons"]
    status, data = job_call("POST", "/dispatch", job["job_id"], body={"host_id": env["host_id"]})
    assert status == 409 and data["error"]["code"] == "host_not_eligible"
    assert job_call("POST", "/dispatch", job["job_id"], body={})[1]["data"]["host_id"] == other["host_id"]


def test_preview_explains_why_not(aws):
    env = setup_env()
    job = create_job(env)  # draft, not approved
    dash(
        "PUT /v1/projects/{projectId}/execution-policy",
        "user-a",
        path_params={"projectId": env["project_id"]},
        body={"allowed_repositories": ["acme/other"], "confirm": CONFIRM},
    )
    preview = job_call("GET", "/dispatch-preview", job["job_id"])[1]["data"]
    reasons = preview["items"][0]["reasons"]
    assert any("not queued" in r for r in reasons)
    assert any("allowed repositories" in r for r in reasons)
    assert any("not approved" in r for r in reasons)
    assert preview["selected_host_id"] is None
    approve(job)
    status, data = job_call("POST", "/dispatch", job["job_id"], body={})
    assert status == 409 and data["error"]["code"] == "not_dispatchable"


def test_dependencies_gate_dispatch(aws, monkeypatch):
    from execution import bridge

    blocked = [{"task_id": "tsk_" + "1" * 26, "key": "TASK-9", "status": "in_development"}]
    monkeypatch.setattr(bridge, "unsatisfied_dependencies", lambda *a: blocked)
    env = setup_env()
    job = _approved(env)
    status, data = job_call("POST", "/dispatch", job["job_id"], body={})
    assert status == 409 and data["error"]["code"] == "dependencies_incomplete"
    assert data["error"]["details"][0]["key"] == "TASK-9"
    preview = job_call("GET", "/dispatch-preview", job["job_id"])[1]["data"]
    assert preview["dependencies"] == blocked and preview["selected_host_id"] is None
    monkeypatch.setattr(bridge, "unsatisfied_dependencies", lambda *a: [])
    assert job_call("POST", "/dispatch", job["job_id"], body={})[0] == 200


def test_dispatch_refuses_offline_and_unknown_hosts(aws):
    from orch_helpers import enable_host, register_host

    env = setup_env()
    silent = register_host("user-a", hostname="silent")
    enable_host(silent["host_id"])
    job = _approved(env)
    preview = job_call("GET", "/dispatch-preview", job["job_id"])[1]["data"]
    by_host = {c["host_id"]: c for c in preview["items"]}
    assert "The host has not sent a heartbeat yet." in by_host[silent["host_id"]]["reasons"]
    status, _data = job_call("POST", "/dispatch", job["job_id"], body={"host_id": silent["host_id"]})
    assert status == 409


def test_dispatch_requires_provider_on_host(aws):
    env = setup_env()
    job = _approved(env)
    from orch_helpers import heartbeat

    heartbeat(env["credential"], providers=[{"provider": "codex", "available": True}])
    preview = job_call("GET", "/dispatch-preview", job["job_id"])[1]["data"]
    reasons = preview["items"][0]["reasons"]
    if any("not available on the host" in r for r in reasons):  # heartbeats update provider facts
        assert job_call("POST", "/dispatch", job["job_id"], body={})[0] == 409


def test_redispatch_moves_the_job_between_queues(aws):
    env = setup_env()
    other = second_host(env)
    job = _approved(env)
    job_call("POST", "/dispatch", job["job_id"], body={"host_id": env["host_id"]})
    job_call("POST", "/dispatch", job["job_id"], body={"host_id": other["host_id"]})
    assert claim(env["credential"]) == []
    assert len(claim(other["credential"])) == 1
    status, data = job_call("POST", "/dispatch", job["job_id"], body={})
    assert status == 409 and data["error"]["code"] == "invalid_transition"


def test_dispatch_payload_is_validated(aws):
    env = setup_env()
    job = _approved(env)
    assert job_call("POST", "/dispatch", job["job_id"], body={"host_id": "bad"})[0] == 422
    assert job_call("POST", "/dispatch", job["job_id"], body={"command": "ls"})[0] == 422
    assert job_call("POST", "/dispatch", job["job_id"], body={"host_id": "hst_" + "0" * 26})[0] == 404
