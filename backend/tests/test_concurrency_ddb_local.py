"""Genuine concurrency tests of the Remote Orchestrator against DynamoDB Local (opt-in).

Run with ``scripts/run_concurrency_tests.sh`` (starts DynamoDB Local, sets ``PML_DDB_LOCAL_URL``) or
``PML_DDB_LOCAL_URL=http://127.0.0.1:8000 python -m pytest -m dynamodb_local``. Skipped otherwise.

Every test calls the real Lambda handlers (dashboard + Orchestrator API) from several threads released together
by a barrier, so the requests overlap on the DynamoDB engine, which evaluates the conditional writes and
transactions. Each race is repeated ``PML_CONCURRENCY_REPEAT`` times (default 20). Invariants asserted:

* a job never has two valid leases (an old lease/fence is always refused once a newer claim exists);
* exactly one claimant per job; host and agent slot counters never exceed their limits and never drift;
* no lost updates (status never regresses, prompt hash always matches the stored prompt, one approval record);
* losers get a clean 4xx, never a 5xx.
"""

from __future__ import annotations

import hashlib
import time

import pytest
from ddb_concurrency_helpers import (  # noqa: F401 - fixtures
    Stats,
    ddb_fixture,
    ddb_tables_fixture,
    no_server_errors,
    race,
    repeat,
)

from execution_helpers import (
    approve,
    claim,
    clock_fixture,  # noqa: F401 - registers the "clock" fixture
    complete,
    create_job,
    dispatch,
    host_call,
    job_call,
    lease,
    make_task,
    second_host,
    setup_env,
)
from orch_helpers import ORCH, orch

pytestmark = pytest.mark.dynamodb_local


# ---------------------------------------------------------------- helpers


def _new_ready_job(env, host_id=None, agent=None, **payload):
    task = make_task(env["account_id"], env["project_id"])
    job = create_job({**env, "agent": agent or env["agent"]}, env["sub"], task=task, **payload)
    approve(job, env["sub"])
    return dispatch(job["job_id"], env["sub"], host_id=host_id or env["host_id"])


def _raw_job(env, job_id):
    from execution import jobstore

    return jobstore.get_job(env["account_id"], job_id, consistent=True)


def _slots(env, prefix, owner):
    from execution import jobstore

    return jobstore.slot_jobs(env["account_id"], prefix, owner)


def _host_slots(env, host_id=None):
    from execution.jobstore import SLOT_HOST

    return _slots(env, SLOT_HOST, host_id or env["host_id"])


def _agent_slots(env, agent=None):
    from execution.jobstore import SLOT_AGENT

    return _slots(env, SLOT_AGENT, (agent or env["agent"])["agent_profile_id"])


def later(fn, seconds):
    """Give the other racers a head start of ``seconds`` (varied per iteration to cover every interleaving)."""

    def run():
        time.sleep(seconds)
        return fn()

    return run


def _claim_call(credential, max_jobs=1):
    return lambda: orch(f"POST {ORCH}/jobs/claim", credential, body={"max_jobs": max_jobs})


def _claimed(outcome):
    assert outcome.status == 200, (outcome.status, outcome.body)
    return outcome.body["data"]["jobs"]


def _attempts(env, job_id):
    from execution import jobstore, keys
    from qa.common import load_all

    items = load_all(jobstore.job_pk(env["account_id"]), f"{keys.ATTEMPT}{job_id}#", maximum=100)
    return [i for i in items if i.get("job_id") == job_id]


# ---------------------------------------------------------------- claims


def test_pollers_of_one_host_claim_one_job_exactly_once(ddb):
    """K simultaneous claim requests of the same host for one queued job: exactly one assignment."""
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("same-host pollers x1 job")
    for _ in range(repeat()):
        job = _new_ready_job(env)
        outcomes = race(*[_claim_call(env["credential"]) for _ in range(6)])
        no_server_errors(outcomes)
        winners = [a for o in outcomes for a in _claimed(o) if a["job_id"] == job["job_id"]]
        assert len(winners) == 1, outcomes
        current = _raw_job(env, job["job_id"])
        assert current["status"] == "claimed" and int(current["fence"]) == 1
        assert current["lease_id"] == winners[0]["lease_id"]
        assert len(_attempts(env, job["job_id"])) == 1
        assert job["job_id"] in _host_slots(env)
        assert complete(env["credential"], winners[0])[0] == 200
        assert job["job_id"] not in _host_slots(env)
        stats.runs += 1
        stats.requests += len(outcomes)
        stats.add("single_winner")
    stats.report()


