from __future__ import annotations

import socket
import uuid
from datetime import UTC, datetime

import pytest

from pml_orchestrator.api import ApiError, DuplicateRequest, NetworkError, OrchestratorClient, StaleLease


def test_headers_on_mutating_requests(fake_api, client_for):
    cred = fake_api.add_host()
    client = client_for(fake_api, cred)
    client.heartbeat({"cpu_percent": 1})
    req = fake_api.requests[-1]
    assert req["headers"]["authorization"] == f"Bearer {cred}"
    uuid.UUID(req["headers"]["x-pml-request-id"])
    at = datetime.fromisoformat(req["headers"]["x-pml-timestamp"].replace("Z", "+00:00"))
    assert abs((datetime.now(UTC) - at).total_seconds()) < 5
    client.get_config()
    assert "x-pml-request-id" not in fake_api.requests[-1]["headers"]


def test_retries_5xx_with_same_request_id_and_backoff(fake_api, client_for):
    delays: list[float] = []
    client = client_for(fake_api, sleep=delays.append, rng=lambda: 1.0, backoff_base=1.0, backoff_max=60)
    fake_api.fail_next = [503, 502, 500]
    client.request("POST", "/v1/orchestrator/heartbeat", {}, max_retries=4)
    ids = {r["headers"]["x-pml-request-id"] for r in fake_api.requests}
    assert len(fake_api.requests) == 4 and len(ids) == 1
    assert delays == [1.0, 2.0, 4.0]  # exponential (rng=1 → upper bound of the jitter window)


def test_jitter_and_cap():
    client = OrchestratorClient("https://api.example.com", "x", backoff_base=1, backoff_max=10, rng=lambda: 0.5)
    assert client.backoff(0) == 0.5
    assert client.backoff(10) == 5.0  # capped at 10, jittered
    assert client.backoff(3, retry_after=2) == 2


def test_429_is_retried(fake_api, client_for):
    client = client_for(fake_api)
    fake_api.fail_next = [429]
    assert client.get_config()["heartbeat_interval_seconds"] == 60


def test_4xx_not_retried(fake_api, client_for):
    client = client_for(fake_api)
    fake_api.fail_next = [400]
    with pytest.raises(ApiError) as exc:
        client.heartbeat({})
    assert exc.value.status == 400 and len(fake_api.requests) == 1
    bad = client_for(fake_api, "pmlh_bad_" + "x" * 20)
    with pytest.raises(ApiError) as exc:
        bad.get_config()
    assert exc.value.status == 401


def test_stale_lease_raises_without_retry(fake_api, client_for):
    client = client_for(fake_api)
    fake_api.enqueue({"job_id": "job_" + "c" * 26})
    with pytest.raises(StaleLease):
        client.renew_lease("job_" + "c" * 26, "lse_" + "0" * 32, 1)
    assert len(fake_api.requests) == 1


def test_duplicate_after_retry_is_reported(fake_api, client_for):
    client = client_for(fake_api)
    rid = str(uuid.uuid4())
    client.request("POST", "/v1/orchestrator/heartbeat", {}, request_id=rid)
    fake_api.fail_next = [503]
    with pytest.raises(DuplicateRequest):
        client.request("POST", "/v1/orchestrator/heartbeat", {}, request_id=rid)


def test_network_errors_retry_then_fail():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    slept: list[float] = []
    client = OrchestratorClient(
        f"http://127.0.0.1:{port}", "x", sleep=slept.append, max_retries=2, use_env_proxy=False, timeout=2
    )
    with pytest.raises(NetworkError):
        client.get_config()
    assert len(slept) == 2


def test_https_required():
    with pytest.raises(ValueError):
        OrchestratorClient("http://api.example.com", "x")


def test_client_repr_hides_credential():
    client = OrchestratorClient("https://api.example.com", "pmlh_abcd_" + "s" * 30)
    assert "pmlh_" not in repr(client)
