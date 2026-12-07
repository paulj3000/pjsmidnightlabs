from __future__ import annotations

import getpass
import os

from pml_orchestrator import migration
from pml_orchestrator.config import parse_config
from pml_orchestrator.migration import MonitoringForwarder, describe_mode, detect_conflicts
from pml_orchestrator.resources import ResourceSampler, host_facts


def test_detect_conflicts_is_read_only(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(argv):
        calls.append(argv)
        if argv[0] == "tmux":
            return "dev\nmy session; rm -rf /\n"
        return "  101 claude\n  102 bash\n  103 codex\n  104 claude\n"

    monkeypatch.setattr(migration, "_run", fake_run)
    conflicts = detect_conflicts({104})
    assert [c["kind"] for c in conflicts] == ["tmux_session", "tmux_session", "process", "process"]
    assert "rm -rf" not in conflicts[1]["description"]
    assert all(c["description"] for c in conflicts) and "104" not in str(conflicts)
    assert calls == [["tmux", "list-sessions", "-F", "#{session_name}"], ["ps", "-eo", "pid=,comm="]]


def test_modes_and_forwarder():
    base = {"api_url": "https://x.example.com"}
    assert "never" not in describe_mode(parse_config(base)) and "no jobs" in describe_mode(parse_config(base))
    hybrid = parse_config({**base, "operation_mode": "hybrid"})
    assert hybrid.claims_allowed_by_mode is False
    managed = parse_config({**base, "operation_mode": "managed"})
    assert managed.claims_allowed_by_mode is True

    class Reporter:
        def __init__(self):
            self.sent = []

        def heartbeat(self, agent, **kw):
            self.sent.append((agent, kw))

    reporter = Reporter()
    fwd = MonitoringForwarder(parse_config(base), reporter=reporter)
    assert fwd.forward([{"kind": "tmux_session", "description": "tmux session 'dev'"}]) == 1
    assert reporter.sent[0][0].startswith("host-tmux_session") and reporter.sent[0][1]["status"] == "working"
    assert MonitoringForwarder(parse_config(base)).forward([{"kind": "process", "description": "x"}]) == 0


def test_host_facts_contain_no_personal_data(tmp_path):
    facts = host_facts(disk_path=str(tmp_path))
    sample = ResourceSampler(str(tmp_path)).sample()
    text = str(facts) + str(sample)
    assert set(facts) >= {"hostname", "os", "os_version", "architecture", "cpu_count", "memory_mb", "disk_total_mb"}
    assert facts["os"] in ("linux", "wsl", "macos", "windows")
    assert str(tmp_path) not in text and os.environ.get("HOME", "/nonexistent") not in text
    user = getpass.getuser()
    assert f"'{user}'" not in text or user == facts["hostname"]
    assert 0 <= sample["memory_percent"] <= 100 and 0 <= sample["disk_percent"] <= 100


def test_forwarder_adds_structured_context_only_when_the_sdk_supports_it():
    base = parse_config({"api_url": "https://x.example.com"})

    class Reporter:
        def __init__(self):
            self.sent = []

        def heartbeat(self, agent, **kw):
            self.sent.append((agent, kw))

    host_id = "hst_" + "0" * 26
    process = {"kind": "process", "description": "claude process (pid 9) not started by the Orchestrator"}
    new_sdk = Reporter()
    fwd = MonitoringForwarder(base, reporter=new_sdk, host_id=host_id, context_supported=True)
    assert fwd.forward([{**process, "command": "claude"}, {"kind": "tmux_session", "description": "t"}]) == 2
    assert new_sdk.sent[0][1]["context"] == {"host_id": host_id, "provider": "claude_code"}
    assert new_sdk.sent[1][1]["context"] == {"host_id": host_id}
    # SDK 2.0: exactly the previous call (no context keyword at all).
    old_sdk = Reporter()
    MonitoringForwarder(base, reporter=old_sdk, host_id=host_id, context_supported=False).forward([process])
    assert "context" not in old_sdk.sent[0][1] and old_sdk.sent[0][1]["status"] == "working"
    # An unexpected host id format is never forwarded.
    odd = Reporter()
    MonitoringForwarder(base, reporter=odd, host_id="../etc", context_supported=True).forward([process])
    assert "context" not in odd.sent[0][1]


def test_forwarder_with_the_real_sdk_sends_context(monkeypatch):
    import pjsmidnightlabs

    base = parse_config({"api_url": "https://x.example.com"})
    sent = []
    reporter = pjsmidnightlabs.Reporter(api_url="https://pml.example.com/v1/report", api_key="pml_live_x")
    monkeypatch.setattr(reporter, "_deliver", lambda body, key, url=None: sent.append(body))
    fwd = MonitoringForwarder(base, reporter=reporter, host_id="hst_" + "1" * 26)
    assert fwd.context_supported is True
    fwd.forward([{"kind": "process", "description": "codex process", "command": "codex"}])
    assert '"context": {"host_id": "hst_11111111111111111111111111", "provider": "codex"}' in sent[0]


def test_other_orchestrator_processes_reports_basename_only(tmp_path):
    procs = {
        "10": [b"/usr/bin/python3", b"/home/me/old/agent_orchestrator.py", b"--token=SECRET"],
        "11": [b"/usr/bin/python3", b"-m", b"pml_orchestrator", b"start"],
        "12": [b"/usr/bin/bash", b"orchestrator.sh"],
        "13": [b"python3.12", b"/opt/x/run.py"],
        "14": [b"python3", b"/x/pml-orchestrator/bin/orchestrate.py"],
        "self": [b"python3", b"orchestrator.py"],
    }
    for pid, argv in procs.items():
        (tmp_path / pid).mkdir()
        (tmp_path / pid / "cmdline").write_bytes(b"\0".join(argv) + b"\0")
    found = migration.other_orchestrator_processes(str(tmp_path), own_pid=99)
    assert found == [{"pid": 10, "script": "agent_orchestrator.py"}]
    assert "SECRET" not in str(found) and "/home/me" not in str(found)


def test_migration_plan_lists_manual_worktrees_read_only(git_repo, make_config, monkeypatch, tmp_path):
    from pmlo_helpers import run_git

    manual = tmp_path / "work" / "manual-wt"
    run_git("worktree", "add", "-q", "-b", "manual-branch", str(manual), cwd=git_repo["path"])
    owned = tmp_path / "work" / "worktrees" / "app" / "job"
    run_git("worktree", "add", "-q", "-b", "pml/job", str(owned), cwd=git_repo["path"])
    cfg = make_config(repo=git_repo)
    monkeypatch.setattr(migration, "_run", lambda argv: "dev\n" if argv[0] == "tmux" else "  7 claude\n")
    monkeypatch.setattr(migration, "other_orchestrator_processes", lambda: [{"pid": 5, "script": "old.py"}])
    before = run_git("worktree", "list", "--porcelain", cwd=git_repo["path"])
    plan = migration.migration_plan(cfg, {str(owned)})
    assert plan["manual_worktrees"] == [{"repository_ref": "app", "path": str(manual), "branch": "manual-branch"}]
    assert plan["tmux_sessions"] == ["dev"] and plan["agent_processes"] == [{"pid": 7, "command": "claude"}]
    assert plan["recommended_mode"] == "monitoring" and plan["modifies_anything"] is False
    assert run_git("worktree", "list", "--porcelain", cwd=git_repo["path"]) == before
    assert manual.exists() and owned.exists()