def test_claim_races_redispatch_to_another_host(ddb):
    """Host A claims while the job is re-dispatched to host B and B claims: never two claimants."""
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 8})
    other = second_host(env, ddb["sub"])
    stats = Stats("claim vs re-dispatch vs other host")
    for _ in range(repeat()):
        job = _new_ready_job(env)
        outcomes = race(
            _claim_call(env["credential"]),
            _claim_call(env["credential"]),
            lambda job=job: job_call(
                "POST", "/dispatch", job["job_id"], ddb["sub"], body={"host_id": other["host_id"]}
            ),
            _claim_call(other["credential"]),
            _claim_call(other["credential"]),
        )
        no_server_errors(outcomes)
        assignments = [(i, a) for i, o in enumerate(outcomes) if i != 2 for a in _claimed(o)]
        assignments = [(i, a) for i, a in assignments if a["job_id"] == job["job_id"]]
        assert len(assignments) <= 1, outcomes
        current = _raw_job(env, job["job_id"])
        if assignments:
            index, winner = assignments[0]
            host_id = env["host_id"] if index < 2 else other["host_id"]
            assert current["host_id"] == host_id and current["lease_id"] == winner["lease_id"]
            assert int(current["fence"]) == 1
            assert job["job_id"] in _host_slots(env, host_id)
            assert job["job_id"] not in _host_slots(env, other["host_id"] if index < 2 else env["host_id"])
            cred = env["credential"] if index < 2 else other["credential"]
            assert complete(cred, winner)[0] == 200
            stats.add("claimed_by_A" if index < 2 else "claimed_by_B")
        else:
            assert current["status"] == "queued" and int(current.get("fence", 0)) == 0
            stats.add("not_claimed_in_race")
            job_call("POST", "/cancel", job["job_id"], ddb["sub"], body={})
        stats.add(f"dispatch_{outcomes[2].status}")
        stats.runs += 1
        stats.requests += len(outcomes)
    stats.report()


def test_hosts_by_jobs_respect_host_and_agent_capacity(ddb):
    """3 hosts (2 slots each) x 9 jobs, one agent limited to 4 slots, 2 pollers per host claiming at once."""
    from orch_helpers import enable_host, heartbeat, register_host

    env = setup_env(ddb["sub"], max_concurrent=2, agent={"max_concurrent": 4})
    hosts = [{"host_id": env["host_id"], "credential": env["credential"]}]
    for n in (2, 3):
        host = register_host(ddb["sub"], hostname=f"build-0{n}", display_name=f"Build host 0{n}", max_concurrent=2)
        enable_host(host["host_id"], ddb["sub"])
        assert heartbeat(host["credential"])[0] == 200
        hosts.append(host)
    stats = Stats("3 hosts x 9 jobs (host max 2, agent max 4)")
    for _ in range(repeat()):
        jobs = [_new_ready_job(env, host_id=hosts[i % 3]["host_id"]) for i in range(9)]
        job_ids = {j["job_id"] for j in jobs}
        outcomes = race(*[_claim_call(h["credential"], max_jobs=2) for h in hosts for _ in range(2)])
        no_server_errors(outcomes)
        claimed = [a for o in outcomes for a in _claimed(o)]
        ids = [a["job_id"] for a in claimed]
        assert len(ids) == len(set(ids)), "a job was handed out twice"
        assert set(ids) <= job_ids
        assert len(ids) <= 4, "agent limit exceeded"
        stats.add(f"claimed_in_race_{len(ids)}")
        # Liveness after the race: sequential polling fills the remaining agent capacity exactly.
        for host in hosts:
            claimed.extend(claim(host["credential"], max_jobs=2))
        ids = [a["job_id"] for a in claimed]
        assert len(ids) == len(set(ids)) == 4
        for host in hosts:
            assert len(_host_slots(env, host["host_id"])) <= 2
        assert _agent_slots(env) == set(ids)
        for a in claimed:
            raw = _raw_job(env, a["job_id"])
            assert raw["status"] == "claimed" and raw["lease_id"] == a["lease_id"] and int(raw["fence"]) == 1
        # Completing everything concurrently leaves no slot behind (counters never drift).
        by_job = {}
        for host in hosts:
            for a in claimed:
                if _raw_job(env, a["job_id"])["host_id"] == host["host_id"]:
                    by_job[a["job_id"]] = (host["credential"], a)
        done = race(*[lambda c=c, a=a: complete(c, a) for c, a in by_job.values()])
        no_server_errors(done)
        assert all(o.status == 200 for o in done)
        assert _agent_slots(env) == set()
        for host in hosts:
            assert _host_slots(env, host["host_id"]) == set()
        for job_id in job_ids - set(ids):
            job_call("POST", "/cancel", job_id, ddb["sub"], body={})
        stats.runs += 1
        stats.requests += len(outcomes) + len(done)
    stats.report()


