"""v0.6 Recommendation store (backend/ai_features/recommendations.py) and operating modes (ai_features/modes.py):
status machine, approval-hash binding, target-version invalidation, high-impact confirmation, mode enforcement,
tenant isolation (including cursors), lazy expiry and the audit trail of every transition."""

from __future__ import annotations

import pytest
from work_helpers import create_project, create_task, work

from accounts.service import find_account_id_for_user
from ai_engine.testing import enable_simulated
from ai_features import modes
from ai_features import recommendations as recs
from backend_helpers import dash
from shared import db
from shared.errors import ApiError
from shared.pagination import encode_cursor


def account(sub="user-a"):
    dash("GET /v1/account", sub)
    return find_account_id_for_user(sub)


def set_mode(acct, mode, **extra):
    enable_simulated(acct, mode=mode, extra_settings=extra or None)


def audit(acct):
    items = db.platform_table().scan()["Items"]
    return [
        i["action"]
        for i in sorted(items, key=lambda i: i.get("sk", ""))
        if i.get("account_id") == acct and str(i.get("action", "")).startswith("ai.recommendation")
    ]


def make(acct, pid=None, **overrides):
    args = dict(
        kind="task",
        title="Add login rate limiting",
        summary="Brute force protection is missing.",
        action={"type": "create_task", "params": {"title": "Add login rate limiting", "priority": "high"}},
        targets=[],
        evidence=[{"ref": "task:tsk_x", "note": "seen"}],
        risks=["Lockouts for real users"],
        costs={"ai_usd": 0},
        expected_outcome="A draft task exists.",
        impact="low",
        project_id=pid,
        source_run_id=None,
        feature="coord.test",
    )
    args.update(overrides)
    return recs.create(acct, **args)


@pytest.fixture
def env(aws):
    acct = account()
    pid = create_project()
    return acct, pid


def test_create_get_and_defaults(env):
    acct, pid = env
    rec = make(acct, pid)
    assert rec["status"] == "proposed" and rec["recommendation_id"].startswith("airec_")
    assert len(rec["approval_hash"]) == 64 and rec["simulated"] is False and rec["label"] is None
    assert recs.get(acct, rec["recommendation_id"])["title"] == "Add login rate limiting"
    assert audit(acct) == ["ai.recommendation.created"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "deploy_production"},
        {"impact": "tiny"},
        {"status": "approved"},
        {"status": "executed"},
        {"title": "  "},
        {"action": {"type": "Run Shell", "params": {}}},
        {"action": {"type": "create_task", "params": [1]}},
        {"action": {"type": "x", "params": {}, "command": "rm -rf /"}},
        {"targets": [{"type": "shell", "id": "x"}]},
        {"targets": [{"type": "task", "id": "x", "version": -1}]},
        {"feature": "Bad Feature"},
        {"expires_at": "2000-01-01T00:00:00Z"},
        {"project_id": "acct_other"},
    ],
)
def test_create_validation(env, overrides):
    acct, pid = env
    with pytest.raises(ApiError) as err:
        make(acct, pid, **overrides)
    assert err.value.status == 422


def test_create_refuses_other_tenants_project(env):
    acct, _ = env
    other_pid = create_project("user-b", name="B project")
    with pytest.raises(ApiError) as err:
        make(acct, other_pid)
    assert err.value.status == 404


def test_kind_minimum_impact_cannot_be_underdeclared(env):
    acct, pid = env
    rec = make(acct, pid, kind="execution_job", impact="low", action={"type": "create_job", "params": {}})
    assert rec["impact"] == "high" and rec["declared_impact"] == "low" and rec["requires_confirmation"] is True


def test_advisory_mode_blocks_approve_and_apply_but_allows_reject(env):
    acct, pid = env
    set_mode(acct, "advisory")
    rec = make(acct, pid)
    with pytest.raises(ApiError) as err:
        recs.approve(acct, rec["recommendation_id"], "a@example.com", expected_hash=rec["approval_hash"])
    assert err.value.code == "ai_mode_advisory"
    assert modes.capabilities(acct, rec)["can_apply"] is False
    out = recs.reject(acct, rec["recommendation_id"], "a@example.com", reason="not now")
    assert out["status"] == "rejected"


def test_default_mode_is_advisory_without_settings(env):
    acct, pid = env
    rec = make(acct, pid)
    assert modes.account_mode(acct) == "advisory"
    with pytest.raises(ApiError):
        recs.approve(acct, rec["recommendation_id"], "u", expected_hash=rec["approval_hash"])


