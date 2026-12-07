from __future__ import annotations

from qa_helpers import create_case, create_plan, create_project, create_run, finalize, qa

from backend_helpers import dash
from shared import db
from shared.pagination import encode_cursor

SHA = "a" * 40
OTHER_SHA = "b" * 40


def setup(n=2, **plan_fields):
    pid = create_project()
    cases = [create_case(pid, title=f"Case {i}") for i in range(n)]
    plan = create_plan(pid, [c["case_id"] for c in cases], **plan_fields)
    return pid, cases, plan


def ex(method, suffix, pid, run_id, case_id, sub="user-a", **kw):
    return qa(
        method,
        "/runs/{runId}/executions/{caseId}" + suffix,
        pid,
        sub,
        params={"runId": run_id, "caseId": case_id},
        **kw,
    )


def get_run(pid, run_id, sub="user-a"):
    return qa("GET", "/runs/{runId}", pid, sub, params={"runId": run_id})


def account_pk(pid):
    from qa.keys import qa_partition

    account_id = dash("GET /v1/account")[1]["data"]["account_id"]
    return qa_partition(account_id, pid)


def test_create_run_snapshots_cases(aws):
    pid, cases, plan = setup()
    run = create_run(
        pid,
        plan["plan_id"],
        commit_sha=SHA.upper(),
        repository="acme/app",
        branch="main",
        name="Nightly",
        tester="alice",
    )
    assert run["run_id"].startswith("trn_") and run["status"] == "in_progress"
    assert run["commit_sha"] == SHA and run["plan_name"] == "Release plan" and run["environment"] == "staging"
    assert run["counts"] == {
        "total": 2,
        "not_run": 2,
        "passed": 0,
        "failed": 0,
        "blocked": 0,
        "skipped": 0,
        "not_applicable": 0,
        "pass_rate": None,
    }
    assert [e["case_id"] for e in run["executions"]] == [c["case_id"] for c in cases]
    assert all(e["result"] == "not_run" and not e["finalized"] and e["case_version"] == 1 for e in run["executions"])
    status, body = ex("GET", "", pid, run["run_id"], cases[0]["case_id"])
    assert status == 200
    execution = body["data"]
    assert execution["case_snapshot"]["title"] == "Case 0" and execution["case_snapshot"]["version"] == 1
    assert execution["steps"] == [
        {"index": 1, "result": "not_run", "evidence_ids": []},
        {"index": 2, "result": "not_run", "evidence_ids": []},
    ]
    assert execution["corrections"] == [] and execution["version"] == 1
    # Starting a run moves a draft plan to in_progress.
    plan_after = qa("GET", "/plans/{planId}", pid, params={"planId": plan["plan_id"]})[1]["data"]
    assert plan_after["status"] == "in_progress"
    activity = dash("GET /v1/activity", query={"category": "qa"})[1]["data"]["items"]
    assert any(e["type"] == "qa.execution_started" for e in activity)


def test_run_validation(aws):
    pid, _cases, plan = setup()
    assert qa("POST", "/runs", pid, body={"plan_id": plan["plan_id"]})[0] == 422  # environment required
    assert qa("POST", "/runs", pid, body={"plan_id": "tpl_x", "environment": "dev"})[0] == 422
    assert (
        qa("POST", "/runs", pid, body={"plan_id": plan["plan_id"], "environment": "dev", "commit_sha": "xyz"})[0] == 422
    )
    other = create_case(pid, title="Not in plan")
    status, body = qa(
        "POST", "/runs", pid, body={"plan_id": plan["plan_id"], "environment": "dev", "case_ids": [other["case_id"]]}
    )
    assert status == 422 and body["error"]["details"][0]["issue"] == "is not in the plan"
    empty = create_plan(pid, name="Empty")
    assert qa("POST", "/runs", pid, body={"plan_id": empty["plan_id"], "environment": "dev"})[0] == 422
    qa("POST", "/plans/{planId}/archive", pid, params={"planId": plan["plan_id"]})
    status, body = qa("POST", "/runs", pid, body={"plan_id": plan["plan_id"], "environment": "dev"})
    assert status == 409 and body["error"]["code"] == "plan_archived"


