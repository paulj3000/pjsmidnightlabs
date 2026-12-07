"""Integration engine: gated external writes (tasks and QA defects) and loop prevention."""

from __future__ import annotations

import json

from fake_trello import connect, integ, process, standard_board, webhook_event
from qa_helpers import qa
from work_helpers import create_project, work

from backend_helpers import dash
from integrations import store, webhook
from shared import db
from work.keys import work_partition

WRITE_TOKEN = "e" * 64
ALL_WRITES = ["create_item", "update_item", "move_item", "comment"]


def _items(body: dict) -> list:
    data = body["data"]
    return data["items"] if isinstance(data, dict) else data


def _setup(trello, aws, *, write=True, permissions=ALL_WRITES, enable=True, **binding):
    trello.add_token(WRITE_TOKEN, trello.me["id"], write=write)
    setup = standard_board(trello)
    pid = create_project()
    conn = connect(token=WRITE_TOKEN)
    cid = conn["connection_id"]
    body = {
        "container_id": setup["board"]["id"],
        "project_id": pid,
        "list_status_map": {
            setup["lists"]["Backlog"]["id"]: "backlog",
            setup["lists"]["Doing"]["id"]: "in_development",
        },
        "allowed_move_lists": [
            setup["lists"]["Doing"]["id"],
            setup["lists"]["Review"]["id"],
            setup["lists"]["Done"]["id"],
        ],
        "completion_lists": [setup["lists"]["Done"]["id"]],
        **binding,
    }
    status, resp = integ("POST", "/{connectionId}/bindings", params={"connectionId": cid}, body=body)
    assert status == 201, resp
    process(aws)
    patch = {}
    if enable:
        patch["write_enabled"] = True
    if permissions:
        patch["write_permissions"] = permissions
    if patch:
        status, resp = integ("PATCH", "/{connectionId}", params={"connectionId": cid}, body=patch)
        assert status == 200, resp
    return setup, pid, cid, resp_binding(cid)


def resp_binding(cid: str) -> dict:
    return integ("GET", "/{connectionId}/bindings", params={"connectionId": cid})[1]["data"]["items"][0]


def _new_task(pid: str, **fields) -> dict:
    status, body = work("POST", "/tasks", pid, body={"title": "Export me", "description": "From ML", **fields})
    assert status == 201, body
    return body["data"]


def _action(pid: str, task_id: str, sub: str = "user-a", **body):
    return work("POST", "/tasks/{taskId}/external-actions", pid, sub, params={"taskId": task_id}, body=body)


def test_writes_are_disabled_by_default(trello, aws):
    _setup_obj, pid, cid, bnd = _setup(trello, aws, permissions=None, enable=False)
    task = _new_task(pid)
    for action in ("create_card", "update_card", "move_card", "comment", "link_pull_request", "qa_comment"):
        body = {"connection_id": cid, "action": action, "binding_id": bnd["binding_id"], "list_id": "a" * 24}
        body.update({"body": "hi", "repository": "o/r", "number": 1, "note": "n"})
        status, resp = _action(pid, task["task_id"], **body)
        assert status == 403 and resp["error"]["code"] == "external_write_disabled", (action, resp)
    # enabling writes without granting the capability is still refused
    integ("PATCH", "/{connectionId}", params={"connectionId": cid}, body={"write_enabled": True})
    status, resp = _action(pid, task["task_id"], connection_id=cid, action="comment", body="x")
    assert status == 403
    # granting a capability without enabling writes is refused too
    integ(
        "PATCH",
        "/{connectionId}",
        params={"connectionId": cid},
        body={"write_enabled": False, "write_permissions": ["comment"]},
    )
    status, resp = _action(pid, task["task_id"], connection_id=cid, action="comment", body="x")
    assert status == 403
    assert not [c for c in trello.calls if c[0] in ("POST", "PUT") and c[1].startswith("/cards")]


def test_read_only_token_cannot_be_granted_writes(trello, aws):
    _setup_obj, _pid, cid, _bnd = _setup(trello, aws, write=False, permissions=None)
    status, _resp = integ(
        "PATCH", "/{connectionId}", params={"connectionId": cid}, body={"write_permissions": ["comment"]}
    )
    assert status == 422


