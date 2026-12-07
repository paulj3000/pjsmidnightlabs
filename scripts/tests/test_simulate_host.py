"""scripts/simulate_host.py: local-only target, throwaway repository, simulated provider only."""

from __future__ import annotations

import subprocess

import pytest
import simulate_host as sim


@pytest.mark.parametrize(
    "url",
    ["https://abc123.execute-api.us-west-1.amazonaws.com", "http://localhost.example.com:8787", "http://10.0.0.5"],
)
def test_refuses_anything_but_the_local_api(url, tmp_path):
    token = tmp_path / "t"
    token.write_text("pmle_x")
    with pytest.raises(SystemExit):
        sim.parse_args(["--token-file", str(token), "--api-url", url])


def test_requires_a_token_source_and_valid_repository(tmp_path):
    with pytest.raises(SystemExit):
        sim.parse_args([])
    with pytest.raises(SystemExit):
        sim.parse_args(["--token-stdin", "--repository", "not a repo"])
    args = sim.parse_args(["--token-stdin"])
    assert args.api_url == "http://127.0.0.1:8787" and args.repository == "demo-org/web"


def test_refuses_a_non_empty_workdir(tmp_path):
    (tmp_path / "existing.txt").write_text("keep me")
    args = sim.parse_args(["--token-stdin", "--workdir", str(tmp_path)])
    with pytest.raises(SystemExit):
        sim.prepare_workdir(args)
    assert (tmp_path / "existing.txt").read_text() == "keep me"


def test_builds_a_throwaway_repository_and_a_simulated_only_config(tmp_path):
    from pml_orchestrator.config import parse_config

    args = sim.parse_args(["--token-stdin", "--workdir", str(tmp_path / "w")])
    root, created = sim.prepare_workdir(args)
    assert created and root == (tmp_path / "w").resolve()
    repo = sim.make_repository(root, "main")
    log = subprocess.run(["git", "log", "--oneline", "main"], cwd=repo["origin"], capture_output=True, text=True)
    assert "Initial simulated commit" in log.stdout
    data = sim.host_config(root, args, repo)
    sim.write_toml(root / "config.toml", data)
    assert (root / "config.toml").stat().st_mode & 0o077 == 0
    cfg = parse_config(data)
    assert cfg.operation_mode == "managed" and cfg.execution_enabled
    assert [name for name, p in cfg.providers.items() if p.enabled] == ["simulated"]
    assert all(str(p).startswith(str(root)) for p in (cfg.state_dir, cfg.data_dir))


def test_refuses_root_and_has_no_override(monkeypatch, tmp_path):
    from pml_orchestrator import safety

    with pytest.raises(SystemExit):
        sim.parse_args(["--token-stdin", "--allow-root-simulated"])  # the old bypass flag no longer exists
    monkeypatch.setattr(safety, "effective_uid", lambda: 0)
    token = tmp_path / "t"
    token.write_text("pmle_x")
    with pytest.raises(SystemExit) as exc:
        sim.main(["--token-file", str(token), "--workdir", str(tmp_path / "w")])
    assert "refusing to run as root" in str(exc.value) and "no override" in str(exc.value)
    assert not (tmp_path / "w").exists()  # refused before anything was created


def test_config_bounds_offline_execution(tmp_path):
    from pml_orchestrator.config import parse_config

    args = sim.parse_args(["--token-stdin", "--workdir", str(tmp_path / "w"), "--max-offline-seconds", "45"])
    root, _ = sim.prepare_workdir(args)
    cfg = parse_config(sim.host_config(root, args, sim.make_repository(root, "main")))
    assert cfg.watchdog.max_offline_seconds == 45 and cfg.watchdog.connectivity_timeout_seconds == 30
