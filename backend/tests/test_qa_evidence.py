"""QA Manager evidence: pre-signed uploads, content verification, downloads, deletion and isolation."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

import pytest

from backend_helpers import dash
from qa import common
from qa.keys import qa_partition

BASE = "/v1/qa/projects/{projectId}/evidence"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def new_project(sub="user-a", name="QA project"):
    status, body = dash("POST /v1/projects", sub, body={"name": name})
    assert status == 201, body
    return body["data"]["project_id"]


def account_of(sub="user-a"):
    from accounts.service import find_account_id_for_user

    return find_account_id_for_user(sub)


def request_upload(project, sub="user-a", **fields):
    payload = {"filename": "shot.png", "content_type": "image/png", "size": len(PNG), **fields}
    return dash(f"POST {BASE}/uploads", sub, path_params={"projectId": project}, body=payload)


def upload(aws, project, content: bytes, sub="user-a", **fields):
    status, body = request_upload(project, sub, size=len(content), **fields)
    assert status == 201, body
    evidence = body["data"]["evidence"]
    key = body["data"]["upload"]["fields"]["key"]
    aws["s3"].put_object(Bucket=aws["qa_bucket"], Key=key, Body=content)
    return evidence, key


def complete(project, evidence_id, sub="user-a"):
    return dash(
        f"POST {BASE}/{{evidenceId}}/complete", sub, path_params={"projectId": project, "evidenceId": evidence_id}
    )


def test_upload_request_returns_presigned_post(aws):
    project = new_project()
    status, body = request_upload(project, filename="../../etc/My shot (1).png", run_id=None)
    assert status == 201, body
    data = body["data"]
    evidence = data["evidence"]
    assert evidence["status"] == "pending" and evidence["kind"] == "screenshot"
    assert evidence["filename"] == "My_shot__1_.png"
    assert evidence["expires_at_iso"]
    fields = data["upload"]["fields"]
    account = account_of()
    assert fields["key"] == f"acct/{account}/projects/{project}/evidence/{evidence['evidence_id']}"
    assert fields["Content-Type"] == "image/png"
    assert fields["x-amz-server-side-encryption"] == "AES256"
    assert "policy" in fields or "Policy" in fields
    assert data["upload"]["url"] and data["upload"]["expires_at"]


@pytest.mark.parametrize(
    "fields,field",
    [
        ({"filename": "x.svg", "content_type": "image/svg+xml"}, "content_type"),
        ({"filename": "page.html", "content_type": "text/html"}, "content_type"),
        ({"filename": "shot.jpg", "content_type": "image/png"}, "filename"),
        ({"filename": "noext", "content_type": "image/png"}, "filename"),
        ({"filename": "x" * 130 + ".png"}, "filename"),
        ({"size": 0}, "size"),
        ({"size": 10**12}, "size"),
        ({"kind": "malware"}, "kind"),
        ({"run_id": "trn_" + "0" * 26}, "run_id"),
        ({"defect_id": "def_" + "0" * 26}, "defect_id"),
        ({"step_index": 2}, "step_index"),
        ({"bucket": "other"}, "bucket"),
    ],
)
def test_upload_validation(aws, fields, field):
    project = new_project()
    status, body = request_upload(project, **fields)
    assert status == 422, body
    assert any(d["field"] == field for d in body["error"]["details"]), body


def test_text_log_stored_as_text_plain(aws):
    project = new_project()
    status, body = request_upload(project, filename="run.log", content_type="text/x-log", size=10)
    assert status == 201
    assert body["data"]["evidence"]["content_type"] == "text/plain" and body["data"]["evidence"]["kind"] == "log"


def test_complete_download_and_defect_link(aws):
    project = new_project()
    status, body = dash(
        "POST /v1/qa/projects/{projectId}/defects", path_params={"projectId": project}, body={"title": "Bug"}
    )
    defect_id = body["data"]["defect_id"]
    evidence, key = upload(aws, project, PNG, defect_id=defect_id, description="Broken layout")
    status, body = complete(project, evidence["evidence_id"])
    assert status == 200 and body["data"]["status"] == "available", body
    defect = dash(
        "GET /v1/qa/projects/{projectId}/defects/{defectId}", path_params={"projectId": project, "defectId": defect_id}
    )[1]["data"]
    assert defect["evidence_ids"] == [evidence["evidence_id"]]
    assert defect["history"][-1]["action"] == "linked"
    # idempotent
    assert complete(project, evidence["evidence_id"])[1]["data"]["status"] == "available"

    path = {"projectId": project, "evidenceId": evidence["evidence_id"]}
    status, body = dash(f"POST {BASE}/{{evidenceId}}/download", path_params=path)
    assert status == 200
    query = parse_qs(urlparse(body["data"]["url"]).query)
    assert query["response-content-disposition"] == ['attachment; filename="shot.png"']
    assert query["response-content-type"] == ["image/png"]
    assert body["data"]["expires_at"]

    status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query={"defect_id": defect_id})
    assert [e["evidence_id"] for e in body["data"]["items"]] == [evidence["evidence_id"]]

    status, body = dash(f"DELETE {BASE}/{{evidenceId}}", path_params=path)
    assert status == 200 and body["data"] == {"deleted": True}
    assert aws["s3"].list_objects_v2(Bucket=aws["qa_bucket"], Prefix=key).get("KeyCount") == 0
    defect = dash(
        "GET /v1/qa/projects/{projectId}/defects/{defectId}", path_params={"projectId": project, "defectId": defect_id}
    )[1]["data"]
    assert defect["evidence_ids"] == []
    assert dash(f"POST {BASE}/{{evidenceId}}/download", path_params=path)[0] == 404


def test_text_download_forced_to_text_plain(aws):
    project = new_project()
    content = b'{"ok": true}'
    evidence, _ = upload(aws, project, content, filename="data.json", content_type="application/json")
    assert complete(project, evidence["evidence_id"])[1]["data"]["status"] == "available"
    path = {"projectId": project, "evidenceId": evidence["evidence_id"]}
    url = dash(f"POST {BASE}/{{evidenceId}}/download", path_params=path)[1]["data"]["url"]
    assert parse_qs(urlparse(url).query)["response-content-type"] == ["text/plain; charset=utf-8"]


@pytest.mark.parametrize(
    "filename,content_type,content,reason",
    [
        ("shot.png", "image/png", b"GIF89a" + b"\x00" * 20, "PNG"),
        ("shot.png", "image/png", b"<svg xmlns='http://www.w3.org/2000/svg'><script>x</script></svg>", "PNG"),
        ("clip.mp4", "video/mp4", b"\x00" * 40, "MP4"),
        ("doc.pdf", "application/pdf", b"<html>", "PDF"),
        ("run.txt", "text/plain", b"  <!DOCTYPE html><html><script>alert(1)</script>", "HTML"),
        ("run.txt", "text/plain", b"\xef\xbb\xbf<svg onload=alert(1)>", "HTML"),
        ("run.log", "text/plain", b"line\x00binary", "NUL"),
        ("data.json", "application/json", b"{not json", "JSON"),
        ("data.csv", "text/csv", b"<script>alert(1)</script>", "HTML"),
    ],
)
def test_content_verification_rejects(aws, filename, content_type, content, reason):
    project = new_project()
    evidence, key = upload(aws, project, content, filename=filename, content_type=content_type)
    status, body = complete(project, evidence["evidence_id"])
    assert status == 200 and body["data"]["status"] == "rejected", body
    assert reason in body["data"]["rejection_reason"]
    assert aws["s3"].list_objects_v2(Bucket=aws["qa_bucket"], Prefix=key).get("KeyCount") == 0
    path = {"projectId": project, "evidenceId": evidence["evidence_id"]}
    assert dash(f"POST {BASE}/{{evidenceId}}/download", path_params=path)[0] == 409
    assert complete(project, evidence["evidence_id"])[0] == 409


@pytest.mark.parametrize(
    "filename,content_type,content",
    [
        ("a.jpg", "image/jpeg", b"\xff\xd8\xff\xe0" + b"\x00" * 10),
        ("a.gif", "image/gif", b"GIF89a" + b"\x00" * 10),
        ("a.webp", "image/webp", b"RIFF\x10\x00\x00\x00WEBPVP8 "),
        ("a.mp4", "video/mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 8),
        ("a.webm", "video/webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 8),
        ("a.pdf", "application/pdf", b"%PDF-1.7\n"),
        ("a.zip", "application/zip", b"PK\x03\x04" + b"\x00" * 10),
        ("a.gz", "application/gzip", b"\x1f\x8b\x08" + b"\x00" * 10),
        ("a.csv", "text/csv", b"a,b\n1,2\n"),
        ("a.ndjson", "application/x-ndjson", b'{"a":1}\n{"b":2}\n'),
        ("a.json", "application/json", json.dumps({"x": [1, 2]}).encode()),
    ],
)
def test_content_verification_accepts(aws, filename, content_type, content):
    project = new_project()
    evidence, _ = upload(aws, project, content, filename=filename, content_type=content_type)
    _status, body = complete(project, evidence["evidence_id"])
    assert body["data"]["status"] == "available", body


def test_size_mismatch_and_missing_upload(aws):
    project = new_project()
    _status, body = request_upload(project, size=len(PNG) + 5)
    evidence = body["data"]["evidence"]
    assert complete(project, evidence["evidence_id"])[1]["error"]["code"] == "upload_missing"
    aws["s3"].put_object(Bucket=aws["qa_bucket"], Key=body["data"]["upload"]["fields"]["key"], Body=PNG)
    _status, body = complete(project, evidence["evidence_id"])
    assert body["data"]["status"] == "rejected" and "size" in body["data"]["rejection_reason"]


def test_retention_ttl_from_project_settings(aws):
    project = new_project()
    account = account_of()
    from shared import db

    db.platform_table().put_item(
        Item={
            "pk": qa_partition(account, project),
            "sk": "SETTINGS",
            "account_id": account,
            "project_id": project,
            "evidence_retention_days": 7,
            "version": 1,
        }
    )
    evidence = request_upload(project)[1]["data"]["evidence"]
    item = common.get_item(qa_partition(account, project), f"EVID#{evidence['evidence_id']}")
    created = item["created_at"][:10]
    assert int(item["expires_at"]) > 0 and evidence["expires_at_iso"][:10] > created


def test_account_isolation(aws):
    project = new_project()
    evidence, key = upload(aws, project, PNG)
    new_project("user-b", "B project")
    path = {"projectId": project, "evidenceId": evidence["evidence_id"]}
    assert complete(project, evidence["evidence_id"], sub="user-b")[0] == 404
    assert dash(f"POST {BASE}/{{evidenceId}}/download", "user-b", path_params=path)[0] == 404
    assert dash(f"DELETE {BASE}/{{evidenceId}}", "user-b", path_params=path)[0] == 404
    assert dash(f"GET {BASE}", "user-b", path_params={"projectId": project})[0] == 404
    assert request_upload(project, sub="user-b")[0] == 404
    # The object of account A is untouched and A can still complete.
    assert aws["s3"].list_objects_v2(Bucket=aws["qa_bucket"], Prefix=key)["KeyCount"] == 1
    assert complete(project, evidence["evidence_id"])[1]["data"]["status"] == "available"


def test_list_filters_and_pagination(aws):
    project = new_project()
    ids = [request_upload(project)[1]["data"]["evidence"]["evidence_id"] for _ in range(3)]
    status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query={"limit": "2"})
    assert status == 200 and [e["evidence_id"] for e in body["data"]["items"]] == ids[::-1][:2]
    nxt = body["pagination"]["next_cursor"]
    status, body = dash(f"GET {BASE}", path_params={"projectId": project}, query={"cursor": nxt})
    assert [e["evidence_id"] for e in body["data"]["items"]] == [ids[0]]
