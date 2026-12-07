"""Execution events: ingestion (idempotent, redacted, byte-capped), the log viewer and log downloads."""

from __future__ import annotations

from backend_helpers import dash
from execution_helpers import claim, create_job, host_call, job_call, make_task, ready_job, setup_env
from orch_helpers import account_id_for


def _events(env, a, events):
    body = {"lease_id": a["lease_id"], "fence": a["fence"], "attempt": a["attempt"], "events": events}
    return host_call("events", env["credential"], a["job_id"], body)


def _ev(seq, message, stream="stdout", level="info", **extra):
    return {"seq": seq, "at": "2026-12-07T10:00:00Z", "stream": stream, "level": level, "message": message, **extra}


def _claimed(env):
    ready_job(env)
    return claim(env["credential"])[0]


def test_ingest_is_idempotent_and_listed_in_order(aws):
    env = setup_env()
    a = _claimed(env)
    status, data = _events(env, a, [_ev(2, "second"), _ev(1, "first"), _ev(1, "dup in batch")])
    assert status == 200 and data["data"]["accepted"] == 2, data
    status, data = _events(env, a, [_ev(2, "again"), _ev(3, "third", stream="stderr", level="error")])
    assert data["data"] == {"accepted": 1, "duplicates": 1, "dropped": 0, "truncated": False}
    page = job_call("GET", "/events", a["job_id"])[1]["data"]
    assert [e["message"] for e in page["items"]] == ["first", "second", "third"]
    assert page["complete"] is False


def test_server_side_redaction(aws):
    env = setup_env()
    a = _claimed(env)
    secrets = [
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz",
        "aws key AKIAABCDEFGHIJKLMNOP here",
        "export GITHUB_TOKEN=ghp_abcdefghijklmnopqrstuvwxyz0123",
        "password=hunter22",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----",
        "host cred pmlh_abc123_SECRETSECRETSECRET",
    ]
    events = [_ev(i + 1, s) for i, s in enumerate(secrets)]
    events.append(_ev(99, "structured", stream="event", data={"token": "xyz", "note": "Bearer abcdefghijklmnop"}))
    assert _events(env, a, events)[0] == 200
    items = job_call("GET", "/events", a["job_id"])[1]["data"]["items"]
    text = " ".join(e["message"] for e in items) + str(items[-1]["data"])
    for leaked in (
        "abcdefghijklmnopqrstuvwxyz",
        "AKIAABCDEFGHIJKLMNOP",
        "ghp_",
        "hunter22",
        "MIIabc",
        "SECRETSECRET",
        "xyz",
    ):
        assert leaked not in text, leaked
    assert "[REDACTED]" in text


def test_per_attempt_byte_cap_truncates_once(aws, monkeypatch):
    from execution import jobstore
    from shared import db

    env = setup_env()
    a = _claimed(env)
    key = {"pk": jobstore.job_pk(env["account_id"]), "sk": jobstore.job_sk(a["job_id"])}
    db.platform_table().update_item(
        Key=key, UpdateExpression="SET limits.max_output_bytes = :m", ExpressionAttributeValues={":m": 2500}
    )
    status, data = _events(env, a, [_ev(i, "x" * 1000) for i in range(1, 5)])
    assert status == 200 and data["data"]["accepted"] == 2 and data["data"]["dropped"] == 2
    assert data["data"]["truncated"] is True
    status, data = _events(env, a, [_ev(10, "more")])
    assert data["data"]["accepted"] == 0 and data["data"]["dropped"] == 1
    items = job_call("GET", "/events", a["job_id"])[1]["data"]["items"]
    assert [e["seq"] for e in items] == [1, 2, 3]
    assert items[-1]["stage"] == "truncated" and items[-1]["truncated"] is True
    attempts = job_call("GET", "/history", a["job_id"])[1]["data"]["attempts"]
    assert attempts[0]["log_truncated"] is True


def test_event_validation(aws):
    env = setup_env()
    a = _claimed(env)
    for events in (
        [],
        [_ev(1, "x", stream="stdin")],
        [_ev(-1, "x")],
        [{**_ev(1, "x"), "exec": "ls"}],
        [_ev(1, "x", data={"blob": "y" * 5000})],
        [_ev(i, "x") for i in range(201)],
    ):
        status, data = _events(env, a, events)
        assert status in (413, 422), data
    status, data = _events(env, a, [_ev(1, "z" * 9000)])
    assert status == 200
    item = job_call("GET", "/events", a["job_id"])[1]["data"]["items"][0]
    assert len(item["message"]) == 8000 and item["truncated"] is True


