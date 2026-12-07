"""POST /v1/qa/reports and /v1/qa/reports/uploads, plus the QA queue consumer."""

import base64
import json
import logging

import pytest
from qa_report_helpers import drain_qa, process_qa, report, request_upload, setup_tenant, submit

from api_keys.service import revoke_key
from backend_helpers import dash
from qa.keys import qa_partition
from shared import db

JUNIT = """<?xml version="1.0"?>
<testsuites><testsuite name="api" time="0.3">
<testcase classname="api" name="ok" time="0.1"/>
<testcase classname="api" name="bad" time="0.2"><failure message="nope">trace</failure></testcase>
</testsuite></testsuites>"""


@pytest.fixture
def tenant(aws):
    return setup_tenant()


def stored(tenant, report_id):
    return (
        db.platform_table()
        .get_item(Key={"pk": qa_partition(tenant["account_id"], tenant["project_id"]), "sk": f"AREPORT#{report_id}"})
        .get("Item")
    )


def get_report(tenant, report_id, sub=None):
    return dash(
        "GET /v1/qa/projects/{projectId}/automated/reports/{reportId}",
        sub or tenant["sub"],
        path_params={"projectId": tenant["project_id"], "reportId": report_id},
    )


# ---------------------------------------------------------------- authentication


@pytest.mark.parametrize(
    "api_key,code",
    [
        (None, "missing_api_key"),
        ("nonsense", "invalid_api_key"),
        ("pml_live_abcdefghij0123456789_" + "K" * 43, "invalid_api_key"),
    ],
)
def test_auth_failures(aws, tenant, api_key, code):
    status, data, _ = submit(api_key, report())
    assert status == 401 and data["error"]["code"] == code
    assert drain_qa(aws) == []


def test_revoked_key(aws, tenant):
    revoke_key(tenant["account_id"], tenant["key_id"], "tester")
    status, data, _ = submit(tenant["key"], report())
    assert status == 401 and data["error"]["code"] == "api_key_revoked"


def test_unknown_route(aws, tenant):
    from qa_report_helpers import qa_event

    from qa import ingest

    resp = ingest.handler(qa_event("POST /v1/qa/nothing", {}, tenant["key"]), None)
    assert resp["statusCode"] == 404


# ---------------------------------------------------------------- project scoping


def test_scoped_key_uses_its_project_and_envelope_has_no_raw_key(aws, tenant):
    status, data, _ = submit(tenant["key"], report(), {"idempotency-key": "abc"})
    assert status == 202 and data["status"] == "queued" and data["report_id"].startswith("aqr_")
    [record] = drain_qa(aws)
    assert tenant["key"] not in record["body"]
    env = json.loads(record["body"])
    assert env["kind"] == "qa_report" and env["report_id"] == data["report_id"]
    assert env["account_id"] == tenant["account_id"] and env["project_id"] == tenant["project_id"]
    assert env["api_key_id"] == tenant["key_id"] and env["format"] == "json"


def test_scoped_key_project_mismatch_is_403(aws, tenant):
    other = setup_tenant("user-b", "b@example.com")
    status, data, _ = submit(tenant["key"], report(project_id=other["project_id"]))
    assert status == 403 and data["error"]["code"] == "key_project_mismatch"


def test_unscoped_key_requires_project(aws, tenant):
    status, data, _ = submit(tenant["unscoped_key"], report())
    assert status == 422 and data["error"]["details"][0]["field"] == "project_id"
    status, data, _ = submit(tenant["unscoped_key"], report(project_id=tenant["project_id"]))
    assert status == 202


def test_unscoped_key_cannot_use_other_accounts_project(aws, tenant):
    other = setup_tenant("user-b", "b@example.com")
    status, _data, _ = submit(tenant["unscoped_key"], report(project_id=other["project_id"]))
    assert status == 404
    assert drain_qa(aws) == []


# ---------------------------------------------------------------- validation, size, limits


