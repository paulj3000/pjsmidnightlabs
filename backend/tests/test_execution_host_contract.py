"""Server choices that the host Orchestrator package relies on (see orchestrator/tests/fake_api.py)."""

from __future__ import annotations

import hashlib

from execution_helpers import claim, complete, create_job, get_job, job_call, lease, ready_job, setup_env


def test_prompt_hash_is_sha256_of_the_rendered_prompt(aws):
    env = setup_env()
    job = ready_job(env)
    a = claim(env["credential"])[0]
    expected = hashlib.sha256(a["prompt"].encode("utf-8")).hexdigest()
    assert a["prompt_hash"] == expected == job["prompt_hash"]


def test_approve_accepts_a_sha256_prefixed_hash(aws):
    env = setup_env()
    job = create_job(env)
    assert job_call("POST", "/submit", job["job_id"])[1]["data"]["status"] == "awaiting_approval"
    status, data = job_call("POST", "/approve", job["job_id"], body={"prompt_hash": "sha256:" + job["prompt_hash"]})
    assert status == 200 and data["data"]["approved"] is True, data


def test_approve_rejects_stale_version_and_malformed_hash(aws):
    env = setup_env()
    job = create_job(env)
    job_call("POST", "/submit", job["job_id"])
    assert job_call("POST", "/approve", job["job_id"], body={"prompt_hash": "abc"})[0] == 422
    current = get_job(job["job_id"])
    status, data = job_call(
        "POST",
        "/approve",
        job["job_id"],
        body={"prompt_hash": job["prompt_hash"], "expected_version": current["version"] + 5},
    )
    assert status == 409 and data["error"]["code"] == "prompt_changed"


def test_changing_execution_fields_requires_reapproval_even_with_the_same_prompt(aws):
    env = setup_env()
    job = create_job(env)
    job_call("POST", "/submit", job["job_id"])
    job_call("POST", "/approve", job["job_id"], body={"prompt_hash": job["prompt_hash"]})
    approved = get_job(job["job_id"])
    assert approved["status"] == "queued" and approved["approved"] is True
    status, data = job_call("PATCH", "", job["job_id"], body={"target_branch": "pml/other-branch"})
    assert status == 200, data
    changed = get_job(job["job_id"])
    assert changed["prompt_hash"] == approved["prompt_hash"]  # prompt text unchanged
    assert changed["status"] == "awaiting_approval" and changed["approved"] is False


def test_host_shaped_completion_is_accepted(aws):
    env = setup_env()
    ready_job(env)
    a = claim(env["credential"])[0]
    assert lease(env["credential"], a, status="starting", stage="worktree")[0] == 200
    assert lease(env["credential"], a, status="running", stage="agent")[0] == 200
    sha1, sha256 = "a" * 40, "b" * 64
    status, data = complete(
        env["credential"],
        a,
        "completed",
        exit_code=0,
        summary="done",
        branch=a["target_branch"],
        side_effects_possible=True,
        commits=[
            {"sha": sha1, "message": "Add rate limiting token=supersecretvalue123"},
            {"sha": sha256, "message": "Tests"},
        ],
        worktree={
            "worktree_id": "wt_0123456789abcdef",
            "repository_ref": "app",
            "branch": a["target_branch"],
            "head_sha": sha1,
            "dirty": False,
            "uncommitted_files": 0,
        },
        usage={
            "provider_reported": {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.01, "num_turns": 2},
            "estimated": {"duration_seconds": 12.5, "output_bytes": 2048},
        },
    )
    assert status == 200, data
    job = get_job(a["job_id"])
    assert job["status"] == "completed"
    commits = job["result"]["commits"]
    assert [c["sha"] for c in commits] == [sha1, sha256]
    assert all(c["repository"] == "acme/app" for c in commits)
    assert "supersecretvalue123" not in str(commits)
    assert job["result"]["usage"]["estimated"]["output_bytes"] == 2048


def test_completion_commit_limits(aws):
    env = setup_env()
    ready_job(env)
    a = claim(env["credential"])[0]
    too_many = [{"sha": f"{i:040x}", "message": "x"} for i in range(51)]
    for commits in (too_many, [{"sha": "xyz"}], [{"sha": "a" * 40, "exec": "ls"}], [{"sha": "a" * 65}]):
        status, data = complete(env["credential"], a, "completed", commits=commits)
        assert status == 422, (commits[:1], data)


def test_interrupted_maps_side_effects(aws):
    env = setup_env(agent={"max_concurrent": 2})
    ready_job(env)
    ready_job(env)
    a, b = claim(env["credential"], max_jobs=2)
    assert complete(env["credential"], a, "interrupted", side_effects_possible=False)[0] == 200
    assert complete(env["credential"], b, "interrupted", side_effects_possible=True)[0] == 200
    assert get_job(a["job_id"])["status"] == "interrupted"
    assert get_job(b["job_id"])["status"] == "recovery_required"
