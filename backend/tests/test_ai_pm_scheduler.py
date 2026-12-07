"""v0.6 AI reports (§24): the report schedule API, opt-in gates (platform flag, account schedule, scheduled AI
setting), budgets, duplicate prevention, transient retries, notifications and tenant isolation. Simulated provider
only; the scheduler is driven directly (``run_tick``) with a fixed clock."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from ai_pm_helpers import call

from ai_api import pm_scheduler, worker
from ai_engine import runs
from ai_engine.engine import execute_run, run_feature_sync
from ai_engine.testing import enable_simulated
from ai_features import _pm_schedule as schedule
from backend_helpers import sqs_event
from shared import db

AI_QUEUE = "pjsmidnightlabs-ai-requests-test"
MORNING = datetime(2026, 12, 7, 9, 30, tzinfo=UTC)  # a Monday
EARLY = datetime(2026, 12, 7, 5, 0, tzinfo=UTC)


@pytest.fixture
def sched_env(pm_env, aws, monkeypatch):
    monkeypatch.setenv("PML_AI_SCHEDULED_REPORTS_ENABLED", "true")
    url = aws["sqs"].create_queue(QueueName=AI_QUEUE)["QueueUrl"]
    monkeypatch.setenv("PML_AI_QUEUE_URL", url)
    enable_simulated(pm_env["account_id"], extra_settings={"scheduled_enabled": True})
    return {**pm_env, "queue_url": url}


def enable(env, sub="user-a", **overrides):
    payload = {
        "enabled": True,
        "timezone": "UTC",
        "hour": 8,
        "weekday": 0,
        "notify": True,
        "entries": [
            {"report_type": "daily_summary", "project_id": env["project_id"], "cadence": "daily"},
            {"report_type": "cross_project_executive", "project_id": None, "cadence": "weekly"},
        ],
        **overrides,
    }
    return call("PUT /v1/ai/pm/report-schedule", sub, body=payload)


def account_runs(account_id):
    return runs.list_runs(account_id, {})[0]


def history(account_id):
    return {(h["report_type"], h["status"], h["reason"]) for h in schedule.history(account_id)}


# ---------------------------------------------------------------- defaults and the API


def test_schedule_defaults_are_off(pm_env):
    status, data = call("GET /v1/ai/pm/report-schedule")
    assert status == 200
    sched = data["data"]
    assert sched["enabled"] is False and sched["entries"] == [] and sched["version"] == 0
    assert sched["platform_enabled"] is False and sched["scheduled_ai_enabled"] is False
    assert {t["report_type"] for t in sched["report_types"]} == set(schedule.REPORT_TYPES)


def test_platform_flag_off_refuses_enabling_and_ticks_do_nothing(pm_env, monkeypatch):
    monkeypatch.delenv("PML_AI_SCHEDULED_REPORTS_ENABLED", raising=False)
    status, data = enable(pm_env)
    assert status == 409 and data["error"]["code"] == "ai_scheduled_reports_unavailable"
    # saving a disabled schedule is fine (prepared for later)
    status, data = enable(pm_env, enabled=False)
    assert status == 200 and data["data"]["enabled"] is False
    assert pm_scheduler.run_tick(MORNING)["disabled"] is True
    assert account_runs(pm_env["account_id"]) == []


def test_ai_platform_flag_off_disables_scheduling(sched_env, monkeypatch):
    assert enable(sched_env)[0] == 200
    monkeypatch.setenv("PML_AI_ENABLED", "false")
    assert pm_scheduler.run_tick(MORNING)["disabled"] is True
    assert account_runs(sched_env["account_id"]) == []


def test_validation_and_foreign_projects(sched_env):
    status, data = enable(sched_env, hour=24, timezone="Mars/Olympus", entries=[{"report_type": "x"}])
    assert status == 422 and {d["field"] for d in data["error"]["details"]} >= {
        "hour",
        "timezone",
        "entries[0].report_type",
    }
    status, data = enable(
        sched_env, entries=[{"report_type": "weekly_qa", "project_id": sched_env["other_project"], "cadence": "weekly"}]
    )
    assert status == 422 and data["error"]["details"][0]["issue"] == "unknown project"
    status, data = enable(sched_env, entries=[])
    assert status == 422  # enabling needs at least one report
    status, data = enable(
        sched_env,
        entries=[{"report_type": "cross_project_executive", "project_id": sched_env["project_id"], "cadence": "daily"}],
    )
    assert status == 422
    status, data = call("PUT /v1/ai/pm/report-schedule", body={"enabled": False, "surprise": 1})
    assert status == 422


def test_version_conflict(sched_env):
    status, data = enable(sched_env)
    assert status == 200 and data["data"]["version"] == 1
    status, data = enable(sched_env, version=0)
    assert status == 409 and data["error"]["code"] == "version_conflict"


def test_schedules_are_per_account(sched_env):
    assert enable(sched_env)[0] == 200
    status, data = call("GET /v1/ai/pm/report-schedule", "user-b")
    assert status == 200 and data["data"]["enabled"] is False and data["data"]["entries"] == []
    assert pm_scheduler.opted_in_accounts() == [sched_env["account_id"]]


# ---------------------------------------------------------------- ticks


def test_not_opted_in_account_is_skipped(sched_env):
    assert enable(sched_env, enabled=False)[0] == 200
    tick = pm_scheduler.run_tick(MORNING)
    assert tick["accounts"] == 0 and tick["enqueued"] == 0
    assert account_runs(sched_env["account_id"]) == []


def test_due_reports_are_enqueued_once_per_period(sched_env, aws):
    assert enable(sched_env)[0] == 200
    assert pm_scheduler.run_tick(EARLY)["enqueued"] == 0  # before 08:00 UTC: nothing due
    tick = pm_scheduler.run_tick(MORNING)
    assert tick["enqueued"] == 2, tick
    queued = account_runs(sched_env["account_id"])
    assert {(r["feature"], r["trigger"], r["status"]) for r in queued} == {
        ("pm.report", "scheduled", "queued"),
        ("pm.portfolio", "scheduled", "queued"),
    }
    assert history(sched_env["account_id"]) == {
        ("daily_summary", "enqueued", None),
        ("cross_project_executive", "enqueued", None),
    }
    # overlapping or repeated ticks in the same period never duplicate
    assert pm_scheduler.run_tick(MORNING)["enqueued"] == 0
    assert pm_scheduler.run_tick(datetime(2026, 12, 7, 23, 0, tzinfo=UTC))["enqueued"] == 0
    assert len(account_runs(sched_env["account_id"])) == 2
    # the next day only the daily report is due again
    assert pm_scheduler.run_tick(datetime(2026, 12, 8, 8, 5, tzinfo=UTC))["enqueued"] == 1


def test_scheduled_ai_setting_off_is_skipped_and_recorded(sched_env):
    assert enable(sched_env)[0] == 200
    enable_simulated(sched_env["account_id"])  # scheduled_enabled back to the default (false)
    tick = pm_scheduler.run_tick(MORNING)
    assert tick["enqueued"] == 0 and tick["skipped"] == {"scheduled_ai_disabled": 2}
    assert history(sched_env["account_id"]) == {
        ("daily_summary", "skipped", "scheduled_ai_disabled"),
        ("cross_project_executive", "skipped", "scheduled_ai_disabled"),
    }
    assert account_runs(sched_env["account_id"]) == []


def test_account_ai_off_is_skipped(sched_env):
    assert enable(sched_env)[0] == 200
    item = db.platform_table().get_item(Key={"pk": f"ACCT#{sched_env['account_id']}#AI", "sk": "SETTINGS"})["Item"]
    db.platform_table().put_item(Item={**item, "enabled": False})
    assert pm_scheduler.run_tick(MORNING)["skipped"] == {"ai_disabled": 2}
    assert account_runs(sched_env["account_id"]) == []


def test_budget_exhausted_is_skipped_and_recorded(sched_env):
    assert enable(sched_env)[0] == 200
    enable_simulated(sched_env["account_id"], daily_limit_usd=0, extra_settings={"scheduled_enabled": True})
    tick = pm_scheduler.run_tick(MORNING)
    assert tick["enqueued"] == 0 and tick["skipped"] == {"budget_exhausted": 2}
    assert ("daily_summary", "skipped", "budget_exhausted") in history(sched_env["account_id"])
    assert account_runs(sched_env["account_id"]) == []


def test_concurrency_limit_releases_the_claim_for_a_later_tick(sched_env):
    assert enable(sched_env)[0] == 200
    enable_simulated(sched_env["account_id"], max_concurrent_runs=1, extra_settings={"scheduled_enabled": True})
    tick = pm_scheduler.run_tick(MORNING)
    assert tick["enqueued"] == 1 and tick["retry_later"] == 1
    assert len(schedule.history(sched_env["account_id"])) == 1  # the refused one left no claim
    enable_simulated(sched_env["account_id"], max_concurrent_runs=3, extra_settings={"scheduled_enabled": True})
    assert pm_scheduler.run_tick(datetime(2026, 12, 7, 10, 0, tzinfo=UTC))["enqueued"] == 1


def test_deleted_project_is_recorded_as_failed(sched_env):
    assert enable(sched_env)[0] == 200
    db.platform_table().delete_item(
        Key={"pk": f"ACCT#{sched_env['account_id']}", "sk": f"PROJECT#{sched_env['project_id']}"}
    )
    tick = pm_scheduler.run_tick(MORNING)
    assert tick["failed"] == {"not_found": 1} and tick["enqueued"] == 1


def test_scheduled_report_notifies_when_executed(sched_env, aws):
    assert enable(sched_env)[0] == 200
    pm_scheduler.run_tick(MORNING)
    msgs = []
    while True:
        batch = aws["sqs"].receive_message(QueueUrl=sched_env["queue_url"], MaxNumberOfMessages=10).get("Messages", [])
        if not batch:
            break
        msgs += [{"messageId": m["MessageId"], "body": m["Body"]} for m in batch]
    assert len(msgs) == 2
    assert worker.handler(sqs_event(msgs), None) == {"batchItemFailures": []}
    done = account_runs(sched_env["account_id"])
    assert {r["status"] for r in done} == {"succeeded"} and all(r["label"] == "Simulated" for r in done)
    notes = [
        i
        for i in db.platform_table().scan()["Items"]
        if i.get("account_id") == sched_env["account_id"] and i.get("type") == "ai.report_ready"
    ]
    assert len(notes) == 2
    assert {n["link"] for n in notes} == {f"/ai/pm/reports?run={r['run_id']}" for r in done}
    assert all(n["title"].startswith("Simulated report ready") for n in notes)
    # redelivery: no second execution, no second notification
    for r in done:
        execute_run(sched_env["account_id"], r["run_id"])
    assert len([i for i in db.platform_table().scan()["Items"] if i.get("type") == "ai.report_ready"]) == 2


def test_notify_off_and_on_demand_reports_do_not_notify(sched_env):
    assert enable(sched_env, notify=False)[0] == 200
    run = run_feature_sync(
        sched_env["account_id"],
        actor="user-a",
        feature="pm.report",
        input={"report_type": "weekly_qa"},
        project_id=sched_env["project_id"],
    )
    assert run["status"] == "succeeded" and run["trigger"] == "user" and run.get("links") is None
    pm_scheduler.run_tick(MORNING)
    for r in account_runs(sched_env["account_id"]):
        if r["status"] == "queued":
            execute_run(sched_env["account_id"], r["run_id"])
    assert not [i for i in db.platform_table().scan()["Items"] if i.get("type") == "ai.report_ready"]


def test_engine_refuses_scheduled_runs_of_unschedulable_features(sched_env):
    from ai_engine.errors import AiEngineError

    with pytest.raises(AiEngineError) as exc:
        run_feature_sync(
            sched_env["account_id"],
            actor="x",
            feature="pm.prioritization",
            input={},
            project_id=sched_env["project_id"],
            trigger="scheduled",
        )
    assert exc.value.code == "ai_scheduled_disabled"


def _no_tz_database(monkeypatch):
    """Simulate a runtime without a time zone database: every non-UTC ZoneInfo lookup fails."""
    import zoneinfo

    def missing(name):
        raise zoneinfo.ZoneInfoNotFoundError(f"No time zone found with key {name}")

    monkeypatch.setattr(zoneinfo, "ZoneInfo", missing)


def _store_timezone(account_id, tz):
    db.platform_table().update_item(
        Key={"pk": schedule.partition(account_id), "sk": schedule.SCHEDULE_SK},
        UpdateExpression="SET #tz = :tz",
        ExpressionAttributeNames={"#tz": "timezone"},
        ExpressionAttributeValues={":tz": tz},
    )


@pytest.mark.parametrize("stored_tz", ["Europe/Berlin", "Mars/Olympus"])
def test_unresolvable_timezone_falls_back_to_utc_and_is_recorded(sched_env, monkeypatch, stored_tz):
    """A zone that cannot be resolved at tick time (tz database missing, or a stored name that is no longer known)
    never crashes or silently stops the schedule: the tick uses UTC and records the fallback in the history."""
    assert enable(sched_env)[0] == 200
    _store_timezone(sched_env["account_id"], stored_tz)
    _no_tz_database(monkeypatch)
    assert pm_scheduler.run_tick(EARLY)["enqueued"] == 0  # 05:00 UTC: not yet due at 08:00 (UTC)
    tick = pm_scheduler.run_tick(MORNING)
    assert tick["enqueued"] == 2 and tick["failed"] == {}, tick
    assert tick["timezone_fallbacks"] == 1
    entries = schedule.history(sched_env["account_id"])
    assert len(entries) == 2
    for h in entries:
        assert h["status"] == "enqueued"
        assert h["timezone_fallback"] == {"configured": stored_tz, "used": "UTC"}
    status, data = call("GET /v1/ai/pm/report-schedule")
    assert status == 200 and all(h["timezone_fallback"] for h in data["data"]["history"])


def test_resolved_timezone_records_no_fallback(sched_env):
    assert enable(sched_env)[0] == 200
    tick = pm_scheduler.run_tick(MORNING)
    assert tick["enqueued"] == 2 and tick["timezone_fallbacks"] == 0
    assert all(h["timezone_fallback"] is None for h in schedule.history(sched_env["account_id"]))


def test_put_rejects_zones_the_runtime_cannot_resolve(sched_env, monkeypatch):
    """PUT validates with the same lookup the tick uses: without a tz database only UTC is accepted."""
    _no_tz_database(monkeypatch)
    status, data = enable(sched_env, timezone="Europe/Berlin")
    assert status == 422 and [d["field"] for d in data["error"]["details"]] == ["timezone"]
    assert enable(sched_env, timezone="UTC")[0] == 200


def test_resolve_zone_never_raises():
    assert schedule.resolve_zone("UTC") == (UTC, False)
    for bad in ("Mars/Olympus", "", "../etc/passwd", None, 5):
        tz, fallback = schedule.resolve_zone(bad)
        assert tz is UTC and fallback is True


# ---------------------------------------------------------------- periods


@pytest.mark.parametrize(
    "tz,at,cadence,expected",
    [
        ("UTC", datetime(2026, 12, 7, 7, 59, tzinfo=UTC), "daily", None),
        ("UTC", datetime(2026, 12, 7, 8, 0, tzinfo=UTC), "daily", "2026-12-07"),
        ("UTC", datetime(2026, 12, 6, 23, 0, tzinfo=UTC), "weekly", "2026-W49"),  # Sunday: last week's report due
        ("UTC", datetime(2026, 12, 7, 7, 0, tzinfo=UTC), "weekly", None),  # Monday before 08:00
        ("UTC", datetime(2026, 12, 9, 12, 0, tzinfo=UTC), "weekly", "2026-W50"),
    ],
)
def test_due_periods(tz, at, cadence, expected):
    assert schedule.due_period({"timezone": tz, "hour": 8, "weekday": 0}, cadence, at) == expected


def test_due_periods_follow_the_time_zone():
    try:
        schedule.zone("America/Los_Angeles")
    except ValueError:
        pytest.skip("no time zone database on this machine")
    sched = {"timezone": "America/Los_Angeles", "hour": 8, "weekday": 0}
    # 15:00 UTC = 07:00 PST: not yet; 16:00 UTC = 08:00 PST: due for the local date
    assert schedule.due_period(sched, "daily", datetime(2026, 12, 7, 15, 0, tzinfo=UTC)) is None
    assert schedule.due_period(sched, "daily", datetime(2026, 12, 7, 16, 0, tzinfo=UTC)) == "2026-12-07"