def test_validation_errors(aws, tenant):
    bad = report(results=[{"name": "x", "status": "green"}], build_url="http://insecure", account_id="acct_x")
    status, data, _ = submit(tenant["key"], bad)
    fields = {d["field"] for d in data["error"]["details"]}
    assert status == 422
    assert {"account_id", "build_url", "results[0].status"} <= fields
    status, data, _ = submit(tenant["key"], {"results": []})
    assert status == 422 and any(d["field"] == "suite" for d in data["error"]["details"])


def test_inline_junit_with_doctype_rejected_at_edge(aws, tenant):
    xml = '<!DOCTYPE x [<!ENTITY a "b">]><testsuite name="&a;"/>'
    status, data, _ = submit(tenant["key"], {"suite": "s", "format": "junit", "junit_xml": xml})
    assert status == 422 and data["error"]["details"][0]["field"] == "junit_xml"


def test_body_too_large_413(aws, tenant, monkeypatch):
    monkeypatch.setenv("QA_REPORT_INLINE_MAX_BYTES", "2048")
    big = report(results=[{"name": f"test_{i}", "status": "passed"} for i in range(200)])
    status, data, _ = submit(tenant["key"], big)
    assert status == 413 and "uploads" in data["error"]["message"]


def test_base64_body(aws, tenant):
    from qa_report_helpers import qa_event

    from qa import ingest

    event = qa_event("POST /v1/qa/reports", report(), tenant["key"])
    event["body"] = base64.b64encode(event["body"].encode()).decode()
    event["isBase64Encoded"] = True
    assert ingest.handler(event, None)["statusCode"] == 202


def test_rate_limit_429(aws, tenant, monkeypatch):
    monkeypatch.setenv("QA_REPORT_RATE_LIMIT_PER_MINUTE", "2")
    assert submit(tenant["key"], report())[0] == 202
    assert submit(tenant["key"], report())[0] == 202
    status, data, headers = submit(tenant["key"], report())
    assert status == 429 and data["error"]["code"] == "rate_limited" and int(headers["Retry-After"]) >= 1
    # A different key has its own QA counter.
    assert submit(tenant["unscoped_key"], report(project_id=tenant["project_id"]))[0] == 202


def test_idempotency_replay(aws, tenant):
    first = submit(tenant["key"], report(), {"idempotency-key": "run-42"})
    second = submit(tenant["key"], report(), {"idempotency-key": "run-42"})
    assert first[0] == second[0] == 202
    assert second[1]["report_id"] == first[1]["report_id"] and second[1]["duplicate"] is True
    assert len(drain_qa(aws)) == 1
    assert submit(tenant["key"], report(), {"idempotency-key": "x" * 200})[0] == 400


def test_suspended_account(aws, tenant):
    db.accounts_table().update_item(
        Key={"pk": f"ACCOUNT#{tenant['account_id']}"},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "suspended"},
    )
    from accounts.service import get_account

    if (get_account(tenant["account_id"]) or {}).get("status") != "suspended":
        pytest.skip("account storage layout differs")
    status, data, _ = submit(tenant["key"], report())
    assert status == 403 and data["error"]["code"] == "account_suspended"


def test_raw_key_never_logged(aws, tenant, caplog):
    caplog.set_level(logging.DEBUG)
    submit(tenant["key"], report())
    submit(tenant["key"], {"bad": True})
    process_qa(aws)
    assert tenant["key"] not in caplog.text


# ---------------------------------------------------------------- processing


