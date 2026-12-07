import pytest

from backend_helpers import dash, process_reports, send_report


def create(sub="user-a", **fields):
    payload = {"name": "Learning Adventure Island", **fields}
    status, body = dash("POST /v1/projects", sub, body=payload)
    assert status == 201, body
    return body["data"]


def new_key(sub="user-a", **extra):
    status, body = dash("POST /v1/api-keys", sub, body={"name": "k", **extra})
    assert status == 201, body
    return body["data"]


def test_create_and_get_project(aws):
    project = create(
        description="Edu game",
        status="active_development",
        default_development_branch="develop",
        default_production_branch="main",
        website_url="https://example.com",
        development_url="https://dev.example.com",
        production_url="https://example.com/app",
        metadata={"team": "games", "priority": 1},
        settings={"heartbeat_offline_minutes": 30},
    )
    assert project["project_id"].startswith("prj_") and len(project["project_id"]) == 30
    assert project["status"] == "active_development"
    assert project["owner"] == "user-a"
    assert project["metadata"] == {"team": "games", "priority": "1"}
    assert project["settings"]["heartbeat_offline_minutes"] == 30
    assert project["settings"]["branch_inactive_days"] == 7
    assert project["version"] == 1 and project["created_at"] and project["updated_at"]
    status, body = dash("GET /v1/projects/{projectId}", path_params={"projectId": project["project_id"]})
    assert status == 200 and body["data"]["name"] == "Learning Adventure Island"


def test_default_status_is_planning(aws):
    assert create()["status"] == "planning"


@pytest.mark.parametrize(
    "payload,field",
    [
        ({}, "name"),
        ({"name": "  "}, "name"),
        ({"name": "x" * 101}, "name"),
        ({"name": "ok", "status": "shipped"}, "status"),
        ({"name": "ok", "website_url": "javascript:alert(1)"}, "website_url"),
        ({"name": "ok", "default_development_branch": "../etc"}, "default_development_branch"),
        ({"name": "ok", "metadata": {"bad key": "v"}}, "metadata.bad key"),
        ({"name": "ok", "metadata": {"k": {"nested": 1}}}, "metadata.k"),
        ({"name": "ok", "settings": {"unknown": 1}}, "settings.unknown"),
        (
            {"name": "ok", "settings": {"heartbeat_warning_minutes": 30, "heartbeat_offline_minutes": 10}},
            "settings.heartbeat_offline_minutes",
        ),
        ({"name": "ok", "account_id": "acct_x"}, "account_id"),
        ({"name": "ok", "project_id": "prj_x"}, "project_id"),
    ],
)
def test_validation(aws, payload, field):
    status, body = dash("POST /v1/projects", body=payload)
    assert status == 422
    assert any(d["field"] == field for d in body["error"]["details"]), body


def test_duplicate_names_rejected_case_insensitively(aws):
    create()
    status, body = dash("POST /v1/projects", body={"name": "learning adventure ISLAND"})
    assert status == 409 and body["error"]["code"] == "duplicate_name"
    # Different accounts may use the same name.
    assert dash("POST /v1/projects", "user-b", body={"name": "Learning Adventure Island"})[0] == 201


def test_rename_frees_old_name(aws):
    project = create()
    status, body = dash(
        "PATCH /v1/projects/{projectId}", path_params={"projectId": project["project_id"]}, body={"name": "LAI"}
    )
    assert status == 200 and body["data"]["name"] == "LAI" and body["data"]["version"] == 2
    assert dash("POST /v1/projects", body={"name": "Learning Adventure Island"})[0] == 201
    assert dash("POST /v1/projects", body={"name": "lai"})[0] == 409


def test_update_clear_fields_and_optimistic_concurrency(aws):
    project = create(description="d", website_url="https://a.example")
    pid = {"projectId": project["project_id"]}
    status, body = dash(
        "PATCH /v1/projects/{projectId}",
        path_params=pid,
        body={"description": "", "website_url": None, "expected_version": 1},
    )
    assert status == 200
    assert body["data"]["description"] is None and body["data"]["website_url"] is None
    status, body = dash(
        "PATCH /v1/projects/{projectId}", path_params=pid, body={"description": "x", "expected_version": 1}
    )
    assert status == 409 and body["error"]["code"] == "version_conflict"


def test_status_is_managed_explicitly_and_audited(aws):
    project = create()
    pid = {"projectId": project["project_id"]}
    assert dash("PATCH /v1/projects/{projectId}", path_params=pid, body={"status": "testing"})[0] == 200
    _, activity = dash("GET /v1/activity", query={"project_id": project["project_id"]})
    types = [e["type"] for e in activity["data"]["items"]]
    assert "project.status_changed" in types and "project.created" in types
    _status, audit = dash("GET /v1/audit")
    actions = [a["action"] for a in audit["data"]["items"]]
    assert "project.created" in actions and "project.updated" in actions
    assert all(a["actor"] == "user-a" for a in audit["data"]["items"])


def test_agent_messages_never_change_project_status(aws):
    project = create(status="testing")
    key = new_key()
    send_report(
        key["api_key"],
        {"agent": "A", "message": "Released to production!", "status": "released", "project_id": project["project_id"]},
    )
    process_reports(aws)
    _status, body = dash("GET /v1/projects/{projectId}", path_params={"projectId": project["project_id"]})
    assert body["data"]["status"] == "testing"


