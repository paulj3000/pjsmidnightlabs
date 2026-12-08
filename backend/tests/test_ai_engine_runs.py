"""v0.6 AI runs end to end: AI API -> queue -> worker -> engine, with the simulated provider only. Covers the
disabled path (409, nothing queued), idempotency, the per-account concurrency cap, worker execution and redelivery,
interrupted runs, the repair path, typed failures, simulated labelling, audit records and log hygiene."""

from __future__ import annotations

import json
import logging

import pytest
from work_helpers import create_project, create_task

from accounts.service import find_account_id_for_user
from ai_api import handler as ai_handler
from ai_api import worker as ai_worker
from ai_engine import budgets, features, runs
from ai_engine.engine import execute_run, run_feature_sync
from ai_engine.features import FeatureSpec, PromptTemplate
from ai_engine.testing import enable_simulated, simulate
from backend_helpers import api_event, body, dash, sqs_event
from shared import db

AI_QUEUE = "pjsmidnightlabs-ai-requests-test"
MARKER = "INJECTED-PROMPT-MARKER-7f3a"


def call(route_key, sub="user-a", **kw):
    resp = ai_handler.handler(api_event(route_key, sub, **kw), None)
    return resp["statusCode"], body(resp)


def account(sub="user-a"):
    dash("GET /v1/account", sub)
    return find_account_id_for_user(sub)


def start_run(sub="user-a", **payload):
    payload = {"feature": "engine.smoke_test", "input": {}, **payload}
    return call("POST /v1/ai/runs", sub, body=payload)


@pytest.fixture
def ai_on(aws, monkeypatch):
    monkeypatch.setenv("PML_AI_ENABLED", "true")
    monkeypatch.delenv("PML_AI_QUEUE_URL", raising=False)
    acct = account()
    enable_simulated(acct)
    return acct


@pytest.fixture
def queued(ai_on, aws, monkeypatch):
    """A real (moto) AI queue: the API enqueues, the test drives the worker."""
    url = aws["sqs"].create_queue(QueueName=AI_QUEUE)["QueueUrl"]
    monkeypatch.setenv("PML_AI_QUEUE_URL", url)
    return url


def drain(aws, url):
    out = []
    while True:
        msgs = aws["sqs"].receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages", [])
        if not msgs:
            return out
        for m in msgs:
            aws["sqs"].delete_message(QueueUrl=url, ReceiptHandle=m["ReceiptHandle"])
            out.append({"messageId": m["MessageId"], "body": m["Body"]})


def audit_actions(acct):
    items = db.platform_table().scan()["Items"]
    return [i["action"] for i in items if i.get("account_id") == acct and str(i.get("action", "")).startswith("ai.")]


# ---------------------------------------------------------------- disabled


@pytest.mark.parametrize("platform,account_enabled", [(False, True), (True, False)])
def test_disabled_is_409_and_nothing_is_queued(aws, monkeypatch, platform, account_enabled):
    url = aws["sqs"].create_queue(QueueName=AI_QUEUE)["QueueUrl"]
    monkeypatch.setenv("PML_AI_QUEUE_URL", url)
    monkeypatch.setenv("PML_AI_ENABLED", "true" if platform else "false")
    acct = account()
    if account_enabled:
        enable_simulated(acct)
    status, data = start_run()
    assert status == 409 and data["error"]["code"] == "ai_disabled", data
    assert drain(aws, url) == []
    assert runs.list_runs(acct, {})[0] == [] and runs.inflight(acct) == 0
    status, data = call("POST /v1/ai/providers/{provider}/test", path_params={"provider": "simulated"})
    assert status == 409 and data["error"]["code"] == "ai_disabled"


def test_unknown_internal_and_invalid_requests(ai_on):
    assert start_run(feature="nope.feature")[0] == 404
    assert start_run(feature="engine.provider_test", input={"provider": "openai"})[0] == 404
    assert start_run(input={"x": 1})[0] == 422
    assert start_run(extra=1)[0] == 400
    assert start_run(feature="engine.project_brief")[0] in (400, 422)  # project required
    assert runs.inflight(ai_on) == 0


# ---------------------------------------------------------------- inline execution (local/test)