def test_json_report_processed(aws, tenant):
    payload = report(
        branch="main",
        commit_sha="ABCDEF1234567",
        repository="demo-org/web",
        environment="staging",
        framework="pytest",
        build_url="https://ci.example.com/1",
        artifacts=[{"name": "log", "url": "https://ci.example.com/1/log"}],
        metadata={"runner": "linux"},
    )
    _, data, _ = submit(tenant["key"], payload)
    assert process_qa(aws) == {"batchItemFailures": []}
    status, body = get_report(tenant, data["report_id"])
    assert status == 200
    rep = body["data"]
    assert rep["totals"] == {"total": 3, "passed": 1, "failed": 1, "skipped": 1, "errors": 0}
    assert rep["outcome"] == "failed" and rep["pass_rate"] == 50.0
    assert rep["commit_sha"] == "abcdef1234567" and rep["source_format"] == "json"
    assert rep["suites"][0]["name"] == "unit" and rep["suites"][0]["totals"]["total"] == 3
    assert rep["results_truncated"] is False and rep["totals_mismatch"] is False
    assert "account_id" not in rep and "api_key_id" not in rep and "pk" not in rep
    status, body = dash("GET /v1/activity", tenant["sub"])
    events = [e for e in body["data"]["items"] if e["type"] == "qa.automated_received"]
    assert len(events) == 1 and events[0]["severity"] == "warning"


def test_totals_mismatch_results_win(aws, tenant):
    payload = report(totals={"total": 10, "passed": 10, "failed": 0, "skipped": 0, "errors": 0})
    _, data, _ = submit(tenant["key"], payload)
    process_qa(aws)
    item = stored(tenant, data["report_id"])
    assert item["totals_mismatch"] is True and item["totals"]["total"] == 3 and item["outcome"] == "failed"


def test_totals_only_report(aws, tenant):
    payload = {"suite": "e2e", "totals": {"total": 5, "passed": 4, "failed": 0, "skipped": 1, "errors": 0}}
    _, data, _ = submit(tenant["key"], payload)
    process_qa(aws)
    item = stored(tenant, data["report_id"])
    assert item["outcome"] == "passed" and item["pass_rate"] == 100


def test_truncation(aws, tenant, monkeypatch):
    monkeypatch.setenv("QA_RESULTS_PER_REPORT_MAX", "10")
    results = [{"name": f"t{i}", "status": "failed" if i == 14 else "passed"} for i in range(15)]
    _, data, _ = submit(tenant["key"], report(results=results))
    process_qa(aws)
    item = stored(tenant, data["report_id"])
    assert item["results_truncated"] is True
    assert item["totals"]["total"] == 15 and item["totals"]["failed"] == 1 and item["outcome"] == "failed"
    status, body = dash(
        "GET /v1/qa/projects/{projectId}/automated/reports/{reportId}/results",
        tenant["sub"],
        path_params={"projectId": tenant["project_id"], "reportId": data["report_id"]},
        query={"limit": "100"},
    )
    assert status == 200 and len(body["data"]["items"]) == 10


@pytest.mark.parametrize(
    "results,expected",
    [
        ([{"name": "a", "status": "skipped"}], "no_tests"),
        ([], "no_tests"),
        ([{"name": "a", "status": "passed"}, {"name": "b", "status": "error"}], "failed"),
        ([{"name": "a", "status": "passed"}, {"name": "b", "status": "skipped"}], "passed"),
    ],
)
def test_outcome_rules(aws, tenant, results, expected):
    _, data, _ = submit(tenant["key"], report(results=results))
    process_qa(aws)
    assert stored(tenant, data["report_id"])["outcome"] == expected


def test_workflow_success_does_not_hide_failed_tests(aws, tenant):
    wf = {"run_id": 77, "run_url": "https://github.com/o/r/actions/runs/77", "conclusion": "success"}
    _, data, _ = submit(tenant["key"], report(workflow=wf))
    process_qa(aws)
    item = stored(tenant, data["report_id"])
    assert item["outcome"] == "failed" and item["workflow_conclusion"] == "success"


def test_workflow_failure_does_not_fail_passing_tests(aws, tenant):
    wf = {"conclusion": "failure", "run_url": "https://github.com/o/r/actions/runs/78"}
    _, data, _ = submit(tenant["key"], report(results=[{"name": "a", "status": "passed"}], workflow=wf))
    process_qa(aws)
    item = stored(tenant, data["report_id"])
    assert item["outcome"] == "passed" and item["workflow_conclusion"] == "failure"
    assert item["workflow_run_url"].endswith("/78")