def test_viewer_filters_and_cursor(aws):
    env = setup_env()
    a = _claimed(env)
    events = [_ev(i, f"line {i}", level="error" if i % 5 == 0 else "info") for i in range(1, 21)]
    events.append(_ev(21, "Build FAILED badly", stream="stderr", level="error"))
    _events(env, a, events)
    page = job_call("GET", "/events", a["job_id"], query={"limit": "8"})[1]["data"]
    assert [e["seq"] for e in page["items"]] == list(range(1, 9)) and page["more"] is True
    page2 = job_call("GET", "/events", a["job_id"], query={"limit": "8", "after": page["after"]})[1]["data"]
    assert [e["seq"] for e in page2["items"]] == list(range(9, 17))
    errors = job_call("GET", "/events", a["job_id"], query={"level": "error"})[1]["data"]["items"]
    assert [e["seq"] for e in errors] == [5, 10, 15, 20, 21]
    found = job_call("GET", "/events", a["job_id"], query={"q": "failed", "stream": "stderr"})[1]["data"]["items"]
    assert [e["seq"] for e in found] == [21]
    assert job_call("GET", "/events", a["job_id"], query={"attempt": "1"})[1]["data"]["items"]
    assert job_call("GET", "/events", a["job_id"], query={"attempt": "2"})[1]["data"]["items"] == []
    # Polling from the end returns nothing new but keeps a cursor.
    last = job_call("GET", "/events", a["job_id"], query={"after": page2["after"], "limit": "500"})[1]["data"]
    tail = job_call("GET", "/events", a["job_id"], query={"after": last["after"]})[1]["data"]
    assert tail["items"] == [] and tail["after"]
    for bad in ({"limit": "501"}, {"level": "fatal"}, {"stream": "x"}, {"after": "garbage"}):
        assert job_call("GET", "/events", a["job_id"], query=bad)[0] in (400, 422), bad


def test_cursor_of_another_job_is_rejected(aws):
    env = setup_env(agent={"max_concurrent": 3})
    a = _claimed(env)
    _events(env, a, [_ev(1, "a"), _ev(2, "b")])
    page = job_call("GET", "/events", a["job_id"], query={"limit": "1"})[1]["data"]
    other = create_job(env, task=make_task(env["account_id"], env["project_id"]))
    status, data = job_call("GET", "/events", other["job_id"], query={"after": page["after"]})
    assert status == 400 and data["error"]["code"] == "invalid_cursor"


def test_log_download_is_a_private_presigned_plain_text_export(aws):
    from execution import logs

    env = setup_env()
    a = _claimed(env)
    _events(env, a, [_ev(1, "hello"), _ev(2, "Bearer abcdefghijklmnopqrst")])
    status, data = job_call("GET", "/log-download", a["job_id"])
    assert status == 200, data
    out = data["data"]
    assert out["events"] == 2 and "X-Amz-Expires=300" in out["url"]
    prefix = f"acct/{env['account_id']}/jobs/{a['job_id']}/"
    objects = aws["s3"].list_objects_v2(Bucket=aws["qa_bucket"], Prefix=prefix)["Contents"]
    assert len(objects) == 1
    body = aws["s3"].get_object(Bucket=aws["qa_bucket"], Key=objects[0]["Key"])["Body"].read().decode()
    assert "hello" in body and "abcdefghijklmnopqrst" not in body and "never execute" in body
    assert logs.export_key(env["account_id"], a["job_id"]).startswith(prefix)


def test_events_are_isolated_per_account(aws):
    env = setup_env()
    a = _claimed(env)
    _events(env, a, [_ev(1, "secret plan")])
    account_id_for("user-b")
    assert job_call("GET", "/events", a["job_id"], "user-b")[0] == 404
    assert job_call("GET", "/log-download", a["job_id"], "user-b")[0] == 404
    # Another account's host cannot write events for this job.
    env_b = setup_env("user-b")
    status, _ = host_call(
        "events",
        env_b["credential"],
        a["job_id"],
        {"lease_id": a["lease_id"], "fence": a["fence"], "attempt": 1, "events": [_ev(5, "x")]},
    )
    assert status == 404
    for action in ("lease", "complete"):
        body = {"lease_id": a["lease_id"], "fence": a["fence"], "attempt": 1, "outcome": "completed"}
        if action == "lease":
            body = {"lease_id": a["lease_id"], "fence": a["fence"]}
        assert host_call(action, env_b["credential"], a["job_id"], body)[0] == 404, action
    assert dash("GET /v1/jobs", "user-b")[1]["data"]["items"] == []