def test_inline_run_is_simulated_labelled_and_audited(ai_on, caplog, capsys):
    caplog.set_level(logging.INFO)
    pid = create_project()
    create_task(pid, title=f"Fix login {MARKER}")
    status, data = call(
        "POST /v1/ai/runs", body={"feature": "engine.project_brief", "project_id": pid, "input": {"focus": MARKER}}
    )
    assert status == 200, data  # inline runs come back finished
    run = data["data"]
    assert run["status"] == "succeeded" and run["simulated"] is True and run["label"] == "Simulated"
    assert run["cost"]["kind"] == "simulated" and run["cost"]["amount_usd"] == 0
    assert run["usage"]["reported"] is True and run["validation"] == {"valid": True, "repaired": False}
    refs = {p["ref"] for p in run["provenance"]}
    for finding in run["output"]["findings"]:
        assert set(finding["evidence_refs"]) <= refs
    status, b = call("GET /v1/ai/runs/{runId}/body", path_params={"runId": run["run_id"]})
    assert b["data"]["available"] is True and MARKER in json.dumps(b)  # the body is kept in the run record only
    out = capsys.readouterr()
    assert MARKER not in caplog.text and MARKER not in out.out + out.err  # never in logs
    acts = audit_actions(ai_on)
    assert "ai.run.requested" in acts and "ai.run.succeeded" in acts
    audit = next(i for i in db.platform_table().scan()["Items"] if i.get("action") == "ai.run.succeeded")
    assert MARKER not in json.dumps(audit, default=str)
    status, data = call("GET /v1/ai/runs", query={"feature": "engine.project_brief"})
    assert [r["run_id"] for r in data["data"]["items"]] == [run["run_id"]]
    assert "output" not in data["data"]["items"][0]  # list view is a summary
    status, data = call("GET /v1/ai/usage")
    assert data["data"]["totals"]["provider"]["simulated"]["simulated"] == 1
    assert runs.inflight(ai_on) == 0


def test_run_body_respects_prompt_retention(ai_on):
    run = start_run()[1]["data"]
    db.platform_table().update_item(
        Key={"pk": runs.partition(ai_on), "sk": f"BODY#{run['run_id']}"},
        UpdateExpression="SET expires_at = :e",
        ExpressionAttributeValues={":e": 1},
    )
    status, b = call("GET /v1/ai/runs/{runId}/body", path_params={"runId": run["run_id"]})
    assert status == 200 and b["data"]["available"] is False and b["data"]["messages"] == []


# ---------------------------------------------------------------- queued execution through the worker


def test_api_enqueues_202_and_worker_executes(queued, aws):
    status, data = start_run(idempotency_key="k-1")
    assert status == 202 and data["data"]["status"] == "queued", data
    run_id = data["data"]["run_id"]
    status, data = call("GET /v1/ai/runs/{runId}", path_params={"runId": run_id})
    assert data["data"]["status"] == "queued"
    msgs = drain(aws, queued)
    assert len(msgs) == 1
    envelope = json.loads(msgs[0]["body"])
    assert envelope["kind"] == "ai.run" and envelope["payload"] == {"run_id": run_id}
    assert set(envelope) == {"version", "account_id", "request_id", "kind", "created_at", "payload"}
    assert ai_worker.handler(sqs_event(msgs), None) == {"batchItemFailures": []}
    status, data = call("GET /v1/ai/runs/{runId}", path_params={"runId": run_id})
    assert data["data"]["status"] == "succeeded" and data["data"]["label"] == "Simulated"
    # redelivery does nothing (no second execution, no second charge)
    calls_before = len(data["data"]["attempts"])
    assert ai_worker.handler(sqs_event(msgs), None) == {"batchItemFailures": []}
    status, data = call("GET /v1/ai/runs/{runId}", path_params={"runId": run_id})
    assert len(data["data"]["attempts"]) == calls_before
    assert budgets.status(_acct())["account"]["day"]["calls"]["settled"] == 1


def _acct():
    return find_account_id_for_user("user-a")


def test_idempotency_key_returns_the_same_run(queued, aws):
    first = start_run(idempotency_key="same")
    second = start_run(idempotency_key="same")
    assert first[0] == 202 and second[0] == 200
    assert second[1]["data"]["run_id"] == first[1]["data"]["run_id"] and second[1]["data"]["idempotent_replay"]
    assert len(drain(aws, queued)) == 1
    account("user-b")
    other = start_run("user-b", idempotency_key="same")  # keys are per account
    assert other[0] == 409  # user-b has AI disabled: the key of another tenant is never consulted