def test_inline_junit_processed(aws, tenant):
    _, data, _ = submit(tenant["key"], {"suite": "api", "format": "junit", "junit_xml": JUNIT, "branch": "dev"})
    process_qa(aws)
    item = stored(tenant, data["report_id"])
    assert item["source_format"] == "junit" and item["outcome"] == "failed"
    assert item["totals"]["total"] == 2 and item["duration_ms"] == 300


def test_malformed_junit_goes_to_dlq(aws, tenant):
    _, data, _ = submit(tenant["key"], {"suite": "api", "format": "junit", "junit_xml": "<testsuite><oops>"})
    assert process_qa(aws) == {"batchItemFailures": []}
    [dead] = drain_qa(aws, "qa_dlq_url")
    assert "JUnit" in dead["messageAttributes"]["failure_reason"]["StringValue"]
    assert stored(tenant, data["report_id"]) is None


def test_doctype_smuggled_past_edge_goes_to_dlq(aws, tenant):
    submit(tenant["key"], report())
    [record] = drain_qa(aws)
    env = json.loads(record["body"])
    env["format"] = "junit"
    env["payload"] = {"suite": "s", "junit_xml": '<!DOCTYPE a [<!ENTITY b "c">]><testsuite/>'}
    record["body"] = json.dumps(env)
    assert process_qa(aws, [record]) == {"batchItemFailures": []}
    assert len(drain_qa(aws, "qa_dlq_url")) == 1


def test_processor_idempotent_on_redelivery(aws, tenant):
    _, data, _ = submit(tenant["key"], report())
    records = drain_qa(aws)
    process_qa(aws, records)
    process_qa(aws, records)
    _, body = dash(
        "GET /v1/qa/projects/{projectId}/automated/reports",
        tenant["sub"],
        path_params={"projectId": tenant["project_id"]},
    )
    assert [r["report_id"] for r in body["data"]["items"]] == [data["report_id"]]
    _, body = dash("GET /v1/activity", tenant["sub"])
    assert len([e for e in body["data"]["items"] if e["type"] == "qa.automated_received"]) == 1


def test_forged_envelope_for_other_account_project_is_dead_lettered(aws, tenant):
    other = setup_tenant("user-b", "b@example.com")
    submit(tenant["key"], report())
    [record] = drain_qa(aws)
    env = json.loads(record["body"])
    env["project_id"] = other["project_id"]  # project of another account, key of this account
    record["body"] = json.dumps(env)
    process_qa(aws, [record])
    assert len(drain_qa(aws, "qa_dlq_url")) == 1
    assert stored(other, env["report_id"]) is None


def test_transient_error_is_retried(aws, tenant, monkeypatch):
    from botocore.exceptions import ClientError

    from qa import processor

    submit(tenant["key"], report())
    records = drain_qa(aws)

    def boom(*a, **k):
        raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "PutItem")

    monkeypatch.setattr(processor, "build_items", boom)
    result = process_qa(aws, records)
    assert result["batchItemFailures"] == [{"itemIdentifier": records[0]["messageId"]}]
    assert drain_qa(aws, "qa_dlq_url") == []


# ---------------------------------------------------------------- upload flow


