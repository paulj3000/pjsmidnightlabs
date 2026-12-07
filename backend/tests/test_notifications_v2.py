"""Notification Manager v2: stored notifications, dedupe, flood control, preferences, read flags."""

from __future__ import annotations

from rules_helpers import account_id, create_project, inbox, stored
from test_correlation import report, ws  # noqa: F401  (fixture reuse)

from backend_helpers import dash
from notifications import store


def _read(nid: str, sub: str = "user-a"):
    return dash("POST /v1/notifications/{notificationId}/read", sub, path_params={"notificationId": nid})


def test_notify_creates_stored_notification(aws):
    acct = account_id()
    pid = create_project()
    created = store.notify(
        acct, "job.failed", "error", "Job failed", body="exit 1", project_id=pid, link="/orchestrator/jobs/x"
    )
    assert created and created["notification_id"].startswith("ntf_")
    data = inbox()
    items = stored(data)
    assert len(items) == 1
    n = items[0]
    assert n["type"] == n["code"] == "job.failed"
    assert n["notification_severity"] == "critical" and n["severity"] == "error"  # v0.3 vocabulary kept
    assert n["title"] == n["message"] == "Job failed" and n["body"] == "exit 1"
    assert n["unread"] is True and n["project_id"] == pid and n["link"] == "/orchestrator/jobs/x"
    assert data["count"] == data["unread_count"] == 1 and data["dismissed_count"] == 0


def test_notify_is_fail_safe_and_validates(aws):
    acct = account_id()
    assert store.notify(acct, "made.up", "info", "x") is None
    assert store.notify(acct, "job.failed", "catastrophic", "x") is None
    assert store.notify(acct, "job.failed", "info", "   ") is None
    assert store.notify("", "job.failed", "info", "x") is None
    # Unsafe links are dropped, not stored.
    n = store.notify(acct, "job.failed", "info", "x", link="javascript:alert(1)")
    assert n["link"] is None
    n = store.notify(acct, "job.failed", "info", "y", link="//evil.example.com")
    assert n["link"] is None
    assert len(stored(inbox())) == 2


def test_dedupe_within_window(aws, monkeypatch):
    acct = account_id()
    assert store.notify(acct, "host.offline", "warning", "Host offline", dedupe_key="host:1")
    assert store.notify(acct, "host.offline", "warning", "Host offline again", dedupe_key="host:1") is None
    # A different key or type is not a duplicate.
    assert store.notify(acct, "host.offline", "warning", "Host 2 offline", dedupe_key="host:2")
    assert store.notify(acct, "job.failed", "warning", "Other type", dedupe_key="host:1")
    assert len(stored(inbox())) == 3
    # After the window the same key is accepted again.
    real_now = store.now

    def later():
        from datetime import timedelta

        return real_now() + timedelta(seconds=store.DEDUPE_WINDOW_SECONDS + 5)

    monkeypatch.setattr(store, "now", later)
    assert store.notify(acct, "host.offline", "warning", "Host offline later", dedupe_key="host:1")


def test_flood_cap(aws, monkeypatch):
    monkeypatch.setattr(store, "FLOOD_CAP", 3)
    acct = account_id()
    results = [store.notify(acct, "job.failed", "warning", f"n{i}") for i in range(5)]
    assert [r is not None for r in results] == [True, True, True, False, False]
    assert len(stored(inbox())) == 3


def test_preferences_applied_at_creation_and_read(aws):
    acct = account_id()
    store.notify(acct, "job.started", "info", "Started")
    store.notify(acct, "job.failed", "critical", "Failed")
    status, prefs = dash("GET /v1/notifications/preferences")
    assert status == 200 and prefs["data"]["muted_types"] == [] and prefs["data"]["min_severity"] == "info"
    assert prefs["data"]["email"] is False

    status, prefs = dash(
        "PUT /v1/notifications/preferences", body={"muted_types": ["job.completed"], "min_severity": "warning"}
    )
    assert status == 200, prefs
    assert prefs["data"]["muted_types"] == ["job.completed"] and prefs["data"]["min_severity"] == "warning"
    # At read: the older info notification is hidden now.
    assert [n["title"] for n in stored(inbox())] == ["Failed"]
    # At creation: muted / below minimum are not stored.
    assert store.notify(acct, "job.completed", "critical", "Muted") is None
    assert store.notify(acct, "job.started", "info", "Too low") is None
    assert store.notify(acct, "job.failed", "warning", "Kept")
    assert [n["title"] for n in stored(inbox())] == ["Kept", "Failed"]

    for bad in (
        {"min_severity": "loud"},
        {"muted_types": "job.failed"},
        {"muted_types": ["<script>"]},
        {"email": True},
        {"webhook": "https://example.com"},
    ):
        assert dash("PUT /v1/notifications/preferences", body=bad)[0] == 422
    # Other account's preferences are untouched.
    _, other = dash("GET /v1/notifications/preferences", "user-b")
    assert other["data"]["muted_types"] == [] and other["data"]["min_severity"] == "info"