def test_subset_and_pinned_version(aws):
    pid, cases, plan = setup(3)
    c0 = cases[0]["case_id"]
    qa("PATCH", "/cases/{caseId}", pid, params={"caseId": c0}, body={"title": "Case 0 v2"})
    qa(
        "PUT",
        "/plans/{planId}/cases",
        pid,
        params={"planId": plan["plan_id"]},
        body={"case_ids": [c["case_id"] for c in cases], "pinned_versions": {c0: 1}},
    )
    run = create_run(pid, plan["plan_id"], case_ids=[cases[2]["case_id"], c0])
    assert [e["case_id"] for e in run["executions"]] == [c0, cases[2]["case_id"]]  # plan order
    assert run["executions"][0]["case_version"] == 1 and run["executions"][0]["title"] == "Case 0"


def test_old_run_keeps_old_version_after_case_edit(aws):
    pid, cases, plan = setup(1)
    cid = cases[0]["case_id"]
    old_run = create_run(pid, plan["plan_id"])
    qa(
        "PATCH",
        "/cases/{caseId}",
        pid,
        params={"caseId": cid},
        body={"title": "Edited", "steps": [{"instruction": "Totally new"}]},
    )
    new_run = create_run(pid, plan["plan_id"])
    old_exec = ex("GET", "", pid, old_run["run_id"], cid)[1]["data"]
    new_exec = ex("GET", "", pid, new_run["run_id"], cid)[1]["data"]
    assert old_exec["case_version"] == 1 and old_exec["case_snapshot"]["title"] == "Case 0"
    assert len(old_exec["case_snapshot"]["steps"]) == 2 and len(old_exec["steps"]) == 2
    assert new_exec["case_version"] == 2 and new_exec["case_snapshot"]["steps"][0]["instruction"] == "Totally new"
    # The old run can still be executed against its version's step indexes.
    status, body = ex("PUT", "", pid, old_run["run_id"], cid, body={"steps": [{"index": 2, "result": "passed"}]})
    assert status == 200, body
    assert ex("PUT", "", pid, new_run["run_id"], cid, body={"steps": [{"index": 2, "result": "passed"}]})[0] == 422


def test_save_resume_finalize(aws):
    pid, cases, plan = setup(1)
    cid = cases[0]["case_id"]
    run = create_run(pid, plan["plan_id"], commit_sha=SHA)
    rid = run["run_id"]
    status, body = ex(
        "PUT",
        "",
        pid,
        rid,
        cid,
        body={
            "steps": [{"index": 1, "result": "passed", "actual_result": "Shown", "notes": "fine"}],
            "notes": "halfway",
            "expected_version": 1,
        },
    )
    assert status == 200, body
    saved = body["data"]
    assert saved["version"] == 2 and saved["steps"][0]["result"] == "passed" and saved["notes"] == "halfway"
    assert saved["started_at"] and not saved["finalized"]
    # Resume: a reload returns the saved progress; stale writers conflict.
    assert ex("GET", "", pid, rid, cid)[1]["data"]["steps"][0]["actual_result"] == "Shown"
    status, body = ex("PUT", "", pid, rid, cid, body={"notes": "x", "expected_version": 1})
    assert status == 409 and body["error"]["code"] == "version_conflict"
    # Invalid steps / evidence.
    assert ex("PUT", "", pid, rid, cid, body={"steps": [{"index": 9, "result": "passed"}]})[0] == 422
    assert ex("PUT", "", pid, rid, cid, body={"steps": [{"index": 1, "result": "great"}]})[0] == 422
    assert ex("PUT", "", pid, rid, cid, body={"evidence_ids": ["evd_" + "0" * 26]})[0] == 422  # unknown evidence
    assert ex("PUT", "", pid, rid, cid, body={"evidence_ids": ["evd_" + "0" * 26] * 21})[0] == 422
    assert ex("PUT", "", pid, rid, cid, body={"evidence_ids": ["bad"]})[0] == 422
    # Cannot derive while a step is still not_run, and cannot finalize as not_run.
    status, body = ex("POST", "/finalize", pid, rid, cid, body={})
    assert status == 422 and body["error"]["details"][0]["field"] == "result"
    assert ex("POST", "/finalize", pid, rid, cid, body={"result": "not_run"})[0] == 422
    done = finalize(pid, rid, cid, steps=[{"index": 2, "result": "passed"}])
    assert done["result"] == "passed" and done["finalized"] and done["finalized_at"] and done["executed_by"]
    # Finalized executions are immutable.
    status, body = ex("PUT", "", pid, rid, cid, body={"notes": "change"})
    assert status == 409 and body["error"]["code"] == "execution_finalized"
    assert ex("POST", "/finalize", pid, rid, cid, body={"result": "failed"})[0] == 409
    detail = get_run(pid, rid)[1]["data"]
    assert detail["counts"]["passed"] == 1 and detail["counts"]["pass_rate"] == 100.0
    assert detail["executions"][0]["finalized"] is True
    # CASE latest_* fields are maintained for other modules.
    head = db.platform_table().get_item(Key={"pk": account_pk(pid), "sk": f"CASE#{cid}"})["Item"]
    assert head["latest_result"] == "passed" and head["latest_run_id"] == rid
    assert head["latest_commit_sha"] == SHA and head["latest_environment"] == "staging" and head["latest_result_at"]


