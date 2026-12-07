from __future__ import annotations

import json
import os

import pytest

from fake_api import make_job
from pml_orchestrator import cli
from pml_orchestrator.credentials import load_credential
from pmlo_helpers import config_dict, write_toml


@pytest.fixture
def cfg_file(tmp_path, fake_api, git_repo):
    path = tmp_path / "config.toml"
    write_toml(path, config_dict(tmp_path, fake_api.url, git_repo))
    return path


def _register(cfg_file, fake_api, tmp_path):
    token = tmp_path / "token"
    token.write_text(fake_api.add_enrollment_token())
    os.chmod(token, 0o600)
    assert cli.main(["--config", str(cfg_file), "register", "--token-file", str(token)]) == 0


def test_init_creates_private_config(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xd"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xs"))
    path = tmp_path / "cfg" / "config.toml"
    assert cli.main(["--config", str(path), "init"]) == 0
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert "enabled = false" in path.read_text()
    assert cli.main(["--config", str(path), "validate"]) == 0
    assert cli.main(["--config", str(path), "init"]) == 0  # never overwrites
    assert "not modified" in capsys.readouterr().out


def test_validate_reports_errors(tmp_path, capsys):
    path = tmp_path / "bad.toml"
    path.write_text('api_url = "http://evil.example.com"\n[execution]\nallowed_roots = ["relative/dir"]\n')
    assert cli.main(["--config", str(path), "validate"]) == 2
    err = capsys.readouterr().err
    assert "https" in err and "relative" in err


def test_register_rotate_unregister(cfg_file, fake_api, tmp_path, capsys):
    _register(cfg_file, fake_api, tmp_path)
    cred = load_credential(tmp_path / "data")
    assert cred.credential in fake_api.credentials
    out = capsys.readouterr().out
    assert cred.credential not in out
    register_body = next(r["body"] for r in fake_api.requests if r["kind"] == "register")
    assert register_body["operation_mode"] == "managed" and "memory_mb" in register_body
    assert not any(k in register_body for k in ("username", "user", "env", "ip", "home"))
    assert cli.main(["--config", str(cfg_file), "register", "--token-stdin"]) == 1  # already registered
    assert cli.main(["--config", str(cfg_file), "rotate-credentials"]) == 0
    assert load_credential(tmp_path / "data").credential != cred.credential
    assert cli.main(["--config", str(cfg_file), "unregister"]) == 1  # needs --yes
    assert cli.main(["--config", str(cfg_file), "unregister", "--yes"]) == 0
    assert not (tmp_path / "data" / "credentials.json").exists()