def test_concurrency_cap_per_account(queued, aws):
    enable_simulated(_acct(), max_concurrent_runs=2)
    assert start_run()[0] == 202 and start_run()[0] == 202
    status, data = start_run()
    assert status == 429 and data["error"]["code"] == "ai_concurrency_limit"
    assert len(drain(aws, queued)) == 2
    assert runs.inflight(_acct()) == 2


def test_worker_closes_run_when_ai_was_disabled_after_queueing(queued, aws, monkeypatch):
    run_id = start_run()[1]["data"]["run_id"]
    msgs = drain(aws, queued)
    monkeypatch.setenv("PML_AI_ENABLED", "false")
    assert ai_worker.handler(sqs_event(msgs), None) == {"batchItemFailures": []}
    run = runs.get_run(_acct(), run_id)
    assert run["status"] == "failed" and run["error"]["code"] == "ai_disabled"
    assert runs.inflight(_acct()) == 0


def test_worker_rejects_mismatched_run_envelopes(queued, aws):
    run_id = start_run()[1]["data"]["run_id"]
    msg = json.loads(drain(aws, queued)[0]["body"])
    bad = [
        {**msg, "payload": {"run_id": "airun_" + "0" * 26}},  # payload/request mismatch
        {**msg, "payload": {}},
        {**msg, "account_id": find_account_id_for_user("user-a")[:-1] + "0"},  # someone else's account
    ]
    records = [{"messageId": f"m{i}", "body": json.dumps(b)} for i, b in enumerate(bad[:2])]
    result = ai_worker.handler(sqs_event(records), None)
    assert {f["itemIdentifier"] for f in result["batchItemFailures"]} == {"m0", "m1"}
    result = ai_worker.handler(sqs_event([{"messageId": "m2", "body": json.dumps(bad[2])}]), None)
    assert runs.get_run(_acct(), run_id)["status"] == "queued"  # never executed under another account


def test_interrupted_run_is_settled_conservatively_and_not_rerun(queued, aws):
    acct = _acct()
    run_id = start_run()[1]["data"]["run_id"]
    msgs = drain(aws, queued)
    started = runs.start(acct, run_id)  # a worker took it ...
    res = budgets.reserve(
        acct,
        run_id=run_id,
        attempt=1,
        feature="engine.smoke_test",
        provider="simulated",
        model="m",
        project_id=None,
        amount=budgets.ZERO,
        simulated=True,
        estimated_input_tokens=10,
        max_output_tokens=10,
    )
    db.platform_table().update_item(  # ... and died: the lease expired
        Key=runs.run_key(acct, run_id),
        UpdateExpression="SET lease_until = :l",
        ExpressionAttributeValues={":l": "2000-01-01T00:00:00.000Z"},
    )
    assert started["worker_attempt"] == 1
    assert ai_worker.handler(sqs_event(msgs), None) == {"batchItemFailures": []}
    run = runs.get_run(acct, run_id)
    assert run["status"] == "failed" and run["error"]["code"] == "ai_interrupted"
    assert budgets.get_reservation(acct, run_id, 1)["status"] == "settled" and res["status"] == "active"
    assert runs.inflight(acct) == 0


# ---------------------------------------------------------------- engine behaviour


def test_repair_once_then_success(ai_on):
    with simulate("invalid_once"):
        run = start_run()[1]["data"]
    assert run["status"] == "succeeded" and run["validation"] == {"valid": True, "repaired": True}
    assert len(run["attempts"]) == 2


def test_invalid_output_is_a_typed_failure(ai_on):
    with simulate("invalid_always"):
        run = start_run()[1]["data"]
    assert run["status"] == "failed" and run["error"]["code"] == "ai_output_invalid"
    assert run["output"] is None and len(run["attempts"]) == 2  # exactly one repair


def test_tool_calls_are_refused(ai_on):
    with simulate("tool_call"):
        run = start_run()[1]["data"]
    assert run["status"] == "failed" and run["error"]["code"] == "ai_output_invalid"


def test_provider_errors_are_typed_and_reservations_released(ai_on, monkeypatch):
    from ai_engine import engine

    monkeypatch.setattr(engine, "_sleep", lambda s: None)
    with simulate("rate_limited"):
        run = start_run()[1]["data"]
    assert run["status"] == "failed" and run["error"]["code"] == "ai_provider_error"
    day = budgets.status(ai_on)["account"]["day"]
    assert day["reserved_usd"] == 0 and day["calls"]["released"] >= 1
    with simulate("provider_error"):
        run = start_run()[1]["data"]
    assert run["status"] == "failed" and runs.inflight(ai_on) == 0


