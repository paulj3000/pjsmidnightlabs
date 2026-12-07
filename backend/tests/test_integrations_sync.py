"""Integration engine: synchronization (import, incremental, ownership, conflicts, loops, webhooks, retries)."""

from __future__ import annotations

import json

from fake_trello import (
    APP_SECRET,
    connect,
    integ,
    process,
    standard_board,
    tid,
    webhook_event,
)
from work_helpers import create_project, work

from backend_helpers import dash, drain, sqs_event
from integrations import processor, store, sync, webhook


def _bind(cid: str, pid: str, setup: dict, sub: str = "user-a", **extra) -> dict:
    body = {
        "container_id": setup["board"]["id"],
        "project_id": pid,
        "list_status_map": {
            setup["lists"]["Backlog"]["id"]: "backlog",
            setup["lists"]["Doing"]["id"]: "in_development",
            setup["lists"]["Review"]["id"]: "code_review",
        },
        "label_priority_map": {setup["labels"]["Urgent"]["id"]: "critical"},
        "label_type_map": {setup["labels"]["Bug"]["id"]: "bug", setup["labels"]["Feature"]["id"]: "feature"},
        "status_sync_policy": "import_only",
        **extra,
    }
    status, resp = integ("POST", "/{connectionId}/bindings", sub, params={"connectionId": cid}, body=body)
    assert status == 201, resp
    return resp["data"]


def _tasks(pid: str, sub: str = "user-a") -> dict[str, dict]:
    status, body = dash("GET /v1/projects/{projectId}/tasks", sub, path_params={"projectId": pid})
    assert status == 200, body
    data = body["data"]
    return {t["title"]: t for t in (data["items"] if isinstance(data, dict) else data)}


def _task(pid: str, task_id: str) -> dict:
    status, body = work("GET", "/tasks/{taskId}", pid, params={"taskId": task_id})
    assert status == 200, body
    return body["data"]


def _account_id(sub: str = "user-a") -> str:
    return dash("GET /v1/account", sub)[1]["data"]["account_id"]


def _setup(trello, aws, **binding):
    setup = standard_board(trello)
    pid = create_project()
    conn = connect()
    bnd = _bind(conn["connection_id"], pid, setup, **binding)
    process(aws)
    return setup, pid, conn, bnd


def _webhook(trello, aws, cid: str, card: dict, action_type="updateCard", action_id=None) -> list:
    resp = webhook.handler(webhook_event(cid, trello.webhook_payload(card, action_type, action_id)), None)
    assert resp["statusCode"] == 200, resp
    return process(aws)


# ---------------------------------------------------------------- import


def test_initial_import_maps_lists_labels_comments_members_and_custom_fields(trello, aws):
    setup, pid, conn, bnd = _setup(
        trello, aws, field_ownership={"assignees": "external"}, import_comments=True, import_members=True
    )
    tasks = _tasks(pid)
    assert set(tasks) == {"Login page", "Crash on save"}  # the archived card is not imported
    login, crash = tasks["Login page"], tasks["Crash on save"]
    assert login["status"] == "backlog" and login["type"] == "feature"
    assert login["description"] == "Users can sign in" and login["due_date"] == "2027-01-15"
    assert login["labels"] == ["Feature"] and login["assigned_developer"] == "dana"
    assert crash["status"] == "in_development" and crash["type"] == "bug" and crash["priority"] == "critical"
    assert sorted(crash["labels"]) == ["Bug", "Urgent"]
    detail = _task(pid, login["task_id"])
    ref = detail["external_refs"][0]
    assert ref["provider"] == "trello" and ref["connection_id"] == conn["connection_id"]
    assert ref["external_id"] == setup["cards"]["login"]["id"] and ref["url"].startswith("https://trello.com/c/")
    _status, comments = work("GET", "/tasks/{taskId}/comments", pid, params={"taskId": login["task_id"]})
    assert [c["body"] for c in comments["data"]["items"]] == ["Please add SSO later"]
    assert comments["data"]["items"][0]["author"] == "trello:dana"
    # history records the synchronization as a non-user actor
    _status, hist = work("GET", "/tasks/{taskId}/history", pid, params={"taskId": crash["task_id"]})
    transitions = [h for h in hist["data"]["items"] if h["type"] == "transition"]
    assert transitions and all(h["actor_type"] == "sync" for h in transitions)
    # synchronization state with provenance, base hashes and custom fields
    xres = store.get_xres(_account_id(), conn["connection_id"], "card", setup["cards"]["login"]["id"])
    assert xres["task_id"] == login["task_id"] and xres["provenance"]["op"] == "import"
    assert set(xres["base"]) == {"title", "description", "status", "due_date", "labels", "assignees"}
    assert xres["custom_fields"] == {"Estimate": "3"} and int(xres["sync_version"]) == 1
    runs = integ("GET", "/{connectionId}/sync-runs", params={"connectionId": conn["connection_id"]})[1]["data"]
    assert runs["items"][0]["counts"]["created"] == 2 and runs["items"][0]["status"] == "succeeded"
    # re-running the import never duplicates
    integ(
        "POST",
        "/{connectionId}/bindings/{bindingId}/sync",
        params={"connectionId": conn["connection_id"], "bindingId": bnd["binding_id"]},
    )
    process(aws)
    assert len(_tasks(pid)) == 2