def test_assisted_approve_apply_creates_draft_task(env):
    acct, pid = env
    set_mode(acct, "assisted")
    rec = make(acct, pid)
    rid = rec["recommendation_id"]
    approved = recs.approve(acct, rid, "a@example.com", expected_hash=rec["approval_hash"])
    assert approved["status"] == "approved" and approved["approval"]["hash"] == rec["approval_hash"]
    applied = recs.apply(acct, rid, "a@example.com")
    assert applied["status"] == "executed", applied
    created = applied["result"]["created"][0]
    assert created["type"] == "task" and created["status"] == "backlog"
    status, body = work("GET", "/tasks/{taskId}", pid, params={"taskId": created["id"]})
    assert status == 200 and body["data"]["title"] == "Add login rate limiting"
    assert audit(acct) == [
        "ai.recommendation.created",
        "ai.recommendation.approved",
        "ai.recommendation.executing",
        "ai.recommendation.executed",
    ]
    # Applying twice is impossible (status machine).
    with pytest.raises(ApiError) as err:
        recs.apply(acct, rid, "a@example.com")
    assert err.value.code == "not_approved"


def test_approval_hash_must_match(env):
    acct, pid = env
    set_mode(acct, "assisted")
    rec = make(acct, pid)
    for bad in (None, "", "0" * 64):
        with pytest.raises(ApiError) as err:
            recs.approve(acct, rec["recommendation_id"], "u", expected_hash=bad)
        assert err.value.code == "approval_hash_mismatch"


def test_tampered_action_after_approval_is_superseded_not_applied(env):
    acct, pid = env
    set_mode(acct, "assisted")
    rec = make(acct, pid)
    rid = rec["recommendation_id"]
    recs.approve(acct, rid, "u", expected_hash=rec["approval_hash"])
    # Someone (or something) changes the stored action after approval.
    db.platform_table().update_item(
        Key=recs.rec_key(acct, rid),
        UpdateExpression="SET #a.#p.#t = :t",
        ExpressionAttributeNames={"#a": "action", "#p": "params", "#t": "title"},
        ExpressionAttributeValues={":t": "Delete everything"},
    )
    with pytest.raises(ApiError) as err:
        recs.apply(acct, rid, "u")
    assert err.value.code == "approval_invalidated"
    after = recs.get(acct, rid)
    assert after["status"] == "superseded" and after["approval"]["invalidated"] is True
    _, body = work("GET", "/tasks", pid)
    assert body["data"]["items"] == []


def test_target_version_change_invalidates_approval(env):
    acct, pid = env
    set_mode(acct, "assisted")
    task = create_task(pid, title="Old title")
    rec = make(
        acct,
        pid,
        kind="priority_change",
        action={"type": "set_priority", "params": {"priority": "critical"}},
        targets=[{"type": "task", "id": task["task_id"], "version": task["version"]}],
    )
    rid = rec["recommendation_id"]
    recs.approve(acct, rid, "u", expected_hash=rec["approval_hash"])
    status, _ = work(
        "PATCH", "/tasks/{taskId}", pid, params={"taskId": task["task_id"]}, body={"title": "Renamed by a person"}
    )
    assert status == 200
    with pytest.raises(ApiError) as err:
        recs.apply(acct, rid, "u")
    assert err.value.code == "recommendation_stale"
    assert recs.get(acct, rid)["status"] == "superseded"
    _, body = work("GET", "/tasks/{taskId}", pid, params={"taskId": task["task_id"]})
    assert body["data"]["priority"] != "critical"
    assert "ai.recommendation.superseded" in audit(acct)


def test_target_change_before_approval_supersedes(env):
    acct, pid = env
    set_mode(acct, "assisted")
    task = create_task(pid)
    rec = make(
        acct,
        pid,
        kind="priority_change",
        action={"type": "set_priority", "params": {"priority": "low"}},
        targets=[{"type": "task", "id": task["task_id"], "version": task["version"] + 5}],
    )
    with pytest.raises(ApiError) as err:
        recs.approve(acct, rec["recommendation_id"], "u", expected_hash=rec["approval_hash"])
    assert err.value.code == "recommendation_stale"


def test_priority_change_applies_with_version(env):
    acct, pid = env
    set_mode(acct, "assisted")
    task = create_task(pid)
    rec = make(
        acct,
        pid,
        kind="priority_change",
        action={"type": "set_priority", "params": {"priority": "critical"}},
        targets=[{"type": "task", "id": task["task_id"], "version": task["version"]}],
    )
    recs.approve(acct, rec["recommendation_id"], "u", expected_hash=rec["approval_hash"])
    out = recs.apply(acct, rec["recommendation_id"], "u")
    assert out["status"] == "executed"
    _, body = work("GET", "/tasks/{taskId}", pid, params={"taskId": task["task_id"]})
    assert body["data"]["priority"] == "critical"