def test_archive_and_listing_filters(aws):
    a = create()
    create(name="Stocks", status="production", description="Trading bot")
    status, body = dash("POST /v1/projects/{projectId}/archive", path_params={"projectId": a["project_id"]})
    assert status == 200 and body["data"]["status"] == "archived" and body["data"]["archived_at"]
    names = lambda q=None: [p["name"] for p in dash("GET /v1/projects", query=q)[1]["data"]["items"]]  # noqa: E731
    assert names() == ["Stocks"]
    assert sorted(names({"include_archived": "true"})) == ["Learning Adventure Island", "Stocks"]
    assert names({"status": "archived"}) == ["Learning Adventure Island"]
    assert names({"q": "trading"}) == ["Stocks"]
    assert names({"q": "nothing"}) == []
    status, body = dash("GET /v1/projects", query={"status": "bogus"})
    assert status == 400
    # Unarchive restores it.
    assert (
        dash("PATCH /v1/projects/{projectId}", path_params={"projectId": a["project_id"]}, body={"status": "on_hold"})[
            1
        ]["data"]["archived_at"]
        is None
    )


def test_pagination(aws):
    for i in range(5):
        create(name=f"P{i}")
    _, body = dash("GET /v1/projects", query={"limit": "2", "sort": "name"})
    assert [p["name"] for p in body["data"]["items"]] == ["P0", "P1"]
    assert body["pagination"]["total"] == 5
    _status, body = dash(
        "GET /v1/projects", query={"limit": "2", "sort": "name", "cursor": body["pagination"]["next_cursor"]}
    )
    assert [p["name"] for p in body["data"]["items"]] == ["P2", "P3"]


def test_project_limit(aws, monkeypatch):
    monkeypatch.setenv("DEFAULT_MAX_PROJECTS", "2")
    create(name="one")
    create(name="two")
    status, body = dash("POST /v1/projects", body={"name": "three"})
    assert status == 409 and body["error"]["code"] == "project_limit"


def test_link_and_unlink_agents(aws):
    project = create()
    key = new_key()
    send_report(key["api_key"], {"agent": "Builder", "message": "hi"})
    process_reports(aws)
    agent_id = dash("GET /v1/agents")[1]["data"]["items"][0]["agent_id"]
    path = {"projectId": project["project_id"], "agentId": agent_id}
    status, body = dash("PUT /v1/projects/{projectId}/agents/{agentId}", path_params=path)
    assert status == 200 and body["data"]["agent_ids"] == [agent_id]
    assert dash("PUT /v1/projects/{projectId}/agents/{agentId}", path_params=path)[1]["data"]["agent_ids"] == [agent_id]
    status, body = dash("DELETE /v1/projects/{projectId}/agents/{agentId}", path_params=path)
    assert status == 200 and body["data"]["agent_ids"] == []
    assert dash("DELETE /v1/projects/{projectId}/agents/{agentId}", path_params=path)[0] == 404
    bad = {"projectId": project["project_id"], "agentId": "agt_" + "0" * 32}
    assert dash("PUT /v1/projects/{projectId}/agents/{agentId}", path_params=bad)[0] == 404


def test_reported_project_id_associates_agent(aws):
    project = create()
    key = new_key()
    send_report(key["api_key"], {"agent": "Builder", "message": "hi", "project_id": project["project_id"]})
    send_report(key["api_key"], {"agent": "Other", "message": "hi", "project_id": "prj_" + "0" * 26})
    process_reports(aws)
    _status, body = dash("GET /v1/projects/{projectId}", path_params={"projectId": project["project_id"]})
    assert len(body["data"]["agent_ids"]) == 1


def test_cross_account_project_access_is_denied(aws):
    project = create()
    pid = {"projectId": project["project_id"]}
    assert dash("GET /v1/projects/{projectId}", "user-b", path_params=pid)[0] == 404
    assert dash("PATCH /v1/projects/{projectId}", "user-b", path_params=pid, body={"name": "pwned"})[0] == 404
    assert dash("POST /v1/projects/{projectId}/archive", "user-b", path_params=pid)[0] == 404
    assert dash("GET /v1/projects/{projectId}/overview", "user-b", path_params=pid)[0] == 404
    assert dash("GET /v1/projects", "user-b")[1]["data"]["items"] == []
    # user-b's agent cannot be attached to user-a's project, and vice versa.
    key_b = new_key("user-b")
    send_report(key_b["api_key"], {"agent": "Spy", "message": "x", "project_id": project["project_id"]})
    process_reports(aws)
    assert dash("GET /v1/projects/{projectId}", path_params=pid)[1]["data"]["agent_ids"] == []
    agent_b = dash("GET /v1/agents", "user-b")[1]["data"]["items"][0]["agent_id"]
    path = {"projectId": project["project_id"], "agentId": agent_b}
    assert dash("PUT /v1/projects/{projectId}/agents/{agentId}", path_params=path)[0] == 404
    # A key cannot be scoped to another account's project.
    status, _body = dash("POST /v1/api-keys", "user-b", body={"name": "k", "project_id": project["project_id"]})
    assert status == 422


def test_project_scoped_api_key(aws):
    project = create()
    other = create(name="Other")
    key = new_key(project_id=project["project_id"])
    assert key["project_id"] == project["project_id"]
    listed = dash("GET /v1/api-keys")[1]["data"]["items"]
    assert listed[0]["project_id"] == project["project_id"]
    res = send_report(key["api_key"], {"agent": "A", "message": "m", "project_id": other["project_id"]})
    assert res["http_status"] == 403 and res["error"]["code"] == "key_project_mismatch"
    assert send_report(key["api_key"], {"agent": "A", "message": "m"})["http_status"] == 202
    process_reports(aws)
    agent = dash("GET /v1/agents")[1]["data"]["items"][0]
    assert agent["project_id"] == project["project_id"]
    # Rotation keeps the scope.
    _status, rotated = dash("POST /v1/api-keys/{keyId}/rotate", path_params={"keyId": key["key_id"]}, body={})
    assert rotated["data"]["project_id"] == project["project_id"]