def test_incremental_sync_applies_only_external_owned_fields(trello, aws):
    setup, pid, conn, bnd = _setup(trello, aws, field_ownership={"description": "midnight_labs"})
    login = setup["cards"]["login"]
    task = _tasks(pid)["Login page"]
    trello.edit_card(login, name="Login page v2", desc="Changed in Trello", list=setup["lists"]["Review"])
    trello.add_comment(login, "Second comment")
    account_id = _account_id()
    msg = {"type": "sync", "account_id": account_id, "connection_id": conn["connection_id"]}
    msg.update({"binding_id": bnd["binding_id"], "mode": "incremental"})
    processor.handler(sqs_event([{"messageId": "m1", "body": json.dumps(msg)}]), None)
    updated = _task(pid, task["task_id"])
    assert updated["title"] == "Login page v2"
    assert updated["description"] == "Users can sign in"  # Midnight Labs owns the description
    assert updated["status"] == "code_review"  # backlog -> ... -> code_review through the workflow
    _status, comments = work("GET", "/tasks/{taskId}/comments", pid, params={"taskId": task["task_id"]})
    assert [c["body"] for c in comments["data"]["items"]] == ["Please add SSO later", "Second comment"]
    xres = store.get_xres(account_id, conn["connection_id"], "card", login["id"])
    assert int(xres["sync_version"]) == 2 and xres["provenance"]["op"] == "incremental"


def test_sync_never_verifies_or_completes(trello, aws):
    from integrations import taskbridge

    _setup_obj, pid, _conn, _bnd = _setup(trello, aws)
    task = _tasks(pid)["Login page"]
    raw = taskbridge.get_task(_account_id(), pid, task["task_id"])
    for target in ("verified", "completed"):
        try:
            taskbridge.transition(_account_id(), pid, raw, target, "integration:trello")
        except taskbridge.TaskSyncError as exc:
            assert exc.code == "status_not_applied"
        else:  # pragma: no cover
            raise AssertionError("a sync must never verify or complete a task")


# ---------------------------------------------------------------- conflicts