def test_high_impact_needs_confirmation(env):
    acct, pid = env
    set_mode(acct, "assisted")
    rec = make(
        acct,
        pid,
        kind="project_status",
        impact="high",
        action={"type": "set_status", "params": {"status": "on_hold"}},
        targets=[{"type": "project", "id": pid, "version": 1}],
    )
    rid = rec["recommendation_id"]
    with pytest.raises(ApiError) as err:
        recs.approve(acct, rid, "u", expected_hash=rec["approval_hash"])
    assert err.value.code == "confirmation_required" and err.value.status == 422
    with pytest.raises(ApiError):
        recs.approve(acct, rid, "u", expected_hash=rec["approval_hash"], confirmation="yes")
    out = recs.approve(acct, rid, "u", expected_hash=rec["approval_hash"], confirmation=recs.CONFIRMATION_PHRASE)
    assert out["approval"]["confirmed"] is True
    applied = recs.apply(acct, rid, "u")
    assert applied["status"] == "executed"
    _, body = dash("GET /v1/projects/{projectId}", path_params={"projectId": pid})
    assert body["data"]["status"] == "on_hold"


def test_status_machine_transitions():
    for status, targets in recs.TRANSITIONS.items():
        assert status in recs.STATUSES
        assert targets <= set(recs.STATUSES)
    for terminal in recs.TERMINAL:
        assert recs.TRANSITIONS[terminal] == frozenset()
    assert "executed" not in recs.TRANSITIONS["proposed"]  # never executed without approval + executing
    assert recs.TRANSITIONS["executing"] == {"executed", "failed"}


def test_reject_terminal_and_expire(env):
    acct, pid = env
    rec = make(acct, pid)
    rid = rec["recommendation_id"]
    out = recs.expire(acct, rid, "u")
    assert out["status"] == "expired"
    with pytest.raises(ApiError) as err:
        recs.reject(acct, rid, "u")
    assert err.value.code == "invalid_transition"


@pytest.mark.parametrize("stored_as", ["current", "legacy"])
def test_lazy_expiry(env, stored_as):
    """``current``: business expiry in ``business_expires_at``; ``legacy`` (stored before the v0.6 fixes): an ISO
    string in ``expires_at`` and no ``business_expires_at``. Both expire lazily."""
    acct, pid = env
    set_mode(acct, "assisted")
    rec = make(acct, pid)
    rid = rec["recommendation_id"]
    if stored_as == "current":
        expression = "SET business_expires_at = :e"
    else:
        expression = "SET expires_at = :e REMOVE business_expires_at"
    db.platform_table().update_item(
        Key=recs.rec_key(acct, rid),
        UpdateExpression=expression,
        ExpressionAttributeValues={":e": "2001-01-01T00:00:00.000Z"},
    )
    assert recs.get(acct, rid)["status"] == "expired"
    with pytest.raises(ApiError) as err:
        recs.approve(acct, rid, "u", expected_hash=rec["approval_hash"])
    assert err.value.code == "recommendation_expired"
    assert recs.get_item(acct, rid)["status"] == "expired"


def test_dismiss_and_submit(env):
    acct, pid = env
    rec = make(acct, pid, status="draft")
    sub = recs.submit(acct, rec["recommendation_id"], "u")
    assert sub["status"] == "awaiting_approval"
    out = recs.decide(acct, rec["recommendation_id"], "dismiss", {"reason": "dup"}, "u")
    assert out["status"] == "rejected" and out["history"][-1]["event"] == "dismissed"


def test_decide_rejects_unknown(env):
    acct, pid = env
    rec = make(acct, pid)
    with pytest.raises(ApiError):
        recs.decide(acct, rec["recommendation_id"], "execute_now", {}, "u")
    with pytest.raises(ApiError):
        recs.decide(acct, rec["recommendation_id"], "approve", {"approval_hash": "x", "force": True}, "u")


def test_tenant_isolation_get_list_decide(env):
    acct, pid = env
    rec = make(acct, pid)
    other = account("user-b")
    set_mode(other, "assisted")
    assert recs.get_item(other, rec["recommendation_id"]) is None
    with pytest.raises(ApiError) as err:
        recs.get(other, rec["recommendation_id"])
    assert err.value.status == 404
    with pytest.raises(ApiError):
        recs.approve(other, rec["recommendation_id"], "b", expected_hash=rec["approval_hash"])
    items, _ = recs.list_recommendations(other, {})
    assert items == []