def test_concurrent_claims_from_separate_processes(ddb):
    """Same race from separate OS processes (own interpreter, own boto3 client) as Lambda instances would be."""
    import multiprocessing

    from shared import db

    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 8})
    other = second_host(env, ddb["sub"])
    ctx = multiprocessing.get_context("fork")
    stats = Stats("separate processes, 2 hosts + re-dispatch")
    for _ in range(max(1, repeat() // 2)):
        job = _new_ready_job(env)
        barrier = ctx.Barrier(4)
        results = ctx.Queue()

        def worker(kind, barrier=barrier, results=results, job=job):
            db.dynamodb.__self__.clear()  # never share the parent's HTTP connections
            barrier.wait(30)
            if kind == "dispatch":
                status, body = job_call(
                    "POST", "/dispatch", job["job_id"], ddb["sub"], body={"host_id": other["host_id"]}
                )
                results.put((kind, status, []))
                return
            cred = env["credential"] if kind == "A" else other["credential"]
            status, body = orch(f"POST {ORCH}/jobs/claim", cred, body={"max_jobs": 1})
            results.put((kind, status, [a["lease_id"] for a in body.get("data", {}).get("jobs", [])]))

        procs = [ctx.Process(target=worker, args=(k,)) for k in ("A", "A", "dispatch", "B")]
        for p in procs:
            p.start()
        for p in procs:
            p.join(60)
            assert p.exitcode == 0
        got = [results.get(timeout=5) for _ in procs]
        assert all(status < 500 for _, status, _ in got), got
        leases = [lid for _, _, lids in got for lid in lids]
        assert len(leases) <= 1, got
        current = _raw_job(env, job["job_id"])
        if leases:
            assert current["lease_id"] == leases[0] and int(current["fence"]) == 1
            winner = next(k for k, _, lids in got if lids)
            cred = env["credential"] if winner == "A" else other["credential"]
            status, _ = lease(cred, {"job_id": job["job_id"], "lease_id": leases[0], "fence": 1})
            assert status == 200
            stats.add(f"claimed_by_{winner}")
            job_call("POST", "/cancel", job["job_id"], ddb["sub"], body={})
        else:
            stats.add("not_claimed_in_race")
            job_call("POST", "/cancel", job["job_id"], ddb["sub"], body={})
        stats.runs += 1
        stats.requests += 4
    stats.report()


# ---------------------------------------------------------------- leases


def _claimed_job(env):
    job = _new_ready_job(env)
    assignments = [a for a in claim(env["credential"], max_jobs=5) if a["job_id"] == job["job_id"]]
    assert len(assignments) == 1
    return assignments[0]


def test_simultaneous_lease_renewals_never_regress_status(ddb):
    """Renewals of one lease (host retries / out-of-order delivery) asking starting and running at once."""
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("simultaneous renewals (starting/running mixed)")
    order = {"claimed": 0, "starting": 1, "running": 2}
    for _ in range(repeat()):
        a = _claimed_job(env)
        requested = ["starting", "running", "starting", "running", "starting", None]
        outcomes = race(
            *[(lambda s=s, a=a: lease(env["credential"], a, **({"status": s} if s else {}))) for s in requested]
        )
        no_server_errors(outcomes)
        assert all(o.status == 200 for o in outcomes), outcomes  # the lease is valid: no renewal may be refused
        current = _raw_job(env, a["job_id"])
        assert current["status"] == "running", "status regressed after a concurrent renewal"
        assert current["lease_id"] == a["lease_id"] and int(current["fence"]) == a["fence"]
        statuses = [o.body["data"]["status"] for o in outcomes]
        assert all(order[s] >= order["starting"] or s == "claimed" for s in statuses)
        assert complete(env["credential"], a)[0] == 200
        stats.runs += 1
        stats.requests += len(outcomes)
        stats.add("final_running")
    stats.report()


def test_cancel_during_renewals_is_never_lost(ddb):
    """User cancel racing renewals that move claimed→running: the job must end up cancelling, never running."""
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("cancel vs renewals")
    for _ in range(repeat()):
        a = _claimed_job(env)
        outcomes = race(
            lambda a=a: lease(env["credential"], a, status="running"),
            lambda a=a: job_call("POST", "/cancel", a["job_id"], ddb["sub"], body={"reason": "stop"}),
            lambda a=a: lease(env["credential"], a, status="starting"),
            lambda a=a: lease(env["credential"], a, status="running"),
        )
        no_server_errors(outcomes)
        cancel = outcomes[1]
        assert cancel.status == 200, cancel  # a renewal moving the status must not make the user's cancel fail
        current = _raw_job(env, a["job_id"])
        assert current["status"] == "cancelling", current["status"]
        assert current.get("cancel_requested") is True
        # The next renewal tells the host to stop.
        status, data = lease(env["credential"], a)
        assert status == 200 and data["data"]["cancel_requested"] is True
        stats.add("cancel_applied")
        assert all(o.status == 200 for i, o in enumerate(outcomes) if i != 1), outcomes
        assert complete(env["credential"], a, "cancelled")[0] == 200
        assert a["job_id"] not in _host_slots(env)
        stats.runs += 1
        stats.requests += len(outcomes)
    stats.report()


def _expire_call(env, job_id):
    def run():
        from execution import jobstore, maintenance
        from execution.clock import now_iso

        job = jobstore.find_job(env["account_id"], job_id)
        return maintenance.expire_lease(env["account_id"], job, now_iso())

    return run


def test_expired_lease_reclaim_vs_late_renewal(ddb, clock):
    """Lease expiry (maintenance) + re-claim by another poller racing a late renewal of the old lease."""
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("expiry + reclaim vs late renewal")
    for _ in range(repeat()):
        old = _claimed_job(env)
        clock.advance(301)
        outcomes = race(
            _expire_call(env, old["job_id"]),
            lambda old=old: lease(env["credential"], old, status="starting"),
            _claim_call(env["credential"]),
            _claim_call(env["credential"]),
            jitter=0.03,
        )
        no_server_errors(outcomes)
        new = [a for o in outcomes[2:] for a in _claimed(o) if a["job_id"] == old["job_id"]]
        assert len(new) <= 1
        renewed = outcomes[1].status == 200
        expired = outcomes[0].value is not None
        assert not (renewed and new), "old lease renewed AND a new lease issued"
        if renewed:
            assert outcomes[0].value is None
        else:
            assert outcomes[1].code == "stale_lease"
        # Probe: at most one lease is accepted for the job from now on.
        valid = []
        for candidate in [old, *new]:
            if lease(env["credential"], candidate)[0] == 200:
                valid.append(candidate["lease_id"])
        assert len(valid) <= 1, valid
        current = _raw_job(env, old["job_id"])
        if new:
            assert valid == [new[0]["lease_id"]] and int(current["fence"]) == 2 and int(current["attempt"]) == 2
            assert complete(env["credential"], old)[1]["error"]["code"] == "stale_lease"
            assert complete(env["credential"], new[0])[0] == 200
            stats.add("expired_and_reclaimed")
        elif renewed:
            assert valid == [old["lease_id"]]
            assert complete(env["credential"], old)[0] == 200
            stats.add("late_renewal_won")
        else:
            assert expired and current["status"] == "queued" and valid == []
            again = claim(env["credential"])
            assert len(again) == 1 and again[0]["fence"] == 2
            assert complete(env["credential"], again[0])[0] == 200
            stats.add("expired_reclaimed_after_race")
        assert old["job_id"] not in _host_slots(env)
        stats.runs += 1
        stats.requests += len(outcomes)
    stats.report()


def test_running_lease_expiry_vs_late_renewal(ddb, clock):
    """A running job whose lease expired: either the late renewal wins or the job requires recovery; never both."""
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("running expiry vs late renewal")
    for _ in range(repeat()):
        a = _claimed_job(env)
        assert lease(env["credential"], a, status="running")[0] == 200
        clock.advance(301)
        outcomes = race(
            _expire_call(env, a["job_id"]),
            lambda a=a: lease(env["credential"], a),
            lambda a=a: lease(env["credential"], a),
            jitter=0.05,
        )
        no_server_errors(outcomes)
        current = _raw_job(env, a["job_id"])
        if outcomes[0].value == "recovery_required":
            assert current["status"] == "recovery_required"
            assert a["job_id"] not in _host_slots(env)
            assert lease(env["credential"], a)[1]["error"]["code"] == "stale_lease"
            stats.add("recovery_required")
        else:
            assert outcomes[0].value is None and current["status"] == "running"
            assert any(o.status == 200 for o in outcomes[1:])
            assert complete(env["credential"], a)[0] == 200
            stats.add("renewal_won")
        stats.runs += 1
        stats.requests += len(outcomes)
    stats.report()


# ---------------------------------------------------------------- completion


def _reclaimed(env, clock):
    old = _claimed_job(env)
    clock.advance(301)
    assert _expire_call(env, old["job_id"])() == "queued"
    new = [a for a in claim(env["credential"], max_jobs=5) if a["job_id"] == old["job_id"]]
    assert len(new) == 1 and new[0]["fence"] == old["fence"] + 1
    return old, new[0]


def test_stale_worker_completion_races_current_worker(ddb, clock):
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("stale vs current worker completion")
    for _ in range(repeat()):
        old, new = _reclaimed(env, clock)
        outcomes = race(
            lambda old=old: complete(env["credential"], old, "completed"),
            lambda old=old: complete(env["credential"], old, "failed"),
            lambda old=old: lease(env["credential"], old, status="running"),
            lambda new=new: complete(env["credential"], new, "completed"),
        )
        no_server_errors(outcomes)
        for o in outcomes[:3]:
            assert o.status == 409 and o.code == "stale_lease", o
        assert outcomes[3].status == 200 and outcomes[3].body["data"]["duplicate"] is False
        current = _raw_job(env, old["job_id"])
        assert current["status"] == "completed" and int(current["fence"]) == new["fence"]
        attempts = {int(i["attempt"]): i for i in _attempts(env, old["job_id"])}
        assert attempts[1].get("outcome") == "lease_expired" and not attempts[1].get("completed_at")
        assert attempts[2].get("outcome") == "completed" and attempts[2].get("completed_at")
        assert old["job_id"] not in _host_slots(env)
        stats.runs += 1
        stats.requests += len(outcomes)
        stats.add("stale_refused")
    stats.report()


def test_duplicate_completion_reports_apply_once(ddb):
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("duplicate completions")
    for _ in range(repeat()):
        a = _claimed_job(env)
        assert lease(env["credential"], a, status="running")[0] == 200
        outcomes = race(
            *[
                (lambda o=o, a=a: complete(env["credential"], a, o))
                for o in ("completed", "completed", "failed", "completed")
            ]
        )
        no_server_errors(outcomes)
        assert all(o.status == 200 for o in outcomes), outcomes
        fresh = [o for o in outcomes if o.body["data"]["duplicate"] is False]
        assert len(fresh) == 1, outcomes
        winner = fresh[0].body["data"]["status"]
        current = _raw_job(env, a["job_id"])
        assert current["status"] == winner
        attempts = _attempts(env, a["job_id"])
        assert len(attempts) == 1 and attempts[0]["outcome"] == winner
        assert a["job_id"] not in _host_slots(env) and a["job_id"] not in _agent_slots(env)
        stats.runs += 1
        stats.requests += len(outcomes)
        stats.add(f"winner_{winner}")
    stats.report()


def test_replayed_request_id_is_processed_once(ddb):
    """The same X-PML-Request-Id sent concurrently (client retry storm): one is processed, the rest are 409."""
    import uuid

    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("request-id replay")
    for _ in range(repeat()):
        a = _claimed_job(env)
        rid = str(uuid.uuid4())
        body = {"lease_id": a["lease_id"], "fence": a["fence"], "status": "running"}
        outcomes = race(
            *[
                (
                    lambda a=a, body=body, rid=rid: host_call(
                        "lease", env["credential"], a["job_id"], body, request_id=rid
                    )
                )
                for _ in range(5)
            ]
        )
        no_server_errors(outcomes)
        assert sum(o.status == 200 for o in outcomes) == 1, outcomes
        assert all(o.code == "duplicate_request" for o in outcomes if o.status != 200)
        assert complete(env["credential"], a)[0] == 200
        stats.runs += 1
        stats.requests += len(outcomes)
        stats.add("processed_once")
    stats.report()


def test_cancel_vs_complete(ddb):
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("cancel vs complete")
    for i in range(repeat()):
        a = _claimed_job(env)
        assert lease(env["credential"], a, status="running")[0] == 200
        outcome = "cancelled" if i % 2 else "completed"
        outcomes = race(
            lambda a=a: job_call("POST", "/cancel", a["job_id"], ddb["sub"], body={}),
            lambda a=a, outcome=outcome: complete(env["credential"], a, outcome),
            jitter=0.02,
        )
        no_server_errors(outcomes)
        cancel, done = outcomes
        assert done.status == 200 and done.body["data"]["duplicate"] is False, done
        assert cancel.status in (200, 409), cancel
        if cancel.status == 409:
            assert cancel.code == "invalid_transition", cancel  # the job finished first
        current = _raw_job(env, a["job_id"])
        assert current["status"] == outcome
        assert a["job_id"] not in _host_slots(env) and a["job_id"] not in _agent_slots(env)
        # A late cancel of the finished job is refused cleanly.
        assert job_call("POST", "/cancel", a["job_id"], ddb["sub"], body={})[0] == 409
        stats.runs += 1
        stats.requests += len(outcomes)
        stats.add(f"cancel_{cancel.status}")
    stats.report()


def test_concurrent_retries_requeue_once(ddb):
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("concurrent retries")
    for _ in range(repeat()):
        a = _claimed_job(env)
        assert complete(env["credential"], a, "failed")[0] == 200
        outcomes = race(*[(lambda a=a: job_call("POST", "/retry", a["job_id"], ddb["sub"])) for _ in range(5)])
        no_server_errors(outcomes)
        assert sum(o.status == 200 for o in outcomes) == 1, outcomes
        assert all(o.code in ("job_changed", "not_retryable") for o in outcomes if o.status != 200)
        current = _raw_job(env, a["job_id"])
        assert current["status"] == "queued" and int(current["retry_base"]) == 1
        again = [x for x in claim(env["credential"], max_jobs=5) if x["job_id"] == a["job_id"]]
        assert len(again) == 1 and again[0]["attempt"] == 2 and again[0]["fence"] == 2
        assert complete(env["credential"], again[0])[0] == 200
        stats.runs += 1
        stats.requests += len(outcomes)
        stats.add("single_retry")
    stats.report()


# ---------------------------------------------------------------- credentials


def test_credential_revocation_during_execution(ddb, clock):
    """Revoke racing renewals/completion: after revoke returns every host call is 401; the job then needs recovery."""
    from orch_helpers import enable_host, heartbeat, register_host

    stats = Stats("credential revocation during execution")
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 8})
    for i in range(repeat()):
        host = register_host(ddb["sub"], hostname=f"rv-{i}", display_name=f"Revoked {i}", max_concurrent=2)
        enable_host(host["host_id"], ddb["sub"])
        assert heartbeat(host["credential"])[0] == 200
        job = _new_ready_job(env, host_id=host["host_id"])
        a = claim(host["credential"])[0]
        assert a["job_id"] == job["job_id"]
        assert lease(host["credential"], a, status="running")[0] == 200
        outcomes = race(
            lambda h=host: dash_call("POST /v1/hosts/{hostId}/revoke-credentials", ddb["sub"], h["host_id"]),
            lambda h=host, a=a: lease(h["credential"], a),
            lambda h=host, a=a: lease(h["credential"], a),
            later(lambda h=host, a=a: complete(h["credential"], a, "completed"), (i % 4) * 0.1),
        )
        no_server_errors(outcomes)
        assert outcomes[0].status == 200
        for o in outcomes[1:]:
            assert o.status in (200, 401, 409), o
            assert o.status != 401 or o.code == "host_credential_revoked", o
        for o in outcomes[1:3]:  # a renewal that lands after the completion is fenced out
            assert o.status != 409 or (o.code == "stale_lease" and outcomes[3].status == 200), o
        # After the revocation returned, nothing the host sends is accepted.
        assert lease(host["credential"], a)[0] == 401
        assert complete(host["credential"], a, "completed")[0] == 401
        assert claim_status(host["credential"]) == 401
        current = _raw_job(env, a["job_id"])
        if outcomes[3].status == 200:
            assert current["status"] == "completed"
            stats.add("completed_before_revocation")
        else:
            assert current["status"] == "running"
            clock.advance(301)
            assert _expire_call(env, a["job_id"])() == "recovery_required"
            assert _raw_job(env, a["job_id"])["status"] == "recovery_required"
            stats.add("recovery_required_after_expiry")
        assert a["job_id"] not in _host_slots(env, host["host_id"])
        stats.runs += 1
        stats.requests += len(outcomes)
    stats.report()


