"""v0.5.1 runtime safety: disconnected-host watchdog, local cancellation, lease loss, revocation, resource limits,
process-tree termination and the no-root rule (no bypass of any kind)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

import pytest

from fake_api import make_job
from pml_orchestrator import safety
from pml_orchestrator.api import OrchestratorClient
from pml_orchestrator.config import ConfigError, parse_config
from pml_orchestrator.executor import CommandSpec, Execution, build_env, write_prompt_file
from pml_orchestrator.providers.simulated import SimulatedAdapter
from pml_orchestrator.resources import (
    ENFORCED,
    NOT_CONFIGURED,
    UNAVAILABLE,
    UNSUPPORTED,
    detect_enforcement,
)
from pml_orchestrator.runner import JobRejected, JobRunner, validate_assignment
from pml_orchestrator.service import Orchestrator, local_execution_state
from pml_orchestrator.state import process_alive
from pmlo_helpers import config_dict

nonroot = pytest.mark.usefixtures("requires_non_root")


def wait_for(cond, timeout=20.0, interval=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(interval)
    raise AssertionError("condition not met in time")


def _cfg(tmp_path, **overrides):
    """A parsed configuration without repositories (execution off) for configuration-only checks."""
    data = config_dict(tmp_path, "https://api.example.com", **overrides)
    data["execution"]["enabled"] = False
    return parse_config(data)


def _no_scope():
    return False, "test: no systemd user manager"


@pytest.fixture
def orch_for(fake_api, state):
    made: list[Orchestrator] = []

    def _make(cfg, *, credential=None, timeout=15.0, enforcement=None) -> Orchestrator:
        client = OrchestratorClient(
            fake_api.url,
            credential or fake_api.add_host(),
            use_env_proxy=False,
            sleep=lambda s: None,
            timeout=timeout,
        )
        orch = Orchestrator(
            cfg,
            client,
            state,
            conflict_detector=lambda pids: [],
            provider_status_fn=lambda c: [],
            event_flush_interval=0.2,
            enforcement=enforcement or detect_enforcement(cfg, scope_probe=_no_scope),
        )
        made.append(orch)
        return orch

    yield _make
    fake_api.go_online()
    for orch in made:
        orch.shutdown(timeout=10)


def _start_slow(fake_api, orch, **job_kw):
    rec = fake_api.enqueue(make_job(command_template="simulated_slow", **job_kw))
    runners = orch.maybe_claim()
    assert len(runners) == 1
    wait_for(lambda: rec["status"] == "running" and any("working" in e["message"] for e in rec["events"]))
    return runners[0], rec


# ---------------------------------------------------------------- configuration


def test_watchdog_and_resources_configuration(tmp_path):
    cfg = _cfg(tmp_path)
    assert cfg.watchdog.max_offline_seconds == 300 and cfg.watchdog.connectivity_timeout_seconds == 60
    assert cfg.resources.isolation == "auto" and cfg.resources.required == []
    assert cfg.resources.min_free_disk_mb == 256 and cfg.resources.max_log_bytes == 20 * 1024 * 1024
    custom = _cfg(
        tmp_path,
        watchdog={"max_offline_seconds": 120, "connectivity_timeout_seconds": 30},
        resources={"isolation": "rlimit", "memory_max_mb": 2048, "required": ["memory", "max_duration"]},
    )
    assert custom.watchdog.max_offline_seconds == 120 and custom.resources.required == ["memory", "max_duration"]
    for bad in (
        {"watchdog": {"max_offline_seconds": 7200}},
        {"watchdog": {"connectivity_timeout_seconds": 200, "max_offline_seconds": 100}},
        {"resources": {"isolation": "docker"}},
        {"resources": {"required": ["gpu"]}},
        {"resources": {"max_log_bytes": 10}},
        {"resources": {"unknown": 1}},
    ):
        with pytest.raises(ConfigError):
            _cfg(tmp_path, **bad)


def test_offline_bound_comes_from_the_assignment_and_local_config_can_only_lower_it(make_config, git_repo):
    cfg = make_config(repo=git_repo, watchdog={"max_offline_seconds": 200})
    job = make_job()
    assert validate_assignment(job, cfg)["max_offline_seconds"] == 200  # default 300, lowered locally
    job["limits"]["max_offline_seconds"] = 90
    assert validate_assignment(job, cfg)["max_offline_seconds"] == 90  # the website's lower bound applies
    job["limits"]["max_offline_seconds"] = 3000
    assert validate_assignment(job, cfg)["max_offline_seconds"] == 200  # never raised by the website
    for bad in (0, -5, "300", True):
        job["limits"]["max_offline_seconds"] = bad
        with pytest.raises(JobRejected):
            validate_assignment(job, cfg)
    job["limits"].update(max_offline_seconds=60, max_tokens=0)
    with pytest.raises(JobRejected):
        validate_assignment(job, cfg)
    job["limits"].update(max_tokens=1000, max_cost_usd=2.5)
    limits = validate_assignment(job, cfg)
    assert limits["max_tokens"] == 1000 and limits["max_cost_usd"] == 2.5


def test_job_expiry_is_enforced_locally(make_config, git_repo):
    cfg = make_config(repo=git_repo)
    past = (datetime.now(UTC) - timedelta(seconds=5)).isoformat()
    with pytest.raises(JobRejected, match="expired"):
        validate_assignment(make_job(expires_at=past), cfg)
    soon = (datetime.now(UTC) + timedelta(seconds=10)).isoformat()
    assert validate_assignment(make_job(expires_at=soon), cfg)["max_duration_seconds"] <= 10
    with pytest.raises(JobRejected):
        validate_assignment(make_job(expires_at="tomorrow"), cfg)


# ---------------------------------------------------------------- resource detection


def _res_config(tmp_path, **resources):
    return _cfg(tmp_path, resources=resources)


def test_detect_rlimit_enforcement_without_systemd(tmp_path):
    cfg = _res_config(tmp_path, memory_max_mb=1024, max_processes=256, cpu_time_seconds=600, max_artifact_bytes=1 << 30)
    enf = detect_enforcement(cfg, platform="linux", scope_probe=_no_scope)
    assert enf.isolation == "rlimit"
    assert enf.status == {
        "max_concurrent_jobs": ENFORCED,
        "cpu": ENFORCED,
        "memory": ENFORCED,
        "process_count": ENFORCED,
        "min_disk_free": ENFORCED,
        "max_duration": ENFORCED,
        "max_log_bytes": ENFORCED,
        "max_artifact_bytes": ENFORCED,
    }
    assert "RLIMIT_AS" in enf.mechanisms["memory"] and enf.scope_properties == []
    assert enf.wrap_argv(["/bin/agent"], "u") == ["/bin/agent"]
    assert enf.facts() == {"resource_enforcement": enf.status, "isolation": "rlimit"}


def test_detect_reports_unavailable_unsupported_and_not_configured(tmp_path):
    quota_only = _res_config(tmp_path, cpu_quota_percent=200)
    enf = detect_enforcement(quota_only, platform="linux", scope_probe=_no_scope)
    assert enf.status["cpu"] == UNAVAILABLE and enf.status["memory"] == NOT_CONFIGURED
    windows = detect_enforcement(_res_config(tmp_path, memory_max_mb=512), platform="windows")
    assert windows.status["memory"] == UNSUPPORTED and windows.isolation == "none"
    opted_out = detect_enforcement(_res_config(tmp_path, isolation="none", memory_max_mb=512), platform="linux")
    assert opted_out.status["memory"] == UNAVAILABLE and opted_out.isolation == "none"
    cgroups_only = detect_enforcement(
        _res_config(tmp_path, isolation="systemd_scope", max_processes=64), platform="linux", scope_probe=_no_scope
    )
    assert cgroups_only.status["process_count"] == UNAVAILABLE  # no silent fallback when cgroups were asked for


def test_detect_systemd_scope_uses_only_delegated_controllers(tmp_path):
    cfg = _res_config(tmp_path, memory_max_mb=2048, cpu_quota_percent=150, max_processes=128)
    enf = detect_enforcement(cfg, platform="linux", scope_probe=lambda: (True, "ok"), controllers={"memory", "pids"})
    assert enf.isolation == "systemd_scope"
    assert enf.status["memory"] == ENFORCED and enf.mechanisms["memory"] == "systemd MemoryMax"
    assert enf.status["process_count"] == ENFORCED and enf.status["cpu"] == UNAVAILABLE  # cpu not delegated
    argv = enf.wrap_argv(["/usr/bin/agent", "--x"], "pml-job-1", runtime_max_seconds=3660)
    assert argv[:6] == ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--unit=pml-job-1"]
    assert "MemoryMax=2048M" in argv and "TasksMax=128" in argv and "CPUQuota=150%" not in argv
    assert "RuntimeMaxSec=3660" in argv  # systemd stops the scope even if the Orchestrator itself dies
    sep = argv.index("--")
    assert argv[sep + 2 : sep + 6] == ["-u", "XDG_RUNTIME_DIR", "-u", "DBUS_SESSION_BUS_ADDRESS"]
    assert argv[-2:] == ["/usr/bin/agent", "--x"]


@nonroot
def test_required_limits_that_cannot_be_enforced_block_execution(make_config, fake_api, git_repo, orch_for):
    cfg = make_config(fake_api.url, git_repo, resources={"cpu_quota_percent": 100, "required": ["cpu", "memory"]})
    enf = detect_enforcement(cfg, platform="linux", scope_probe=_no_scope)
    assert enf.unenforceable_required() == ["cpu", "memory"]
    enabled, reason = local_execution_state(cfg, enf)
    assert not enabled and "cpu, memory" in reason
    orch = orch_for(cfg, enforcement=enf)
    fake_api.enqueue(make_job())
    claims = fake_api.claims
    assert orch.maybe_claim() == [] and fake_api.claims == claims
    orch.heartbeat()
    hb = fake_api.heartbeats[-1]
    assert hb["local_execution_enabled"] is False
    assert hb["resource_enforcement"]["cpu"] == UNAVAILABLE and hb["isolation"] == "none"


def test_runner_refuses_when_required_limits_or_disk_are_missing(make_config, fake_api, git_repo, state):
    cfg = make_config(fake_api.url, git_repo, resources={"required": ["memory"], "min_free_disk_mb": 1 << 29})
    job = make_job(attempt=1, fence=1, lease_id="lse_check")
    runner = JobRunner(
        job,
        config=cfg,
        client=OrchestratorClient(fake_api.url, fake_api.add_host(), use_env_proxy=False),
        state=state,
        worktrees=None,  # type: ignore[arg-type]
        enforcement=detect_enforcement(cfg, platform="linux", scope_probe=_no_scope),
    )
    with pytest.raises(JobRejected, match="memory"):
        runner._check_resources()
    runner.enforcement = detect_enforcement(
        make_config(fake_api.url, git_repo), platform="linux", scope_probe=_no_scope
    )
    with pytest.raises(JobRejected, match="free disk space"):
        runner._check_resources()


@nonroot
def test_claims_stop_when_disk_is_below_minimum(make_config, fake_api, git_repo, orch_for):
    orch = orch_for(make_config(fake_api.url, git_repo, resources={"min_free_disk_mb": 1 << 29}))
    ok, reason = orch.can_claim()
    assert not ok and "free disk space" in reason


# ---------------------------------------------------------------- root: refused, no bypass


def test_execution_refuses_root_with_no_override(monkeypatch, tmp_path, make_config, fake_api, git_repo, state):
    monkeypatch.setattr(safety, "effective_uid", lambda: 0)
    ex = Execution(
        CommandSpec([sys.executable, "-c", "print(1)"]),
        cwd=str(tmp_path),
        env=build_env([], [], {"PATH": "/usr/bin:/bin"}),
        prompt_path=write_prompt_file(tmp_path / "p", "x"),
        max_duration_seconds=5,
        max_output_bytes=1000,
        on_output=lambda s, t: None,
    )
    with pytest.raises(safety.SafetyError, match="root"):
        ex.start()
    assert ex.proc is None
    # The runner refuses before anything is prepared and reports a failure without side effects.
    rec = fake_api.enqueue(make_job())
    rec.update(status="claimed", fence=1, attempt=1, lease_id="lse_root")
    job = {**rec["job"], "attempt": 1, "fence": 1, "lease_id": "lse_root"}
    state.insert_job(job)
    cfg = make_config(fake_api.url, git_repo)
    client = OrchestratorClient(fake_api.url, fake_api.add_host(), use_env_proxy=False, sleep=lambda s: None)
    runner = JobRunner(job, config=cfg, client=client, state=state, worktrees=None)  # type: ignore[arg-type]
    runner.run()
    body = rec["completions"][-1]
    assert body["outcome"] == "failed" and body["side_effects_possible"] is False and "root" in body["summary"]
    assert not hasattr(safety, "allow_root") and "allow_root" not in safety.refuse_root_execution.__doc__


# ---------------------------------------------------------------- process tree & limits (real processes)

TREE_CODE = r"""
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", '''
import subprocess, sys, time
g = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], start_new_session=True)
print("grandchild", g.pid, flush=True)
time.sleep(120)
'''], stdout=sys.stdout)
print("child", child.pid, flush=True)
time.sleep(120)
"""


def _execution(tmp_path, code, **kw):
    events: list[tuple[str, str]] = []
    ex = Execution(
        CommandSpec([sys.executable, "-c", code]),
        cwd=str(tmp_path),
        env=build_env([], [], {"PATH": "/usr/bin:/bin"}),
        prompt_path=write_prompt_file(tmp_path / "prompts", "hello"),
        max_duration_seconds=kw.pop("max_duration_seconds", 60),
        max_output_bytes=1_000_000,
        on_output=lambda s, t: events.append((s, t)),
        grace_seconds=1,
        **kw,
    )
    return ex, events


def _pids(events, label):
    return [int(t.split()[1]) for _, t in events if t.startswith(label + " ")]


@nonroot
def test_cancellation_terminates_the_whole_tree_even_after_setsid(tmp_path):
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        ex, events = _execution(tmp_path, TREE_CODE)
        ex.start()
        wait_for(lambda: _pids(events, "grandchild") and _pids(events, "child"))
        ex.track_tree(force=True)
        ex.cancel()
        result = ex.wait()
        assert result.outcome == "cancelled"
        for pid in (ex.pid, *_pids(events, "child"), *_pids(events, "grandchild")):
            wait_for(lambda pid=pid: not process_alive(pid, None), timeout=5)
        # A process the Orchestrator did not start is never touched.
        assert bystander.poll() is None
    finally:
        bystander.kill()
        bystander.wait()


@nonroot
def test_leftover_descendants_are_stopped_when_the_agent_exits(tmp_path):
    code = r"""
import subprocess, sys
g = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print("grandchild", g.pid, flush=True)
"""
    ex, events = _execution(tmp_path, code)
    ex.start()
    result = ex.wait()
    assert result.outcome == "completed"
    (pid,) = _pids(events, "grandchild")
    wait_for(lambda: not process_alive(pid, None), timeout=5)


@nonroot
def test_rlimits_apply_to_the_child_only(tmp_path):
    import resource

    cfg = _res_config(tmp_path, max_artifact_bytes=1 << 20, cpu_time_seconds=300, memory_max_mb=4096)
    enf = detect_enforcement(cfg, platform="linux", scope_probe=_no_scope)
    code = (
        "import resource as r; print('limits', r.getrlimit(r.RLIMIT_FSIZE)[0], r.getrlimit(r.RLIMIT_CPU)[0],"
        " r.getrlimit(r.RLIMIT_AS)[0])\n"
        "open('big.bin','wb').write(b'x' * (2 << 20))"
    )
    before = resource.getrlimit(resource.RLIMIT_FSIZE)
    ex, events = _execution(tmp_path, code, enforcement=enf)
    ex.start()
    result = ex.wait()
    line = next(t for _, t in events if t.startswith("limits"))
    assert line.split()[1:] == [str(1 << 20), "300", str(4096 * 1024 * 1024)]
    assert result.outcome != "completed"  # writing a 2 MiB file over a 1 MiB limit fails
    assert os.path.getsize(tmp_path / "big.bin") <= 1 << 20
    assert resource.getrlimit(resource.RLIMIT_FSIZE) == before  # the Orchestrator itself is not limited


@nonroot
def test_local_log_is_bounded(tmp_path):
    log = tmp_path / "logs" / "job.log"
    ex, _ = _execution(tmp_path, "for i in range(5000): print('x' * 100)", log_path=str(log), max_log_bytes=65536)
    ex.start()
    assert ex.wait().outcome == "completed"
    assert log.stat().st_size <= 65536 + 200
    assert "local log limit" in log.read_text()


@nonroot
def test_time_limit_stops_the_tree(tmp_path):
    ex, events = _execution(tmp_path, TREE_CODE, max_duration_seconds=2)
    ex.start()
    result = ex.wait()
    assert result.outcome == "timed_out"
    for pid in _pids(events, "grandchild"):
        wait_for(lambda pid=pid: not process_alive(pid, None), timeout=5)


# ---------------------------------------------------------------- watchdog: disconnected host


@nonroot
def test_network_outage_stops_the_job_locally_and_reports_after_reconnect(
    fake_api, make_config, git_repo, orch_for, state
):
    cfg = make_config(
        fake_api.url,
        git_repo,
        watchdog={"max_offline_seconds": 2, "connectivity_timeout_seconds": 1, "check_interval_seconds": 0.2},
    )
    orch = orch_for(cfg, timeout=0.5)
    runner, rec = _start_slow(fake_api, orch, lease_seconds=60)
    job_id = rec["job"]["job_id"]
    pid = state.get_job(job_id, 1).pid
    assert runner.renew_interval() <= 1.0  # renewals are frequent enough for the offline bound

    fake_api.go_offline()  # the API stops answering: requests hang until the client times out
    runner.join(timeout=30)
    assert not runner.is_alive()
    assert not process_alive(pid, None)  # agent stopped locally, without any word from the website
    local = state.get_job(job_id, 1)
    assert local.status == "reporting" and local.outcome == "interrupted" and local.side_effects_possible
    assert "no successful contact" in local.completion["summary"]
    assert rec["completions"] == []  # nothing reached the website yet
    assert orch.can_claim() == (False, "unreported job results are pending")

    fake_api.go_online()  # reconnect: the recorded result is reported, never re-run
    orch.flush_pending_completions()
    assert rec["completions"][-1]["outcome"] == "interrupted"
    assert rec["completions"][-1]["side_effects_possible"] is True
    assert rec["status"] == "recovery_required"
    assert state.get_job(job_id, 1).status == "reported"
    assert orch.can_claim() == (True, "ok")
    assert fake_api.claims == 1  # never retried automatically


@nonroot
def test_watchdog_check_is_independent_of_a_hanging_renewal(fake_api, make_config, git_repo, orch_for, state):
    cfg = make_config(
        fake_api.url,
        git_repo,
        watchdog={"max_offline_seconds": 30, "connectivity_timeout_seconds": 5, "check_interval_seconds": 60},
    )
    orch = orch_for(cfg)
    runner, rec = _start_slow(fake_api, orch, lease_seconds=600)
    now = time.monotonic()
    assert runner.watchdog_check(now) is None
    assert runner.watchdog_check(now + 8) is None and runner.offline is True
    wait_for(lambda: any("no contact with the website" in e["message"] for e in rec["events"]))
    assert runner.watchdog_check(now + 40) == "offline"
    runner.join(timeout=30)
    assert rec["completions"][-1]["outcome"] == "interrupted"
    assert rec["status"] == "recovery_required"


@nonroot
def test_lease_renewal_failures_stop_the_job_and_report_interrupted(fake_api, make_config, git_repo, orch_for, state):
    orch = orch_for(make_config(fake_api.url, git_repo))
    runner, rec = _start_slow(fake_api, orch, lease_seconds=3)
    fake_api.fail_routes["lease"] = [503] * 500  # renewals fail; everything else still works
    runner.join(timeout=30)
    assert not runner.is_alive()
    body = rec["completions"][-1]
    assert body["outcome"] == "interrupted" and body["side_effects_possible"] is True
    assert "lease could not be renewed" in body["summary"]
    assert rec["status"] == "recovery_required"


@nonroot
def test_stale_lease_is_never_reported(fake_api, make_config, git_repo, orch_for, state):
    orch = orch_for(make_config(fake_api.url, git_repo))
    runner, rec = _start_slow(fake_api, orch)
    fake_api.stale_jobs.add(rec["job"]["job_id"])
    runner.join(timeout=30)
    assert rec["completions"] == [] and state.get_job(rec["job"]["job_id"], 1).status == "abandoned"


@nonroot
def test_lease_cancel_true_with_reason_cancels_the_job(fake_api, make_config, git_repo, orch_for, state):
    orch = orch_for(make_config(fake_api.url, git_repo))
    runner, rec = _start_slow(fake_api, orch)
    pid = state.get_job(rec["job"]["job_id"], 1).pid
    fake_api.lease_cancel[rec["job"]["job_id"]] = "budget_exhausted"
    runner.join(timeout=30)
    body = rec["completions"][-1]
    assert body["outcome"] == "cancelled" and body["side_effects_possible"] is True
    assert "budget_exhausted" in body["summary"]
    assert not process_alive(pid, None)


@nonroot
def test_emergency_stop_mid_run(fake_api, make_config, git_repo, orch_for, state):
    orch = orch_for(make_config(fake_api.url, git_repo))
    runner, rec = _start_slow(fake_api, orch)
    pid = state.get_job(rec["job"]["job_id"], 1).pid
    fake_api.emergency_stop = True
    orch.heartbeat()
    runner.join(timeout=30)
    assert rec["completions"][-1]["outcome"] == "cancelled" and not process_alive(pid, None)
    assert orch.can_claim() == (False, "emergency stop is active")


@nonroot
def test_credential_revocation_mid_run_stops_the_job(fake_api, make_config, git_repo, orch_for, state):
    credential = fake_api.add_host()
    orch = orch_for(make_config(fake_api.url, git_repo), credential=credential)
    runner, rec = _start_slow(fake_api, orch, lease_seconds=60)
    job_id = rec["job"]["job_id"]
    pid = state.get_job(job_id, 1).pid
    fake_api.revoke(credential)
    orch.heartbeat()  # 401: every managed job is stopped, claims stop
    runner.join(timeout=30)
    assert not runner.is_alive() and not process_alive(pid, None)
    local = state.get_job(job_id, 1)
    assert local.outcome == "interrupted" and local.side_effects_possible
    assert local.status == "abandoned"  # the website no longer accepts this host's reports
    assert orch.can_claim()[0] is False


@nonroot
def test_provider_reported_tokens_enforce_max_tokens(fake_api, make_config, git_repo, orch_for, state, monkeypatch):
    def parse_event(self, line):  # the provider parse hook (cumulative provider-reported usage)
        if line.startswith("working... step"):
            return {"kind": "usage", "usage": {"total_tokens": 100 * int(line.rsplit(" ", 1)[1])}}
        return {"kind": "progress", "message": line}

    monkeypatch.setattr(SimulatedAdapter, "parse_event", parse_event, raising=False)
    orch = orch_for(make_config(fake_api.url, git_repo))
    rec = fake_api.enqueue(
        make_job(
            command_template="simulated_slow",
            limits={"max_duration_seconds": 60, "max_output_bytes": 1_000_000, "max_tokens": 1000},
        )
    )
    (runner,) = orch.maybe_claim()
    runner.join(timeout=30)
    body = rec["completions"][-1]
    assert body["outcome"] == "cancelled" and "token limit reached locally" in body["summary"]
    assert body["usage"]["provider_reported"]["total_tokens"] >= 1000
    reports = rec.get("usage_reports") or []
    assert reports and all("elapsed_seconds" in r for r in reports)


def test_lease_usage_falls_back_when_the_server_rejects_it(fake_api, monkeypatch):
    client = OrchestratorClient(fake_api.url, fake_api.add_host(), use_env_proxy=False, sleep=lambda s: None)
    rec = fake_api.enqueue(make_job())
    rec.update(status="running", fence=1, attempt=1, lease_id="lse_usage")
    monkeypatch.setattr("fake_api.LEASE_FIELDS", {"lease_id", "fence", "status", "stage"})  # an older server
    resp = client.renew_lease(rec["job"]["job_id"], "lse_usage", 1, usage={"elapsed_seconds": 1.0})
    assert resp["status"] == "running" and client.lease_usage_supported is False


@pytest.mark.parametrize(
    "reason",
    [
        "budget_exhausted",
        "time_limit",
        "emergency_stop",
        "execution_stopped",
        "cancel_requested",
        "future_reason",
        None,
    ],
)
def test_every_lease_cancel_reason_cancels(reason, make_config, git_repo, state):
    class StubClient:
        def renew_lease(self, *args, **kwargs):
            return {"cancel": True, "cancel_reason": reason, "status": "cancelling"}

    job = make_job(attempt=1, fence=1, lease_id="lse_reason")
    runner = JobRunner(job, config=make_config(repo=git_repo), client=StubClient(), state=state, worktrees=None)  # type: ignore[arg-type]
    runner._renew()
    assert runner._cancel_reason is not None and runner._cancel_reason.startswith("cancelled by the website")
    if reason:
        assert reason in runner._cancel_reason


def test_heartbeat_falls_back_to_v050_facts_for_an_old_server(fake_api, make_config, git_repo, orch_for, monkeypatch):
    import fake_api as fake_module

    monkeypatch.setattr(
        fake_module, "HEARTBEAT_FIELDS", fake_module.HEARTBEAT_FIELDS - {"resource_enforcement", "isolation"}
    )
    orch = orch_for(make_config(fake_api.url, git_repo))
    orch.provider_status_fn = lambda c: []
    assert orch.heartbeat() is not None and orch.legacy_facts is True
    assert "resource_enforcement" not in fake_api.heartbeats[-1]
    assert orch.heartbeat() is not None  # stays on the v0.5.0 shape
    from pml_orchestrator.service import strip_v051_facts

    stripped = strip_v051_facts({"isolation": "none", "providers": [{"provider": "codex", "capabilities": {"x": 1}}]})
    assert stripped == {"providers": [{"provider": "codex"}]}