def test_cursor_cannot_cross_tenants(env):
    acct, pid = env
    for i in range(3):
        make(acct, pid, title=f"Rec {i}")
    page, pagination = recs.list_recommendations(acct, {"limit": "2"})
    assert len(page) == 2 and pagination["next_cursor"]
    page2, _ = recs.list_recommendations(acct, {"limit": "2", "cursor": pagination["next_cursor"]})
    assert len(page2) == 1 and page2[0]["recommendation_id"] not in {r["recommendation_id"] for r in page}
    # Another tenant replaying the cursor only reads its own (empty) partition.
    other = account("user-b")
    items, _ = recs.list_recommendations(other, {"cursor": pagination["next_cursor"]})
    assert items == []
    for bad in ("garbage", encode_cursor("airun", "01ARZ3NDEKTSV4RRFFQ69G5FAV"), encode_cursor("airec", "../x")):
        with pytest.raises(ApiError):
            recs.list_recommendations(acct, {"cursor": bad})


def test_list_filters(env):
    acct, pid = env
    make(acct, pid, kind="report", action={"type": "record_report", "params": {}})
    make(acct, pid)
    items, _ = recs.list_recommendations(acct, {"kind": "report"})
    assert [i["kind"] for i in items] == ["report"]
    items, _ = recs.list_recommendations(acct, {"status": "proposed,approved", "project_id": pid})
    assert len(items) == 2
    with pytest.raises(ApiError):
        recs.list_recommendations(acct, {"status": "bogus"})


def test_simulated_flag_from_run(env):
    acct, pid = env
    rec = make(acct, pid, simulated=True)
    assert rec["simulated"] is True and rec["label"] == "Simulated"


# ---------------------------------------------------------------- policy mode


def test_policy_rules_are_restricted(env):
    acct, _ = env
    for bad in (["execution_job"], ["draft_task", "cancellation"], "draft_task", [1]):
        with pytest.raises(ApiError):
            modes.update_policy(acct, {"auto_apply": bad}, "u")
    out = modes.update_policy(acct, {"auto_apply": ["draft_task"]}, "u")
    assert out["auto_apply"] == ["draft_task"] and out["version"] == 1
    with pytest.raises(ApiError) as err:
        modes.update_policy(acct, {"auto_apply": [], "version": 0}, "u")
    assert err.value.code == "version_conflict"


def test_policy_auto_apply_only_low_impact_enabled_rules(env):
    acct, pid = env
    set_mode(acct, "policy")
    rec = make(acct, pid)
    assert recs.auto_apply(acct, rec["recommendation_id"]) is None  # rule not enabled yet
    modes.update_policy(acct, {"auto_apply": ["draft_task"]}, "owner")
    out = recs.auto_apply(acct, rec["recommendation_id"])
    assert out["status"] == "executed" and out["approval"]["policy_rule"] == "draft_task"
    # Medium impact or other kinds are never auto-applied.
    medium = make(acct, pid, impact="medium")
    assert recs.auto_apply(acct, medium["recommendation_id"]) is None
    job = make(acct, pid, kind="execution_job", action={"type": "create_job", "params": {}})
    assert recs.auto_apply(acct, job["recommendation_id"]) is None
    assigned = make(
        acct,
        pid,
        action={"type": "create_task", "params": {"title": "x", "assigned_agent_id": "agt_" + "0" * 32}},
    )
    assert recs.auto_apply(acct, assigned["recommendation_id"]) is None


def test_assisted_mode_never_auto_applies(env):
    acct, pid = env
    set_mode(acct, "assisted")
    modes.update_policy(acct, {"auto_apply": ["draft_task"]}, "owner")
    rec = make(acct, pid)
    assert recs.auto_apply(acct, rec["recommendation_id"]) is None


def test_ai_configuration_never_expands_orchestrator_permissions(env):
    from execution import settings as exec_settings

    acct, _ = env
    before = exec_settings.get_settings(acct)
    set_mode(acct, "policy")
    modes.update_policy(acct, {"auto_apply": list(modes.AUTO_APPLY_RULES)}, "owner")
    from ai_engine.settings import update_settings

    with pytest.raises(ApiError):  # AI settings have no Orchestrator keys
        update_settings(acct, {"remote_execution_enabled": True}, "owner")
    after = exec_settings.get_settings(acct)
    for key in ("remote_execution_enabled", "automatic_dispatch_enabled", "require_approval", "emergency_stop"):
        assert after.get(key) == before.get(key), key
    assert after["remote_execution_enabled"] is False and after["require_approval"] is True


# ---------------------------------------------------------------- regressions (PML02 integration review)