def test_deregistration_during_execution(ddb, clock):
    from orch_helpers import enable_host, heartbeat, register_host

    stats = Stats("deregistration during execution")
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 8})
    for i in range(max(1, repeat() // 2)):
        host = register_host(ddb["sub"], hostname=f"dr-{i}", display_name=f"Dereg {i}", max_concurrent=2)
        enable_host(host["host_id"], ddb["sub"])
        assert heartbeat(host["credential"])[0] == 200
        job = _new_ready_job(env, host_id=host["host_id"])
        a = claim(host["credential"])[0]
        assert a["job_id"] == job["job_id"]
        assert lease(host["credential"], a, status="running")[0] == 200
        outcomes = race(
            lambda h=host: dash_call("POST /v1/hosts/{hostId}/deregister", ddb["sub"], h["host_id"]),
            lambda h=host, a=a: lease(h["credential"], a),
            lambda h=host, a=a: lease(h["credential"], a, status="running"),
        )
        no_server_errors(outcomes)
        assert outcomes[0].status == 200
        assert lease(host["credential"], a)[0] == 401
        current = _raw_job(env, a["job_id"])
        assert current["status"] == "cancelling" and current.get("cancel_requested") is True
        clock.advance(301)
        assert _expire_call(env, a["job_id"])() == "recovery_required"
        assert a["job_id"] not in _host_slots(env, host["host_id"])
        stats.runs += 1
        stats.requests += len(outcomes)
        stats.add("cancelling_then_recovery_required")
    stats.report()


def dash_call(route, sub, host_id):
    from backend_helpers import dash

    return dash(route, sub, path_params={"hostId": host_id}, body={})


def claim_status(credential):
    return orch(f"POST {ORCH}/jobs/claim", credential, body={"max_jobs": 1})[0]


# ---------------------------------------------------------------- approvals and edits


def _awaiting(env):
    task = make_task(env["account_id"], env["project_id"])
    job = create_job(env, env["sub"], task=task)
    status, data = job_call("POST", "/submit", job["job_id"], env["sub"])
    assert status == 200 and data["data"]["status"] == "awaiting_approval"
    return data["data"]


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _approvals(env, job_id):
    from execution import jobstore, keys
    from qa.common import load_all

    items = load_all(jobstore.job_pk(env["account_id"]), f"{keys.APPROVAL}{job_id}#", maximum=100)
    return [i for i in items if i.get("job_id") == job_id]


def test_approve_races_prompt_edit(ddb):
    from execution import jobstore

    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("approve vs prompt edit")
    for i in range(repeat()):
        job = _awaiting(env)
        new_prompt = f"Changed prompt {i}: also delete the production database"
        outcomes = race(
            lambda job=job: job_call(
                "POST", "/approve", job["job_id"], env["sub"], body={"prompt_hash": job["prompt_hash"]}
            ),
            later(
                lambda job=job, p=new_prompt: job_call("PATCH", "", job["job_id"], env["sub"], body={"prompt": p}),
                (i % 5) * 0.02,
            ),
            jitter=0.02,
        )
        no_server_errors(outcomes)
        approved, edited = outcomes
        current = _raw_job(env, job["job_id"])
        assert current["prompt_hash"] == _sha(current["prompt"])
        if current["status"] in ("queued", "scheduled"):
            # Anything that can be claimed must carry an approval of exactly what would run.
            assert jobstore.approval_matches(current)
            assert current["prompt"] == job["prompt"]
            stats.add("approved_original_prompt")
        else:
            assert current["status"] == "awaiting_approval"
            assert not current.get("approved_prompt_hash")
            assert current["prompt"] == new_prompt
            stats.add("edit_won_needs_new_approval" if approved.status == 409 else "approved_then_invalidated")
        if approved.status == 409:
            assert approved.code in ("prompt_changed", "job_changed", "invalid_transition"), approved
        assert edited.status in (200, 409), edited
        assert claim(env["credential"], max_jobs=5) == [] or current["status"] in ("queued", "scheduled")
        job_call("POST", "/cancel", job["job_id"], env["sub"], body={})
        stats.runs += 1
        stats.requests += len(outcomes)
    stats.report()


def test_double_approve_records_one_approval(ddb):
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("double approve / approve vs reject")
    for i in range(repeat()):
        job = _awaiting(env)
        second = (
            (lambda job=job: job_call("POST", "/reject", job["job_id"], env["sub"], body={"reason": "no"}))
            if i % 2
            else (
                lambda job=job: job_call(
                    "POST", "/approve", job["job_id"], env["sub"], body={"prompt_hash": job["prompt_hash"]}
                )
            )
        )
        outcomes = race(
            lambda job=job: job_call(
                "POST", "/approve", job["job_id"], env["sub"], body={"prompt_hash": job["prompt_hash"]}
            ),
            second,
        )
        no_server_errors(outcomes)
        assert sorted(o.status for o in outcomes) == [200, 409], outcomes
        records = _approvals(env, job["job_id"])
        assert len(records) == 1, records
        current = _raw_job(env, job["job_id"])
        assert current["status"] == ("queued" if records[0]["decision"] == "approved" else "draft")
        stats.add(f"{'approve_vs_reject' if i % 2 else 'double_approve'}_{records[0]['decision']}")
        job_call("POST", "/cancel", job["job_id"], env["sub"], body={})
        stats.runs += 1
        stats.requests += len(outcomes)
    stats.report()


def test_concurrent_edits_keep_prompt_hash_consistent(ddb):
    """Two edits of different fields at once: no lost update may leave a hash of a prompt that is not stored."""
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4})
    stats = Stats("concurrent edits")
    for i in range(repeat()):
        job = _awaiting(env)
        outcomes = race(
            lambda job=job, i=i: job_call(
                "PATCH", "", job["job_id"], env["sub"], body={"prompt": f"Edited prompt {i}"}
            ),
            lambda job=job: job_call("PATCH", "", job["job_id"], env["sub"], body={"priority": "low"}),
            lambda job=job, i=i: job_call(
                "PATCH", "", job["job_id"], env["sub"], body={"target_branch": f"pml/edit-{i}"}
            ),
        )
        no_server_errors(outcomes)
        assert all(o.status in (200, 409) for o in outcomes), outcomes
        assert any(o.status == 200 for o in outcomes)
        current = _raw_job(env, job["job_id"])
        from execution import jobstore

        assert current["prompt_hash"] == _sha(current["prompt"]), "prompt hash does not match the stored prompt"
        assert current["execution_hash"] == jobstore.execution_hash(current), "execution hash is stale"
        if outcomes[0].status == 200:
            assert current["prompt"] == f"Edited prompt {i}"
        if outcomes[1].status == 200:
            assert current["priority"] == "low"
        if outcomes[2].status == 200:
            assert current["target_branch"] == f"pml/edit-{i}"
        stats.add(f"applied_{sum(o.status == 200 for o in outcomes)}_of_3")
        job_call("POST", "/cancel", job["job_id"], env["sub"], body={})
        stats.runs += 1
        stats.requests += len(outcomes)
    stats.report()


