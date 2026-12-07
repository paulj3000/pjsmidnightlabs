"""Notifications inbox: attention warnings with per-account dismissal."""

from __future__ import annotations

from test_correlation import report, ws  # noqa: F401  (fixture reuse)

from backend_helpers import dash


def test_notifications_list_and_dismiss(ws):  # noqa: F811
    report(ws, status="blocked", git={"repository": "acme/web", "branch": "feature/login"})
    status, body = dash("GET /v1/notifications")
    assert status == 200
    data = body["data"]
    assert data["count"] == len(data["items"]) > 0
    ids = [n["notification_id"] for n in data["items"]]
    assert len(ids) == len(set(ids)) and all(i.startswith("ntf_") for i in ids)
    blocked = next(n for n in data["items"] if n["code"] == "agent_blocked")

    status, res = dash(
        "POST /v1/notifications/{notificationId}/dismiss", path_params={"notificationId": blocked["notification_id"]}
    )
    assert status == 200 and res["data"]["dismissed"] is True

    _, after = dash("GET /v1/notifications")
    assert blocked["notification_id"] not in {n["notification_id"] for n in after["data"]["items"]}
    assert after["data"]["count"] == data["count"] - 1
    assert after["data"]["dismissed_count"] == 1
    # Ids are stable across requests (the same condition keeps the same id).
    _, again = dash("GET /v1/notifications")
    ids_after = {n["notification_id"] for n in after["data"]["items"]}
    assert {n["notification_id"] for n in again["data"]["items"]} == ids_after


def test_dismissals_are_isolated_per_account(ws):  # noqa: F811
    report(ws, status="blocked", git={"repository": "acme/web", "branch": "feature/login"})
    _, body = dash("GET /v1/notifications")
    nid = body["data"]["items"][0]["notification_id"]
    # Another account dismissing the same id affects only its own (empty) inbox.
    route = "POST /v1/notifications/{notificationId}/dismiss"
    assert dash(route, "user-b", path_params={"notificationId": nid})[0] == 200
    _, still = dash("GET /v1/notifications")
    assert nid in {n["notification_id"] for n in still["data"]["items"]}
    _, other = dash("GET /v1/notifications", "user-b")
    assert other["data"]["items"] == [] and other["data"]["count"] == 0


def test_invalid_notification_id(aws):
    status, _ = dash("POST /v1/notifications/{notificationId}/dismiss", path_params={"notificationId": "../x"})
    assert status == 404