def test_shared_field_changed_on_both_sides_creates_conflict_and_resolutions(trello, aws):
    setup, pid, conn, _bnd = _setup(trello, aws, field_ownership={"title": "shared", "due_date": "shared"})
    cid = conn["connection_id"]
    login = setup["cards"]["login"]
    task = _tasks(pid)["Login page"]
    status, body = work(
        "PATCH", "/tasks/{taskId}", pid, params={"taskId": task["task_id"]}, body={"title": "Login (ML)"}
    )
    assert status == 200, body
    trello.edit_card(login, name="Login (Trello)", due="2027-02-01T00:00:00.000Z")
    _webhook(trello, aws, cid, login)
    current = _task(pid, task["task_id"])
    assert current["title"] == "Login (ML)"  # no last-write-wins
    assert current["due_date"] == "2027-02-01"  # only the external side changed the due date
    assert current["external_refs"][0]["sync_status"] == "conflict"
    status, body = integ("GET", "/conflicts", query={"project_id": pid, "status": "open"})
    assert status == 200
    [conflict] = body["data"]["items"]
    assert conflict["field"] == "title" and conflict["midnight_labs_value"] == "Login (ML)"
    assert conflict["external_value"] == "Login (Trello)" and conflict["task_key"] == task["key"]
    # the same conflict is refreshed, not duplicated, by later deliveries
    _webhook(trello, aws, cid, login)
    assert len(integ("GET", "/conflicts", query={"status": "open"})[1]["data"]["items"]) == 1
    params = {"conflictId": conflict["conflict_id"]}
    status, body = integ("POST", "/conflicts/{conflictId}/resolve", params=params, body={"resolution": "nope"})
    assert status == 422
    status, body = integ("POST", "/conflicts/{conflictId}/resolve", params=params, body={"resolution": "keep_external"})
    assert status == 200 and body["data"]["status"] == "resolved" and body["data"]["resolution"] == "keep_external"
    assert _task(pid, task["task_id"])["title"] == "Login (Trello)"
    status, body = integ("POST", "/conflicts/{conflictId}/resolve", params=params, body={"resolution": "dismiss"})
    assert status == 409
    # keep_midnight_labs: the external value is marked as seen; the next sync does not reopen it
    work("PATCH", "/tasks/{taskId}", pid, params={"taskId": task["task_id"]}, body={"title": "Login (ML 2)"})
    trello.edit_card(login, name="Login (Trello 2)")
    _webhook(trello, aws, cid, login)
    [second] = integ("GET", "/conflicts", query={"status": "open"})[1]["data"]["items"]
    status, body = integ(
        "POST",
        "/conflicts/{conflictId}/resolve",
        params={"conflictId": second["conflict_id"]},
        body={"resolution": "keep_midnight_labs"},
    )
    assert status == 200
    _webhook(trello, aws, cid, login)
    assert integ("GET", "/conflicts", query={"status": "open"})[1]["data"]["items"] == []
    assert _task(pid, task["task_id"])["title"] == "Login (ML 2)"
    status, audit = dash("GET /v1/audit")
    assert sum(e["action"] == "integration.conflict_resolved" for e in audit["data"]["items"]) == 2
    # other accounts see nothing and cannot resolve
    create_project("user-b", "B")
    assert integ("GET", "/conflicts", "user-b")[1]["data"]["items"] == []
    status, _ = integ("GET", "/conflicts", "user-b", query={"project_id": pid})
    assert status == 404
    status, _ = integ(
        "POST", "/conflicts/{conflictId}/resolve", "user-b", params=params, body={"resolution": "dismiss"}
    )
    assert status == 404


# ---------------------------------------------------------------- webhooks


def test_webhook_signature_verification(trello, aws, log_lines):
    setup, _pid, conn, _bnd = _setup(trello, aws)
    cid = conn["connection_id"]
    payload = trello.webhook_payload(setup["cards"]["login"])
    ok = webhook.handler(webhook_event(cid, payload), None)
    assert ok["statusCode"] == 200
    records = drain(aws, "integration_queue_url")
    [message] = [json.loads(r["body"]) for r in records]
    assert message["type"] == "webhook" and message["item_id"] == setup["cards"]["login"]["id"]
    assert set(message) <= {
        "type",
        "account_id",
        "connection_id",
        "event_id",
        "action_type",
        "item_id",
        "container_id",
        "actor_id",
        "occurred_at",
    }  # identifiers only: no card text, no credentials
    bad = webhook.handler(webhook_event(cid, payload, secret="0" * 64), None)
    assert bad["statusCode"] == 401 and "signature" not in json.loads(bad["body"])["error"]["message"].lower()
    missing = webhook_event(cid, payload)
    missing["headers"].pop("x-trello-webhook")
    assert webhook.handler(missing, None)["statusCode"] == 401
    tampered = webhook_event(cid, payload)
    tampered["body"] = tampered["body"].replace("updateCard", "deleteCard")
    assert webhook.handler(tampered, None)["statusCode"] == 401
    assert drain(aws, "integration_queue_url") == []
    assert webhook.handler(webhook_event(cid, method="HEAD"), None)["statusCode"] == 200
    assert webhook.handler(webhook_event("int_" + "0" * 26, payload), None)["statusCode"] == 404
    assert webhook.handler(webhook_event("../etc", payload), None)["statusCode"] == 404
    big = webhook_event(cid, raw=b"{" + b" " * (1024 * 1024 + 10) + b"}")
    assert webhook.handler(big, None)["statusCode"] == 413
    assert APP_SECRET not in "\n".join(log_lines)
    integ("POST", "/{connectionId}/disconnect", params={"connectionId": cid})
    assert webhook.handler(webhook_event(cid, payload), None)["statusCode"] == 410
    assert webhook.handler(webhook_event(cid, method="HEAD"), None)["statusCode"] == 410


