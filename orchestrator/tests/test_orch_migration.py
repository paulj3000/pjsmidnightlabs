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