def test_evidence_reference_must_exist_in_project(aws):
    pid, cases, plan = setup(1)
    cid = cases[0]["case_id"]
    run = create_run(pid, plan["plan_id"])
    evidence_id = "evd_" + "1" * 26
    db.platform_table().put_item(
        Item={
            "pk": account_pk(pid),
            "sk": f"EVID#{evidence_id}",
            "evidence_id": evidence_id,
            "account_id": dash("GET /v1/account")[1]["data"]["account_id"],
            "status": "available",
        }
    )
    status, body = ex(
        "PUT",
        "",
        pid,
        run["run_id"],
        cid,
        body={"evidence_ids": [evidence_id], "steps": [{"index": 1, "evidence_ids": [evidence_id]}]},
    )
    assert status == 200, body
    assert body["data"]["evidence_ids"] == [evidence_id]
    assert body["data"]["steps"][0]["evidence_ids"] == [evidence_id]


def test_derived_results_and_counts(aws):
    from qa.runs import derive_result

    assert derive_result([{"result": "passed"}, {"result": "failed"}]) == "failed"
    assert derive_result([{"result": "blocked"}, {"result": "not_run"}]) == "blocked"
    assert derive_result([{"result": "passed"}, {"result": "not_run"}]) is None
    assert derive_result([{"result": "not_applicable"}] * 2) == "not_applicable"
    assert derive_result([{"result": "passed"}, {"result": "skipped"}]) == "skipped"
    assert derive_result([{"result": "passed"}, {"result": "not_applicable"}]) == "passed"
    assert derive_result([]) is None

    pid, cases, plan = setup(6)
    run = create_run(pid, plan["plan_id"])
    rid = run["run_id"]
    ids = [c["case_id"] for c in cases]
    finalize(pid, rid, ids[0], result="passed")
    failed = finalize(pid, rid, ids[1], steps=[{"index": 1, "result": "failed"}])
    assert failed["result"] == "failed"
    finalize(pid, rid, ids[2], result="blocked")
    finalize(pid, rid, ids[3], result="skipped")
    finalize(pid, rid, ids[4], result="not_applicable")
    # Explicit passed is refused while a step failed.
    status, body = ex(
        "POST", "/finalize", pid, rid, ids[5], body={"result": "passed", "steps": [{"index": 1, "result": "failed"}]}
    )
    assert status == 422
    # A saved-but-unfinalized result still counts as not_run.
    ex("PUT", "", pid, rid, ids[5], body={"result": "passed"})
    counts = get_run(pid, rid)[1]["data"]["counts"]
    assert counts == {
        "total": 6,
        "not_run": 1,
        "passed": 1,
        "failed": 1,
        "blocked": 1,
        "skipped": 1,
        "not_applicable": 1,
        "pass_rate": 25.0,
    }
    activity = dash("GET /v1/activity", query={"category": "qa"})[1]["data"]["items"]
    failed_events = [e for e in activity if e["type"] == "qa.test_failed"]
    assert len(failed_events) == 1 and failed_events[0]["severity"] == "warning"

    # Completing leaves not_run executions as not run (never passed).
    status, body = qa("POST", "/runs/{runId}/complete", pid, params={"runId": rid})
    assert status == 200, body
    done = body["data"]
    assert done["status"] == "completed" and done["completed_at"]
    assert done["counts"]["not_run"] == 1 and done["counts"]["passed"] == 1
    unfinalized = next(e for e in done["executions"] if e["case_id"] == ids[5])
    assert unfinalized["finalized"] is False
    assert qa("POST", "/runs/{runId}/complete", pid, params={"runId": rid})[0] == 409
    assert ex("PUT", "", pid, rid, ids[5], body={"notes": "late"})[0] == 409
    assert ex("POST", "/finalize", pid, rid, ids[5], body={"result": "passed"})[0] == 409
    activity = dash("GET /v1/activity", query={"category": "qa"})[1]["data"]["items"]
    completed = [e for e in activity if e["type"] == "qa.execution_completed"]
    assert len(completed) == 1