def test_webhook_cannot_cross_accounts(trello, aws):
    setup, pid, conn, _bnd = _setup(trello, aws)
    trello.add_token("9" * 64, trello.me["id"])
    other = connect("user-b", token="9" * 64, app_secret="8" * 64)
    payload = trello.webhook_payload(setup["cards"]["login"])
    # user-b's secret cannot sign deliveries for user-a's connection (and vice versa)
    resp = webhook.handler(webhook_event(conn["connection_id"], payload, secret="8" * 64), None)
    assert resp["statusCode"] == 401
    resp = webhook.handler(webhook_event(other["connection_id"], payload), None)
    assert resp["statusCode"] == 401
    # a validly signed delivery to user-b's connection is processed in user-b's account only
    resp = webhook.handler(webhook_event(other["connection_id"], payload, secret="8" * 64), None)
    assert resp["statusCode"] == 200
    [record] = drain(aws, "integration_queue_url")
    assert json.loads(record["body"])["account_id"] == _account_id("user-b")
    processor.handler(sqs_event([record]), None)  # user-b has no binding for that board: ignored
    assert _tasks(pid)["Login page"]["title"] == "Login page"


def test_duplicate_and_out_of_order_webhooks(trello, aws):
    setup, pid, conn, bnd = _setup(trello, aws)
    cid = conn["connection_id"]
    login = setup["cards"]["login"]
    task = _tasks(pid)["Login page"]
    trello.edit_card(login, name="First edit")
    first = trello.webhook_payload(login, action_id=tid())
    trello.edit_card(login, name="Second edit")
    second = trello.webhook_payload(login, action_id=tid())
    # newest delivered first, then the older one, then a redelivery of the newest
    for payload in (second, first, second):
        assert webhook.handler(webhook_event(cid, payload), None)["statusCode"] == 200
    results = process(aws)
    assert all(r["batchItemFailures"] == [] for r in results)
    current = _task(pid, task["task_id"])
    assert current["title"] == "Second edit"  # re-read from Trello: never rolled back
    _status, hist = work("GET", "/tasks/{taskId}/history", pid, params={"taskId": task["task_id"]})
    title_changes = [h for h in hist["data"]["items"] if (h.get("changes") or {}).get("title")]
    assert len(title_changes) == 1
    # a stale read (older than what was already applied) is skipped
    account_id = _account_id()
    adapter = store.adapter(account_id, store.get_connection(account_id, cid))
    item = adapter.get_item(login["id"])
    item.updated_at = "2000-01-01T00:00:00.000Z"
    item.title = "Stale title"
    binding = store.get_binding(account_id, cid, bnd["binding_id"])
    ctx = sync.SyncContext(account_id, store.get_connection(account_id, cid), binding, adapter, "webhook")
    assert sync.import_item(ctx, item) == "stale"
    assert _task(pid, task["task_id"])["title"] == "Second edit"


def test_webhook_for_new_card_creates_task_and_delete_keeps_task(trello, aws):
    setup, pid, conn, _bnd = _setup(trello, aws)
    cid = conn["connection_id"]
    card = trello.add_card(setup["lists"]["Backlog"], "Created later")
    _webhook(trello, aws, cid, card, "createCard")
    assert "Created later" in _tasks(pid)
    _webhook(trello, aws, cid, card, "deleteCard")
    assert "Created later" in _tasks(pid)
    xres = store.get_xres(_account_id(), cid, "card", card["id"])
    assert xres["external_deleted"] is True


# ---------------------------------------------------------------- retries and revocation


def test_rate_limited_sync_is_requeued_with_backoff_then_succeeds(trello, aws, monkeypatch):
    setup = standard_board(trello)
    pid = create_project()
    conn = connect()
    _bind(conn["connection_id"], pid, setup)
    delays = []
    original = store.enqueue

    def enqueue(message, delay_seconds=0):
        delays.append(delay_seconds)
        original(message, 0)

    monkeypatch.setattr(store, "enqueue", enqueue)
    trello.rate_limited = 1
    first = process(aws, rounds=1)
    assert first[0]["batchItemFailures"] == []
    assert delays and delays[0] >= 10  # backoff, never an immediate retry
    [message] = [json.loads(r["body"]) for r in drain(aws, "integration_queue_url")]
    assert message["attempt"] == 1 and message["sync_id"]
    processor.handler(sqs_event([{"messageId": "retry", "body": json.dumps(message)}]), None)
    assert set(_tasks(pid)) == {"Login page", "Crash on save"}
    runs = integ("GET", "/{connectionId}/sync-runs", params={"connectionId": conn["connection_id"]})[1]["data"]
    assert [r["status"] for r in runs["items"]] == ["succeeded"]  # one run, resumed