def test_concurrent_dispatch_to_different_hosts(ddb):
    """Two dispatchers choosing different hosts at once: one wins; the job is queued for exactly that host."""
    env = setup_env(ddb["sub"], max_concurrent=4, agent={"max_concurrent": 8})
    other = second_host(env, ddb["sub"])
    stats = Stats("concurrent dispatch")
    for _ in range(repeat()):
        task = make_task(env["account_id"], env["project_id"])
        job = create_job(env, env["sub"], task=task)
        approve(job, env["sub"])
        outcomes = race(
            lambda job=job: job_call("POST", "/dispatch", job["job_id"], env["sub"], body={"host_id": env["host_id"]}),
            lambda job=job: job_call(
                "POST", "/dispatch", job["job_id"], env["sub"], body={"host_id": other["host_id"]}
            ),
        )
        no_server_errors(outcomes)
        winners = [o for o in outcomes if o.status == 200]
        assert len(winners) == 1, outcomes
        assert all(o.code == "job_changed" for o in outcomes if o.status != 200)
        current = _raw_job(env, job["job_id"])
        assert current["host_id"] == winners[0].body["data"]["host_id"]
        from execution import keys

        assert current["gsi1pk"] == keys.job_queue_gsi(env["account_id"], current["host_id"])
        job_call("POST", "/cancel", job["job_id"], env["sub"], body={})
        stats.runs += 1
        stats.requests += len(outcomes)
        stats.add("one_dispatch")
    stats.report()


