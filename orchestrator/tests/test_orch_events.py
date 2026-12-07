from __future__ import annotations

import json

from fake_api import make_job
from pml_orchestrator.runner import EventBatcher, check_prompt_hash


def _leased(fake_api, state):
    job = make_job()
    rec = fake_api.enqueue(job)
    rec.update(status="running", fence=1, attempt=1, lease_id="lse_x")
    assignment = {**job, "attempt": 1, "fence": 1, "lease_id": "lse_x"}
    state.insert_job(assignment)
    return rec, assignment


def test_batches_are_bounded_and_seq_monotonic(fake_api, client_for, state):
    rec, job = _leased(fake_api, state)
    stale: list[bool] = []
    batcher = EventBatcher(client_for(fake_api), state, job, on_stale=lambda: stale.append(True))
    for i in range(450):
        batcher.add("stdout", f"line {i} Bearer abcdefghijklmnopqrstuv")
    fake_api.fail_routes["events"] = [503] * 4  # first request fails all its retries
    assert batcher.flush(attempts=1) is False  # kept for later, nothing lost
    assert batcher.flush(attempts=3) is True
    sizes = [len(r["body"]["events"]) for r in fake_api.requests if r["kind"] == "events" and "events" in r["body"]]
    assert max(sizes) <= 200
    seqs = [e["seq"] for e in rec["events"]]
    assert seqs == list(range(1, 451))
    assert all("abcdefghijklmnopqrstuv" not in e["message"] for e in rec["events"])
    # sequence numbers are persisted: a new batcher for the same attempt never reuses them
    again = EventBatcher(client_for(fake_api), state, job, on_stale=lambda: None)
    again.add("event", "after restart")
    again.flush()
    assert rec["events"][-1]["seq"] > 450 and not stale


def test_stale_lease_on_events_triggers_stop(fake_api, client_for, state):
    rec, job = _leased(fake_api, state)
    stale: list[bool] = []
    batcher = EventBatcher(client_for(fake_api), state, job, on_stale=lambda: stale.append(True))
    fake_api.stale_jobs.add(job["job_id"])
    batcher.add("stdout", "x")
    assert batcher.flush() is False and stale == [True]
    batcher.add("stdout", "ignored after stale")
    assert rec["events"] == []


def test_prompt_hash_formats():
    import hashlib

    import pytest

    from pml_orchestrator.runner import JobRejected

    digest = hashlib.sha256(b"p").hexdigest()
    check_prompt_hash("p", digest)
    check_prompt_hash("p", "sha256:" + digest)
    for bad in (None, "md5:abc", digest.upper(), hashlib.sha256(b"q").hexdigest()):
        with pytest.raises(JobRejected):
            check_prompt_hash("p", bad)


def test_batches_are_bounded_by_encoded_size(fake_api, client_for, state):
    """200 events of 8000 non-ASCII characters would exceed the server's 2 MiB body cap once JSON-escaped."""
    rec, job = _leased(fake_api, state)
    batcher = EventBatcher(client_for(fake_api), state, job, on_stale=lambda: None)
    for _ in range(200):
        batcher.add("stdout", "é" * 8000)
    assert batcher.flush(attempts=3) is True
    bodies = [r["body"] for r in fake_api.requests if r["kind"] == "events"]
    assert len(bodies) > 1 and all(len(json.dumps(b)) <= 1024 * 1024 + 1024 for b in bodies)
    assert len(rec["events"]) == 200