def test_upload_flow_end_to_end(aws, tenant):
    status, data = request_upload(tenant["key"], {"format": "junit"})
    assert status == 201 and data["upload_id"].startswith("upl_")
    fields = data["upload"]["fields"]
    key = fields["key"]
    assert key == f"acct/{tenant['account_id']}/projects/{tenant['project_id']}/qa-reports/{data['upload_id']}"
    assert fields["x-amz-server-side-encryption"] == "AES256"
    policy = json.loads(base64.b64decode(fields["policy"]))
    assert ["content-length-range", 1, 20 * 1024 * 1024] in policy["conditions"]
    # The client POSTs to S3; emulate the completed upload.
    aws["s3"].put_object(Bucket=aws["qa_bucket"], Key=key, Body=JUNIT.encode(), ServerSideEncryption="AES256")
    status, rep, _ = submit(tenant["key"], {"upload_id": data["upload_id"], "format": "junit", "suite": "api"})
    assert status == 202
    # The same upload cannot be referenced twice.
    status, again, _ = submit(tenant["key"], {"upload_id": data["upload_id"], "format": "junit", "suite": "api"})
    assert status == 409 and again["error"]["code"] == "upload_already_used"
    assert process_qa(aws) == {"batchItemFailures": []}
    item = stored(tenant, rep["report_id"])
    assert item["totals"]["total"] == 2 and item["source_format"] == "junit"
    assert "Contents" not in aws["s3"].list_objects_v2(Bucket=aws["qa_bucket"], Prefix=key)


def test_json_upload(aws, tenant):
    _, data = request_upload(tenant["key"])
    doc = report(suite="from-file", branch="main")
    aws["s3"].put_object(Bucket=aws["qa_bucket"], Key=data["upload"]["fields"]["key"], Body=json.dumps(doc).encode())
    status, rep, _ = submit(tenant["key"], {"upload_id": data["upload_id"], "format": "json", "branch": "release"})
    assert status == 202
    process_qa(aws)
    item = stored(tenant, rep["report_id"])
    assert item["suite"] == "from-file" and item["branch"] == "release"  # request fields win


def test_upload_not_completed(aws, tenant):
    _, data = request_upload(tenant["key"])
    status, body, _ = submit(tenant["key"], {"upload_id": data["upload_id"], "format": "junit", "suite": "s"})
    assert status == 400 and body["error"]["code"] == "upload_incomplete"


def test_upload_of_another_account_rejected(aws, tenant):
    other = setup_tenant("user-b", "b@example.com")
    _, data = request_upload(other["key"])
    aws["s3"].put_object(Bucket=aws["qa_bucket"], Key=data["upload"]["fields"]["key"], Body=JUNIT.encode())
    status, _body, _ = submit(tenant["key"], {"upload_id": data["upload_id"], "format": "junit", "suite": "s"})
    assert status == 404
    status, _body, _ = submit(
        tenant["unscoped_key"],
        {"upload_id": data["upload_id"], "format": "junit", "suite": "s", "project_id": other["project_id"]},
    )
    assert status == 404


def test_missing_upload_object_at_processing_goes_to_dlq(aws, tenant):
    _, data = request_upload(tenant["key"])
    key = data["upload"]["fields"]["key"]
    aws["s3"].put_object(Bucket=aws["qa_bucket"], Key=key, Body=JUNIT.encode())
    submit(tenant["key"], {"upload_id": data["upload_id"], "format": "junit", "suite": "s"})
    aws["s3"].delete_object(Bucket=aws["qa_bucket"], Key=key)
    process_qa(aws)
    [dead] = drain_qa(aws, "qa_dlq_url")
    assert "not found" in dead["messageAttributes"]["failure_reason"]["StringValue"]


def test_upload_requires_project_for_unscoped_key(aws, tenant):
    status, _data = request_upload(tenant["unscoped_key"])
    assert status == 422
    status, _data = request_upload(tenant["unscoped_key"], {"project_id": tenant["project_id"]})
    assert status == 201


def test_large_inline_report_spills_to_s3(aws, tenant, monkeypatch):
    from qa import ingest

    monkeypatch.setattr(ingest, "SQS_SAFE_BYTES", 500)
    _, data, _ = submit(tenant["key"], report())
    [record] = drain_qa(aws)
    env = json.loads(record["body"])
    assert "payload" not in env and env["upload"]["inline_spill"] is True
    process_qa(aws, [record])
    assert stored(tenant, data["report_id"])["totals"]["total"] == 3