def test_read_unread_and_read_all(aws):
    acct = account_id()
    ids = [store.notify(acct, "job.failed", "warning", f"n{i}")["notification_id"] for i in range(3)]
    assert inbox()["count"] == 3
    status, res = _read(ids[0])
    assert status == 200 and res["data"]["unread"] is False and res["data"]["read_at"]
    assert _read(ids[0])[0] == 200  # idempotent
    data = inbox()
    assert data["count"] == 2 and len(stored(data)) == 3
    assert {n["notification_id"] for n in stored(inbox(status="unread"))} == set(ids[1:])
    status, res = dash("POST /v1/notifications/read-all")
    assert status == 200 and res["data"]["updated"] == 2
    assert inbox()["count"] == 0 and stored(inbox(status="unread")) == []
    assert len(stored(inbox())) == 3  # history kept


def test_filters(aws):
    acct = account_id()
    p1, p2 = create_project(), create_project(name="Two")
    store.notify(acct, "job.failed", "critical", "A", project_id=p1)
    store.notify(acct, "job.started", "info", "B", project_id=p2)
    store.notify(acct, "host.offline", "warning", "C")
    assert [n["title"] for n in stored(inbox(project_id=p1))] == ["A"]
    assert [n["title"] for n in stored(inbox(severity="info"))] == ["B"]
    assert sorted(n["title"] for n in stored(inbox(severity="warning,critical"))) == ["A", "C"]
    assert [n["title"] for n in stored(inbox(type="host.offline"))] == ["C"]
    for bad in ({"severity": "loud"}, {"status": "seen"}, {"limit": "0"}, {"project_id": "../x"}):
        assert dash("GET /v1/notifications", query=bad)[0] == 422


def test_pagination(aws):
    acct = account_id()
    for i in range(5):
        store.notify(acct, "job.failed", "warning", f"n{i}")
    first = inbox(limit="2")
    assert [n["title"] for n in stored(first)] == ["n4", "n3"] and first["next_cursor"]
    second = inbox(limit="2", cursor=first["next_cursor"])
    assert [n["title"] for n in stored(second)] == ["n2", "n1"]
    assert dash("GET /v1/notifications", query={"cursor": "garbage"})[0] == 400


def test_dismiss_stored_notification(aws):
    acct = account_id()
    nid = store.notify(acct, "job.failed", "warning", "Dismiss me")["notification_id"]
    status, res = dash("POST /v1/notifications/{notificationId}/dismiss", path_params={"notificationId": nid})
    assert status == 200 and res["data"]["dismissed"] is True
    assert stored(inbox()) == [] and inbox()["count"] == 0


def test_cross_account_isolation(aws):
    acct = account_id()
    nid = store.notify(acct, "job.failed", "warning", "Mine")["notification_id"]
    assert stored(inbox("user-b")) == []
    assert _read(nid, "user-b")[0] == 404
    assert dash("POST /v1/notifications/{notificationId}/dismiss", "user-b", path_params={"notificationId": nid})[
        0
    ] in (404,)
    status, res = dash("POST /v1/notifications/read-all", "user-b")
    assert status == 200 and res["data"]["updated"] == 0
    data = inbox()
    assert stored(data)[0]["unread"] is True and data["count"] == 1
    assert _read("ntf_" + "0" * 24)[0] == 404  # computed ids cannot be marked read
    assert _read("../etc")[0] == 404


def test_v03_computed_notifications_stay_compatible(ws):  # noqa: F811
    report(ws, status="blocked", git={"repository": "acme/web", "branch": "feature/login"})
    acct = account_id()
    store.notify(acct, "job.failed", "warning", "Stored one")
    data = inbox()
    computed = [n for n in data["items"] if n["source"] == "computed"]
    assert computed and all(n["notification_id"].startswith("ntf_") and "code" in n for n in computed)
    blocked = next(n for n in computed if n["code"] == "agent_blocked")
    assert blocked["unread"] is True and "message" in blocked and "severity" in blocked
    assert data["count"] == len(computed) + 1
    # Dismissing a computed notification still works exactly as in v0.3.
    status, _ = dash(
        "POST /v1/notifications/{notificationId}/dismiss", path_params={"notificationId": blocked["notification_id"]}
    )
    assert status == 200
    after = inbox()
    assert after["dismissed_count"] == 1 and after["count"] == data["count"] - 1
    # A project filter shows stored notifications only.
    pid = create_project()
    store.notify(acct, "job.failed", "warning", "Project one", project_id=pid)
    assert [n["title"] for n in inbox(project_id=pid)["items"]] == ["Project one"]