def test_correction_flow(aws):
    pid, cases, plan = setup(1)
    cid = cases[0]["case_id"]
    run = create_run(pid, plan["plan_id"])
    rid = run["run_id"]
    status, body = ex("POST", "/correct", pid, rid, cid, body={"result": "passed", "reason": "x"})
    assert status == 409 and body["error"]["code"] == "execution_not_finalized"
    finalize(pid, rid, cid, result="failed")
    assert ex("POST", "/correct", pid, rid, cid, body={"result": "passed"})[0] == 422  # reason required
    assert ex("POST", "/correct", pid, rid, cid, body={"result": "passed", "reason": "x" * 1001})[0] == 422
    assert ex("POST", "/correct", pid, rid, cid, body={"result": "not_run", "reason": "x"})[0] == 422
    assert ex("POST", "/correct", pid, rid, cid, body={"result": "failed", "reason": "same"})[0] == 422
    qa("POST", "/runs/{runId}/complete", pid, params={"runId": rid})
    status, body = ex("POST", "/correct", pid, rid, cid, body={"result": "passed", "reason": "Wrong env flagged"})
    assert status == 200, body
    corrected = body["data"]
    assert corrected["result"] == "passed" and corrected["finalized"] is True
    assert len(corrected["corrections"]) == 1
    correction = corrected["corrections"][0]
    assert correction["from_result"] == "failed" and correction["to_result"] == "passed"
    assert correction["reason"] == "Wrong env flagged" and correction["actor"] and correction["at"]
    assert get_run(pid, rid)[1]["data"]["counts"]["passed"] == 1
    from qa.common import load_all

    history = load_all(account_pk(pid), f"EXECHIST#{rid}#")
    assert len(history) == 1 and history[0]["to_result"] == "passed" and history[0]["case_id"] == cid
    audit = dash("GET /v1/audit")[1]["data"]["items"]
    assert any(a["action"] == "qa.execution_corrected" for a in audit)
    head = db.platform_table().get_item(Key={"pk": account_pk(pid), "sk": f"CASE#{cid}"})["Item"]
    assert head["latest_result"] == "passed"


def test_correcting_older_run_does_not_override_newer_latest(aws):
    pid, cases, plan = setup(1)
    cid = cases[0]["case_id"]
    old = create_run(pid, plan["plan_id"], commit_sha=SHA)
    finalize(pid, old["run_id"], cid, result="failed")
    new = create_run(pid, plan["plan_id"], commit_sha=OTHER_SHA)
    finalize(pid, new["run_id"], cid, result="blocked")
    ex("POST", "/correct", pid, old["run_id"], cid, body={"result": "passed", "reason": "fix"})
    head = db.platform_table().get_item(Key={"pk": account_pk(pid), "sk": f"CASE#{cid}"})["Item"]
    assert head["latest_result"] == "blocked" and head["latest_run_id"] == new["run_id"]
    assert head["latest_commit_sha"] == OTHER_SHA
    # Each run keeps its own commit's result.
    assert get_run(pid, old["run_id"])[1]["data"]["counts"]["passed"] == 1
    assert get_run(pid, new["run_id"])[1]["data"]["counts"]["passed"] == 0


def test_patch_run_and_abort(aws):
    pid, cases, plan = setup(1)
    run = create_run(pid, plan["plan_id"])
    rp = {"runId": run["run_id"]}
    status, body = qa("PATCH", "/runs/{runId}", pid, params=rp, body={"notes": "Flaky env", "expected_version": 1})
    assert status == 200 and body["data"]["notes"] == "Flaky env" and body["data"]["version"] == 2
    status, body = qa("PATCH", "/runs/{runId}", pid, params=rp, body={"notes": "x", "expected_version": 1})
    assert status == 409
    assert qa("PATCH", "/runs/{runId}", pid, params=rp, body={"status": "completed"})[0] == 422
    status, body = qa("PATCH", "/runs/{runId}", pid, params=rp, body={"status": "aborted"})
    assert status == 200 and body["data"]["status"] == "aborted" and body["data"]["completed_at"]
    assert qa("POST", "/runs/{runId}/complete", pid, params=rp)[0] == 409
    assert ex("PUT", "", pid, run["run_id"], cases[0]["case_id"], body={"notes": "n"})[0] == 409
    assert any(a["action"] == "qa.run_aborted" for a in dash("GET /v1/audit")[1]["data"]["items"])


