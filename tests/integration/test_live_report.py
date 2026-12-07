"""Optional live smoke test against a deployed stack.

Skipped unless PML_LIVE_AWS=1, PML_API_URL and PML_API_KEY are set. It sends one report and checks the 202 response;
it never runs in CI by default and never deploys anything.
"""

import json
import os
import urllib.error
import urllib.request

import pytest

LIVE = os.environ.get("PML_LIVE_AWS") == "1" and os.environ.get("PML_API_URL") and os.environ.get("PML_API_KEY")

pytestmark = pytest.mark.skipif(not LIVE, reason="set PML_LIVE_AWS=1, PML_API_URL and PML_API_KEY to run")


def _post(body: dict, key: str) -> tuple[int, dict]:
    request = urllib.request.Request(
        os.environ["PML_API_URL"],
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-API-Key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_live_report_accepted():
    report = {"agent": "Live Smoke Test", "message": "hello", "data": {"status": "ok"}}
    status, body = _post(report, os.environ["PML_API_KEY"])
    assert status == 202
    assert body["status"] == "accepted"
    assert body["message_id"]


def test_live_invalid_key_rejected():
    status, _ = _post({"agent": "x", "message": "y"}, "pml_live_00000000000000000000_invalid")
    assert status == 401