def test_missing_usage_is_labelled(ai_on):
    with simulate("no_usage"):
        run = start_run()[1]["data"]
    assert run["status"] == "succeeded" and run["usage"]["reported"] is False


def test_on_result_hook_gets_mode_and_never_executes(ai_on):
    seen = []
    spec = FeatureSpec(
        name="test.hook",
        title="Hook",
        input_schema={"type": "object", "additionalProperties": False, "properties": {}},
        output_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {"summary": {"type": "string"}},
            "required": ["summary"],
        },
        prompt=PromptTemplate("test.hook", "2", "s", "t"),
        requires_project=False,
        simulated_output=lambda sim: {"summary": "done"},
        on_result=lambda outcome: seen.append(outcome) or {"recommendation_ids": ["rec_1"]},
    )
    features.register_feature(spec)
    try:
        enable_simulated(ai_on, mode="policy")
        run = start_run(feature="test.hook")[1]["data"]
        assert run["status"] == "succeeded" and run["links"] == {"recommendation_ids": ["rec_1"]}
        assert run["prompt"] == {"template_id": "test.hook", "version": "2"}
        assert seen[0].mode == "policy" and seen[0].simulated is True and seen[0].output == {"summary": "done"}
    finally:
        features.unregister_feature("test.hook")


def test_run_feature_sync_and_provider_test(ai_on):
    run = run_feature_sync(ai_on, actor="tester", feature="engine.smoke_test")
    assert run["status"] == "succeeded"
    assert execute_run(ai_on, run["run_id"])["status"] == "succeeded"  # idempotent
    status, data = call("POST /v1/ai/providers/{provider}/test", path_params={"provider": "simulated"})
    assert status == 200 and data["data"]["output"]["ok"] is True and data["data"]["label"] == "Simulated"
    status, data = call("POST /v1/ai/providers/{provider}/test", path_params={"provider": "openai"})
    assert data["data"]["status"] == "failed" and data["data"]["error"]["code"] == "ai_provider_not_allowed"


def test_status_reports_account_state(ai_on):
    status, data = call("GET /v1/ai/status")
    assert status == 200, data
    s = data["data"]
    assert s["ai_enabled"] is True and s["account_enabled"] is True and s["simulated_only"] is True
    assert s["mode"] == "advisory"


def test_runs_queued_too_long_are_never_executed_late(queued, aws):
    acct = _acct()
    run_id = start_run()[1]["data"]["run_id"]
    msgs = drain(aws, queued)
    db.platform_table().update_item(
        Key=runs.run_key(acct, run_id),
        UpdateExpression="SET created_at = :c",
        ExpressionAttributeValues={":c": "2000-01-01T00:00:00.000Z"},
    )
    assert ai_worker.handler(sqs_event(msgs), None) == {"batchItemFailures": []}
    run = runs.get_run(acct, run_id)
    assert run["status"] == "failed" and run["error"]["code"] == "ai_expired" and not run.get("attempts")
    assert run.get("started_at") is None  # never started
    assert runs.inflight(acct) == 0


NULLABLE_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "owner", "score", "items"],
    "properties": {
        "summary": {"type": "string"},
        "owner": {"type": ["string", "null"]},
        "score": {"type": ["number", "null"]},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "estimate"],
                "properties": {"name": {"type": "string"}, "estimate": {"type": ["number", "null"]}},
            },
        },
    },
}
NULLABLE_VALUE = {
    "summary": "done",
    "owner": None,
    "score": 0.1,
    "items": [{"name": "a", "estimate": None}, {"name": "b", "estimate": 2.5}],
}