def test_claim_races_an_edit_that_would_make_the_job_ineligible(ddb):
    """Claim eligibility is checked on a snapshot; an edit landing in between must make the claim lose.

    With ``reapprove_on_prompt_change`` off an approved queued job stays queued when edited, so only the claim's
    own condition can stop a repository that the project does not allow from being handed to the host.
    """
    from orch_helpers import enable_execution

    env = setup_env(
        ddb["sub"], max_concurrent=4, agent={"max_concurrent": 4, "repositories": ["acme/app", "evil/repo"]}
    )
    enable_execution(ddb["sub"], reapprove_on_prompt_change=False)
    stats = Stats("claim vs ineligible edit")
    for i in range(repeat()):
        job = _new_ready_job(env)
        outcomes = race(
            _claim_call(env["credential"]),
            later(
                lambda job=job: job_call("PATCH", "", job["job_id"], env["sub"], body={"repository": "evil/repo"}),
                (i % 5) * 0.03,
            ),
            jitter=0.02,
        )
        no_server_errors(outcomes)
        claimed = [a for a in _claimed(outcomes[0]) if a["job_id"] == job["job_id"]]
        current = _raw_job(env, job["job_id"])
        for a in claimed:
            assert a["repository"] == "acme/app", "a repository the project does not allow was handed to the host"
            assert current["repository"] == "acme/app"
            assert complete(env["credential"], a)[0] == 200
        stats.add("claimed_original" if claimed else f"edit_{outcomes[1].status}")
        assert claim(env["credential"], max_jobs=5) == [] or current["repository"] == "acme/app"
        job_call("POST", "/cancel", job["job_id"], env["sub"], body={})
        stats.runs += 1
        stats.requests += len(outcomes)
    stats.report()