def test_hash_canonicalisation_survives_storage_none_and_numbers(env):
    """A target without a version (stored without the key), None params and float/integral numbers (stored as
    Decimal) must hash identically on create, approve and apply."""
    acct, pid = env
    set_mode(acct, "assisted")
    task = create_task(pid)
    rec = make(
        acct,
        pid,
        targets=[{"type": "task", "id": task["task_id"]}],
        action={
            "type": "create_task",
            "params": {
                "title": "Add login rate limiting",
                "description": None,
                "hint": {"a": None, "b": [None, 1.0, 1.5]},
            },
        },
        costs={"ai_usd": 0.5, "tokens": 1000.0},
    )
    stored = recs.get_item(acct, rec["recommendation_id"])
    assert recs.approval_hash(stored) == rec["approval_hash"]
    approved = recs.approve(acct, rec["recommendation_id"], "a@example.com", expected_hash=rec["approval_hash"])
    assert approved["status"] == "approved"
    assert recs.apply(acct, rec["recommendation_id"], "a@example.com")["status"] == "executed"


def test_executors_receive_plain_numbers_not_decimals(env):
    """Numeric params read back from DynamoDB arrive as Decimal; existing services expect int/float."""
    acct, pid = env
    set_mode(acct, "assisted")
    rec = make(
        acct,
        pid,
        action={"type": "create_task", "params": {"title": "Estimate me", "estimate_hours": 2.5}},
    )
    recs.approve(acct, rec["recommendation_id"], "a@example.com", expected_hash=rec["approval_hash"])
    applied = recs.apply(acct, rec["recommendation_id"], "a@example.com")
    assert applied["status"] == "executed", applied.get("error")
    status, body = work("GET", "/tasks/{taskId}", pid, params={"taskId": applied["result"]["created"][0]["id"]})
    assert status == 200 and float(body["data"]["estimate_hours"]) == 2.5


@pytest.mark.parametrize("explicit", [True, False])
def test_explicit_simulated_flag_wins_over_run_record(env, explicit):
    acct, pid = env
    rec = make(acct, pid, source_run_id="airun_" + "0" * 26, simulated=explicit)
    assert rec["simulated"] is explicit and (rec.get("label") == "Simulated") is explicit


# ---------------------------------------------------------------- retention (DynamoDB TTL)


def _ttl(item):
    from decimal import Decimal

    from shared.platform_keys import TTL_ATTRIBUTE

    value = item.get(TTL_ATTRIBUTE)
    assert isinstance(value, Decimal | int) and not isinstance(value, bool), (TTL_ATTRIBUTE, value)
    return int(value)


def test_recommendations_use_the_table_ttl_attribute_and_keep_their_business_expiry(env):
    """The platform table's TTL attribute must hold a NUMBER epoch, otherwise DynamoDB never deletes the item; the
    business expiry (ISO) is kept separately and is what the API returns as ``expires_at``."""
    from shared.timeutil import now, parse_iso

    acct, pid = env
    rec = make(acct, pid)
    rid = rec["recommendation_id"]
    business = parse_iso(rec["expires_at"])  # API field unchanged: the ISO business expiry
    item = recs.get_item(acct, rid)
    assert item["business_expires_at"] == rec["expires_at"]
    # open: never deleted before its business expiry plus the retention period
    assert _ttl(item) == int(business.timestamp()) + recs.RETENTION_DAYS * 86400
    assert "ttl_epoch" not in item
    out = recs.reject(acct, rid, "u")
    assert out["status"] == "rejected" and out["expires_at"] == rec["expires_at"]
    item = recs.get_item(acct, rid)
    expected = int(now().timestamp()) + recs.RETENTION_DAYS * 86400
    assert abs(_ttl(item) - expected) < 60 and "ttl_epoch" not in item
    assert recs.get(acct, rid)["expires_at"] == rec["expires_at"]


def test_legacy_recommendations_keep_their_business_expiry_and_gain_a_ttl(env):
    acct, pid = env
    rec = make(acct, pid)
    rid = rec["recommendation_id"]
    db.platform_table().update_item(  # the pre-fix layout: ISO business expiry in expires_at
        Key=recs.rec_key(acct, rid),
        UpdateExpression="SET expires_at = :e REMOVE business_expires_at",
        ExpressionAttributeValues={":e": rec["expires_at"]},
    )
    assert recs.get(acct, rid)["expires_at"] == rec["expires_at"] and recs.get(acct, rid)["status"] == "proposed"
    out = recs.reject(acct, rid, "u")
    assert out["expires_at"] == rec["expires_at"]
    item = recs.get_item(acct, rid)
    assert item["business_expires_at"] == rec["expires_at"] and _ttl(item) > 0