def test_rate_limit_exhaustion_dead_letters(trello, aws, monkeypatch):
    setup = standard_board(trello)
    pid = create_project()
    conn = connect()
    _bind(conn["connection_id"], pid, setup)
    [record] = drain(aws, "integration_queue_url")
    message = {**json.loads(record["body"]), "attempt": processor.MAX_RATE_LIMIT_ATTEMPTS}
    trello.rate_limited = 5
    result = processor.handler(sqs_event([{"messageId": "x", "body": json.dumps(message)}]), None)
    assert result == {"batchItemFailures": []}
    dlq = aws["sqs"].receive_message(QueueUrl=aws["integration_dlq_url"], MessageAttributeNames=["All"])
    assert dlq["Messages"][0]["MessageAttributes"]["failure_reason"]["StringValue"] == "rate limited too many times"


def test_webhook_rate_limit_is_retried_by_sqs(trello, aws):
    setup, pid, conn, _bnd = _setup(trello, aws)
    trello.edit_card(setup["cards"]["login"], name="Renamed")
    webhook.handler(webhook_event(conn["connection_id"], trello.webhook_payload(setup["cards"]["login"])), None)
    records = drain(aws, "integration_queue_url")
    trello.rate_limited = 1
    result = processor.handler(sqs_event(records), None)
    assert result["batchItemFailures"] == [{"itemIdentifier": records[0]["messageId"]}]
    # the dedupe claim was released, so the redelivery is processed
    result = processor.handler(sqs_event(records), None)
    assert result["batchItemFailures"] == []
    assert "Renamed" in _tasks(pid)


def test_revoked_token_marks_connection_revoked_and_notifies(trello, aws):
    setup, _pid, conn, bnd = _setup(trello, aws)
    cid = conn["connection_id"]
    trello.revoke()
    integ(
        "POST",
        "/{connectionId}/bindings/{bindingId}/sync",
        params={"connectionId": cid, "bindingId": bnd["binding_id"]},
    )
    process(aws)
    current = integ("GET", "/{connectionId}", params={"connectionId": cid})[1]["data"]
    assert current["status"] == "revoked" and current["last_error"]["code"] == "credentials_revoked"
    status, activity = dash("GET /v1/activity")
    revoked = [e for e in activity["data"]["items"] if e["type"] == "trello.connection.revoked"]
    assert revoked and revoked[0]["severity"] == "error"
    runs = integ("GET", "/{connectionId}/sync-runs", params={"connectionId": cid})[1]["data"]["items"]
    assert runs[0]["status"] == "failed" and runs[0]["errors"][0]["code"] == "credentials_revoked"
    # sync stops: manual sync is refused, webhooks are ignored
    status, body = integ(
        "POST",
        "/{connectionId}/bindings/{bindingId}/sync",
        params={"connectionId": cid, "bindingId": bnd["binding_id"]},
    )
    assert status == 409 and body["error"]["code"] == "connection_revoked"
    resp = webhook.handler(webhook_event(cid, trello.webhook_payload(setup["cards"]["login"])), None)
    assert resp["statusCode"] == 200 and drain(aws, "integration_queue_url") == []
    # rotating to a valid token restores the connection
    trello.add_token("7" * 64, trello.me["id"])
    status, body = integ("POST", "/{connectionId}/credentials", params={"connectionId": cid}, body={"token": "7" * 64})
    assert status == 200 and body["data"]["status"] == "active" and body["data"].get("last_error") is None


def test_processor_rejects_malformed_messages_to_dlq(trello, aws):
    bad = [
        {"messageId": "1", "body": "not json"},
        {"messageId": "2", "body": json.dumps({"type": "unknown"})},
        {"messageId": "3", "body": json.dumps({"type": "sync", "account_id": "x", "connection_id": "y"})},
    ]
    assert processor.handler(sqs_event(bad), None) == {"batchItemFailures": []}
    dlq = aws["sqs"].receive_message(QueueUrl=aws["integration_dlq_url"], MaxNumberOfMessages=10)
    assert len(dlq["Messages"]) == 3