@pytest.mark.usefixtures("requires_non_root")
def test_start_once_status_jobs_logs(cfg_file, fake_api, tmp_path, capsys):
    _register(cfg_file, fake_api, tmp_path)
    rec = fake_api.enqueue(make_job())
    assert cli.main(["--config", str(cfg_file), "start", "--once", "--quiet"]) == 0
    assert rec["status"] == "completed"
    capsys.readouterr()
    assert cli.main(["--config", str(cfg_file), "--json", "jobs"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["job_id"] == rec["job"]["job_id"] and rows[0]["status"] == "reported"
    assert cli.main(["--config", str(cfg_file), "--json", "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["registered"] and status["local_execution_enabled"] and status["running_pid"] is None
    assert cli.main(["--config", str(cfg_file), "logs", rec["job"]["job_id"]]) == 0
    assert "simulated agent working" in capsys.readouterr().out
    assert cli.main(["--config", str(cfg_file), "logs"]) == 0
    assert "job finished" in capsys.readouterr().out
    log_text = (tmp_path / "logs" / "orchestrator.log").read_text()
    assert all(json.loads(line) for line in log_text.splitlines())
    assert load_credential(tmp_path / "data").credential not in log_text
    assert cli.main(["--config", str(cfg_file), "stop"]) == 0


@pytest.mark.usefixtures("requires_non_root")
def test_dry_run_shows_plan_without_executing(cfg_file, tmp_path, git_repo, capsys):
    job = make_job()
    job.update(attempt=1, lease_id="l", fence=1)
    job_file = tmp_path / "job.json"
    job_file.write_text(json.dumps(job))
    assert cli.main(["--config", str(cfg_file), "--json", "dry-run", str(job_file)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["would_execute"] is True
    assert report["argv"][1] == "-I"
    assert report["prompt_delivery"] == "stdin" and job["prompt"] not in json.dumps(report)
    assert any("worktree add -b" in c for c in report["worktree"]["git_commands"])
    assert set(report["environment_names"]) <= {"HOME", "LANG", "PATH"}
    assert not os.path.exists(report["worktree"]["worktree_path"])
    job["parameters"] = {"command": "rm -rf /"}
    job_file.write_text(json.dumps(job))
    assert cli.main(["--config", str(cfg_file), "dry-run", str(job_file)]) == 1
    assert "REFUSED" in capsys.readouterr().out


def test_recover_lists_and_reports(cfg_file, fake_api, tmp_path, capsys):
    from pml_orchestrator.state import StateStore

    _register(cfg_file, fake_api, tmp_path)
    job = make_job()
    rec = fake_api.enqueue(job)
    rec.update(status="running", fence=1, attempt=1, lease_id="lse_x")
    store = StateStore(tmp_path / "state")
    store.insert_job({**job, "attempt": 1, "lease_id": "lse_x", "fence": 1})
    store.update_job(job["job_id"], 1, status="running", side_effects_possible=True, pid=None)
    store.close()
    capsys.readouterr()
    assert cli.main(["--config", str(cfg_file), "recover"]) == 0
    out = capsys.readouterr().out
    assert job["job_id"] in out and "side_effects_possible=True" in out
    assert rec["completions"] == []  # listing never reports
    assert cli.main(["--config", str(cfg_file), "recover", "--report"]) == 0
    assert rec["status"] == "recovery_required"


def test_doctor_and_agents(cfg_file, fake_api, tmp_path, capsys):
    _register(cfg_file, fake_api, tmp_path)
    capsys.readouterr()
    cli.main(["--config", str(cfg_file), "--json", "doctor"])
    checks = {c["check"]: c for c in json.loads(capsys.readouterr().out)}
    assert checks["config"]["status"] == "ok"
    assert checks["credential"]["status"] == "ok"
    assert checks["api reachability"]["status"] == "ok"
    assert checks["api authentication"]["status"] == "ok"
    assert checks["provider simulated"]["status"] == "ok"
    assert checks["repository app"]["status"] == "ok"
    assert checks["git"]["status"] == "ok"
    os.chmod(tmp_path / "data" / "credentials.json", 0o644)
    cli.main(["--config", str(cfg_file), "--json", "doctor"])
    checks = {c["check"]: c for c in json.loads(capsys.readouterr().out)}
    assert checks["credential"]["status"] == "fail"
    assert cli.main(["--config", str(cfg_file), "agents"]) == 0
    assert "simulated: enabled, available" in capsys.readouterr().out


def test_start_refuses_root_with_execution(cfg_file, monkeypatch, capsys):
    monkeypatch.setattr(cli, "effective_uid", lambda: 0)
    assert cli.main(["--config", str(cfg_file), "start", "--once"]) == 1
    assert "root" in capsys.readouterr().err


def test_worktrees_cleanup_refuses_unknown_path(cfg_file, git_repo, capsys):
    assert cli.main(["--config", str(cfg_file), "worktrees", "cleanup", git_repo["path"]]) == 1
    assert "never touched" in capsys.readouterr().out


def test_doctor_reports_server_version_and_capabilities(cfg_file, fake_api, tmp_path, capsys):
    _register(cfg_file, fake_api, tmp_path)
    capsys.readouterr()
    cli.main(["--config", str(cfg_file), "--json", "doctor"])
    checks = {c["check"]: c for c in json.loads(capsys.readouterr().out)}
    assert checks["server version"]["status"] == "ok" and "0.5.0" in checks["server version"]["detail"]
    assert "cost: provider_reported" in checks["provider simulated capabilities"]["detail"]
    # registration carries the additive capability facts (accepted by the fake server's strict validation)
    facts = cli._registration_facts(cli.load_config(cfg_file))
    assert all("capabilities" in p for p in facts["providers"])


def test_migrate_is_read_only(cfg_file, monkeypatch, capsys):
    from pml_orchestrator import migration

    monkeypatch.setattr(migration, "_run", lambda argv: "legacy\n" if argv[0] == "tmux" else "")
    monkeypatch.setattr(migration, "other_orchestrator_processes", lambda: [])
    assert cli.main(["--config", str(cfg_file), "migrate"]) == 0
    out = capsys.readouterr().out
    assert "read-only" in out and "legacy" in out and "recommended: monitoring" in out