def test_no_delete_archive_or_close_action_exists(trello, aws):
    _setup_obj, pid, cid, _bnd = _setup(trello, aws)
    task = _new_task(pid)
    for action in ("delete_card", "archive_card", "close_card", "delete"):
        status, _resp = _action(pid, task["task_id"], connection_id=cid, action=action)
        assert status == 422
    conn = integ("GET", "/{connectionId}", params={"connectionId": cid})[1]["data"]
    assert not {"delete_item", "archive_item", "close_item"} & set(conn["capabilities"])
    # disconnecting never removes cards either
    cards_before = set(trello.cards)
    integ("POST", "/{connectionId}/disconnect", params={"connectionId": cid})
    assert set(trello.cards) == cards_before and not any(
        c["closed"] for c in trello.cards.values() if c["name"] != "Archived card"
    )
    assert not [c for c in trello.calls if c[0] == "DELETE" and c[1].startswith("/cards")]


def test_create_update_move_and_comment_with_loop_prevention(trello, aws):
    setup, pid, cid, bnd = _setup(trello, aws, field_ownership={"title": "midnight_labs", "description": "shared"})
    task = _new_task(pid)
    status, resp = _action(pid, task["task_id"], connection_id=cid, action="create_card", binding_id=bnd["binding_id"])
    assert status == 200, resp
    result = resp["data"]
    assert result["action"] == "create_card" and result["status"] == "done" and result["url"].startswith("https://")
    card = trello.cards[result["external_id"]]
    assert card["name"] == "Export me" and card["desc"] == "From ML"
    assert card["idList"] == setup["lists"]["Doing"]["id"]  # first authorized list (task is in backlog)
    detail = work("GET", "/tasks/{taskId}", pid, params={"taskId": task["task_id"]})[1]["data"]
    assert detail["external_refs"][0]["external_id"] == card["id"]
    status, resp = _action(pid, task["task_id"], connection_id=cid, action="create_card", binding_id=bnd["binding_id"])
    assert status == 409 and resp["error"]["code"] == "already_linked"
    # the webhook echo of our own write changes nothing
    version_before = detail["version"]
    resp = webhook.handler(webhook_event(cid, trello.webhook_payload(card, "createCard")), None)
    assert resp["statusCode"] == 200
    process(aws)
    after = work("GET", "/tasks/{taskId}", pid, params={"taskId": task["task_id"]})[1]["data"]
    assert after["version"] == version_before and after["title"] == "Export me"
    # update_card exports Midnight Labs-owned fields only, and its echo is ignored too
    work("PATCH", "/tasks/{taskId}", pid, params={"taskId": task["task_id"]}, body={"title": "Renamed in ML"})
    status, resp = _action(pid, task["task_id"], connection_id=cid, action="update_card")
    assert status == 200 and card["name"] == "Renamed in ML"
    version_before = work("GET", "/tasks/{taskId}", pid, params={"taskId": task["task_id"]})[1]["data"]["version"]
    webhook.handler(webhook_event(cid, trello.webhook_payload(card)), None)
    process(aws)
    after = work("GET", "/tasks/{taskId}", pid, params={"taskId": task["task_id"]})[1]["data"]
    assert after["version"] == version_before
    assert integ("GET", "/conflicts", query={"status": "open"})[1]["data"]["items"] == []
    # move to an authorized list; unauthorized lists are refused
    status, resp = _action(
        pid, task["task_id"], connection_id=cid, action="move_card", list_id=setup["lists"]["Review"]["id"]
    )
    assert status == 200 and card["idList"] == setup["lists"]["Review"]["id"]
    status, resp = _action(
        pid, task["task_id"], connection_id=cid, action="move_card", list_id=setup["lists"]["Backlog"]["id"]
    )
    assert status == 403
    # comments: progress, pull request reference, QA verification
    for payload in (
        {"action": "comment", "body": "Progress: half done"},
        {"action": "link_pull_request", "repository": "acme/app", "number": 7},
        {"action": "qa_comment", "note": "Manual QA passed on staging"},
    ):
        status, resp = _action(pid, task["task_id"], connection_id=cid, **payload)
        assert status == 200, resp
    texts = [a["data"]["text"] for a in trello.actions if a["data"]["card"]["id"] == card["id"]]
    assert any("Progress: half done" in t for t in texts)
    assert any("https://github.com/acme/app/pull/7" in t for t in texts)
    assert any("Manual QA passed" in t for t in texts)
    # our own comments are not imported back as task comments
    webhook.handler(webhook_event(cid, trello.webhook_payload(card, "commentCard")), None)
    process(aws)
    status, comments = work("GET", "/tasks/{taskId}/comments", pid, params={"taskId": task["task_id"]})
    assert comments["data"]["items"] == []
    status, audit = dash("GET /v1/audit")
    assert sum(e["action"] == "integration.external_write" for e in audit["data"]["items"]) >= 6
    assert not any(c[0] == "PUT" and "closed" in json.dumps(c) for c in trello.calls)