def test_stored_output_round_trips_nulls_exactly(ai_on):
    """DynamoDB maps drop ``None`` members: a validated output must read back exactly (nullable fields included)."""
    from ai_engine.schema import validate

    spec = FeatureSpec(
        name="test.nullable",
        title="Nullable",
        input_schema={"type": "object", "additionalProperties": False, "properties": {}},
        output_schema=NULLABLE_OUTPUT,
        prompt=PromptTemplate("test.nullable", "1", "s", "t"),
        requires_project=False,
        simulated_output=lambda sim: json.loads(json.dumps(NULLABLE_VALUE)),
    )
    features.register_feature(spec)
    try:
        run = start_run(feature="test.nullable")[1]["data"]
        assert run["status"] == "succeeded", run.get("error")
        assert run["output"] == NULLABLE_VALUE
        assert validate(run["output"], NULLABLE_OUTPUT) == []
        status, data = call("GET /v1/ai/runs/{runId}", path_params={"runId": run["run_id"]})
        assert status == 200 and data["data"]["output"] == NULLABLE_VALUE
        assert runs.get_run(ai_on, run["run_id"])["output"] == NULLABLE_VALUE
    finally:
        features.unregister_feature("test.nullable")


def test_legacy_stored_output_map_is_still_readable(ai_on):
    """Runs stored before the canonical JSON attribute (output as a DynamoDB map) keep reading back."""
    run = run_feature_sync(ai_on, actor="tester", feature="engine.smoke_test")
    key = runs.run_key(ai_on, run["run_id"])
    db.platform_table().update_item(
        Key=key,
        UpdateExpression="SET #o = :o REMOVE #j",
        ExpressionAttributeNames={"#o": "output", "#j": "output_json"},
        ExpressionAttributeValues={":o": {"summary": "legacy", "count": 3}},
    )
    assert runs.get_run(ai_on, run["run_id"])["output"] == {"summary": "legacy", "count": 3}
    # a corrupt canonical attribute never breaks reads: the legacy map (if any) is used instead
    db.platform_table().update_item(
        Key=key,
        UpdateExpression="SET #j = :j",
        ExpressionAttributeNames={"#j": "output_json"},
        ExpressionAttributeValues={":j": "{not json"},
    )
    assert runs.get_run(ai_on, run["run_id"])["output"] == {"summary": "legacy", "count": 3}


# ---------------------------------------------------------------- stored body size (v0.7 security review fix)


def _huge_prompt(monkeypatch):
    """Make every built prompt carry a long multibyte user message (as a 60,000-token review context can):
    within the character limits, beyond DynamoDB's 400 KB item limit in UTF-8 bytes."""
    from ai_engine import engine, prompts

    real = prompts.build

    def build(*args, **kwargs):
        built = real(*args, **kwargs)
        text = built.messages[0].text + "\n" + "\U0001f600" * 120_000  # ~480 KB
        return prompts.BuiltPrompt(built.system, [prompts.Message("user", text)], built.nonce, len(text))

    monkeypatch.setattr(engine.prompts, "build", build)


def _only_run(acct):
    items, _ = runs.list_runs(acct, {})
    assert len(items) == 1
    return runs.get_run(acct, items[0]["run_id"])


def test_large_multibyte_run_body_is_bounded_in_bytes_and_marked(ai_on, monkeypatch):
    from ai_engine import engine

    _huge_prompt(monkeypatch)
    start_run()
    run = _only_run(ai_on)
    assert run["status"] == "succeeded", run.get("error")
    assert runs.inflight(ai_on) == 0
    item = db.platform_table().get_item(Key={"pk": runs.partition(ai_on), "sk": f"BODY#{run['run_id']}"})["Item"]
    assert len(json.dumps(item, ensure_ascii=False, default=str).encode()) < 350_000
    text = item["messages"][0]["text"]
    assert len(text.encode()) <= engine.MAX_BODY_MESSAGES_BYTES
    assert text.endswith(engine.TRUNCATION_MARKER.format(limit=engine.MAX_BODY_MESSAGES_BYTES))


def test_a_run_whose_record_cannot_be_stored_is_failed_and_releases_its_slot(ai_on, monkeypatch):
    from botocore.exceptions import ClientError

    from ai_engine import store as engine_store

    real = engine_store.transact

    def transact(items):
        if any("Put" in i and str(i["Put"]["Item"].get("sk", {}).get("S", "")).startswith("BODY#") for i in items):
            raise ClientError(
                {"Error": {"Code": "ValidationException", "Message": "Item size has exceeded the maximum"}},
                "TransactWriteItems",
            )
        return real(items)

    monkeypatch.setattr(engine_store, "transact", transact)
    start_run()
    run = _only_run(ai_on)
    assert run["status"] == "failed" and run["error"]["code"] == "ai_storage_error"
    assert runs.inflight(ai_on) == 0
    day = budgets.status(ai_on)["account"]["day"]
    assert day["reserved_usd"] == 0