def test_list_runs_filters_and_cursor(aws):
    pid, cases, plan = setup(1)
    other_plan = create_plan(pid, [cases[0]["case_id"]], name="Other")
    r1 = create_run(pid, plan["plan_id"], commit_sha=SHA, environment="dev")
    r2 = create_run(pid, other_plan["plan_id"], commit_sha=OTHER_SHA)
    r3 = create_run(pid, plan["plan_id"], commit_sha=OTHER_SHA)
    qa("PATCH", "/runs/{runId}", pid, params={"runId": r3["run_id"]}, body={"status": "aborted"})

    def ids(query):
        status, body = qa("GET", "/runs", pid, query=query)
        assert status == 200, body
        return [r["run_id"] for r in body["data"]["items"]], body

    assert ids({})[0] == [r3["run_id"], r2["run_id"], r1["run_id"]]  # newest first
    assert ids({"plan_id": plan["plan_id"]})[0] == [r3["run_id"], r1["run_id"]]
    assert ids({"status": "aborted"})[0] == [r3["run_id"]]
    assert ids({"environment": "dev"})[0] == [r1["run_id"]]
    assert ids({"commit_sha": SHA[:7]})[0] == [r1["run_id"]]
    assert ids({"commit_sha": OTHER_SHA, "plan_id": other_plan["plan_id"]})[0] == [r2["run_id"]]
    first, body = ids({"limit": "1", "plan_id": plan["plan_id"]})
    assert first == [r3["run_id"]]
    cursor = body["pagination"]["next_cursor"]
    second, body = ids({"limit": "1", "plan_id": plan["plan_id"], "cursor": cursor})
    assert second == [r1["run_id"]]
    listed = qa("GET", "/runs", pid)[1]["data"]["items"][0]
    assert "case_results" not in listed and listed["counts"]["pass_rate"] is None
    for bad in (
        "junk",
        encode_cursor("run", "PLAN#tpl_x"),
        encode_cursor("off", 1),
        encode_cursor("run", "RUN#" + "z" * 400),
    ):
        status, body = qa("GET", "/runs", pid, query={"cursor": bad})
        assert status == 400 and body["error"]["code"] == "invalid_cursor", bad
    assert qa("GET", "/runs", pid, query={"plan_id": "nope"})[0] == 422
    assert qa("GET", "/runs", pid, query={"commit_sha": "zz"})[0] == 422


def test_isolation(aws):
    pid, cases, plan = setup(1)
    cid = cases[0]["case_id"]
    run = create_run(pid, plan["plan_id"])
    rid = run["run_id"]
    pid_b = create_project("user-b", "B")
    assert get_run(pid, rid, "user-b")[0] == 404
    assert get_run(pid_b, rid, "user-b")[0] == 404
    assert qa("GET", "/runs", pid, "user-b")[0] == 404
    assert qa("POST", "/runs", pid_b, "user-b", body={"plan_id": plan["plan_id"], "environment": "dev"})[0] == 404
    assert qa("PATCH", "/runs/{runId}", pid, "user-b", params={"runId": rid}, body={"status": "aborted"})[0] == 404
    assert qa("POST", "/runs/{runId}/complete", pid, "user-b", params={"runId": rid})[0] == 404
    assert ex("GET", "", pid, rid, cid, "user-b")[0] == 404
    assert ex("GET", "", pid_b, rid, cid, "user-b")[0] == 404
    assert ex("PUT", "", pid, rid, cid, "user-b", body={"notes": "x"})[0] == 404
    assert ex("POST", "/finalize", pid, rid, cid, "user-b", body={"result": "passed"})[0] == 404
    finalize(pid, rid, cid, result="failed")
    assert ex("POST", "/correct", pid, rid, cid, "user-b", body={"result": "passed", "reason": "x"})[0] == 404
    assert ex("GET", "", pid, rid, cid)[1]["data"]["result"] == "failed"
    # Cursors never cross partitions: B's cursor positions are only applied to B's own partition.
    assert (
        qa("GET", "/runs", pid_b, "user-b", query={"cursor": encode_cursor("run", f"RUN#{rid}")})[1]["data"]["items"]
        == []
    )
    assert get_run(pid, "trn_bad")[0] == 404
    assert ex("GET", "", pid, rid, "tc_bad")[0] == 404