def test_completion_list_requires_verified_task_and_policy(trello, aws):
    setup, pid, cid, bnd = _setup(trello, aws)
    task = _new_task(pid)
    _action(pid, task["task_id"], connection_id=cid, action="create_card", binding_id=bnd["binding_id"])
    done = setup["lists"]["Done"]["id"]
    status, resp = _action(pid, task["task_id"], connection_id=cid, action="move_card", list_id=done)
    assert status == 403  # policy is not export_verified_only
    integ(
        "PATCH",
        "/{connectionId}/bindings/{bindingId}",
        params={"connectionId": cid, "bindingId": bnd["binding_id"]},
        body={"status_sync_policy": "export_verified_only"},
    )
    status, resp = _action(pid, task["task_id"], connection_id=cid, action="move_card", list_id=done)
    assert status == 409 and resp["error"]["code"] == "verification_required"
    # simulate a task a user verified with evidence (the QA flow itself is covered by the work tests)
    account_id = dash("GET /v1/account")[1]["data"]["account_id"]
    db.platform_table().update_item(
        Key={"pk": work_partition(account_id, pid), "sk": f"TASK#{task['task_id']}"},
        UpdateExpression="SET #s = :v",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":v": "verified"},
    )
    status, resp = _action(pid, task["task_id"], connection_id=cid, action="move_card", list_id=done)
    assert status == 200
    card = trello.cards[resp["data"]["external_id"]]
    assert card["idList"] == done and card["closed"] is False


def test_defect_external_actions(trello, aws):
    setup, pid, cid, bnd = _setup(trello, aws)
    status, defect = qa(
        "POST", "/defects", pid, body={"title": "Checkout fails", "severity": "high", "description": "500"}
    )
    assert status == 201, defect
    defect_id = defect["data"]["defect_id"]

    def act(**body):
        return dash(
            "POST /v1/qa/projects/{projectId}/defects/{defectId}/external-actions",
            path_params={"projectId": pid, "defectId": defect_id},
            body={"connection_id": cid, **body},
        )

    status, resp = act(action="create_card", binding_id=bnd["binding_id"])
    assert status == 200, resp
    card = trello.cards[resp["data"]["external_id"]]
    assert card["name"].startswith(defect["data"]["key"]) and "severity: high" in card["desc"]
    status, resp = act(action="qa_comment", note="Retest scheduled")
    assert status == 200
    status, resp = act(action="move_card", list_id=setup["lists"]["Done"]["id"])
    assert status == 403  # completion list never for an unverified defect / without policy
    status, stored = qa("GET", "/defects/{defectId}", pid, params={"defectId": defect_id})
    assert stored["data"]["status"] == "open"  # the defect itself is never changed by external actions


def test_external_actions_cross_account(trello, aws):
    _setup_obj, pid, cid, _bnd = _setup(trello, aws)
    task = _new_task(pid)
    pid_b = create_project("user-b", "B")
    status, _ = _action(pid, task["task_id"], "user-b", connection_id=cid, action="comment", body="x")
    assert status == 404
    task_b = work("POST", "/tasks", pid_b, "user-b", body={"title": "B task"})[1]["data"]
    status, _resp = _action(pid_b, task_b["task_id"], "user-b", connection_id=cid, action="comment", body="x")
    assert status == 404  # another account's connection id is not found
    status, _ = _action(pid, task["task_id"], connection_id="int_" + "0" * 26, action="comment", body="x")
    assert status == 404
    account_id = dash("GET /v1/account")[1]["data"]["account_id"]
    assert store.get_connection(account_id, cid)["write_enabled"] is True
