from __future__ import annotations

import os

import pytest

from pml_orchestrator import safety, service
from pml_orchestrator.config import ConfigError, load_config, parse_config
from pmlo_helpers import config_dict


def _errors(data) -> list[str]:
    with pytest.raises(ConfigError) as exc:
        parse_config(data)
    return exc.value.errors


def test_valid_config_defaults_are_safe(tmp_path, git_repo):
    cfg = parse_config({"api_url": "https://api.example.com"})
    assert cfg.execution_enabled is False
    assert cfg.operation_mode == "monitoring"
    assert cfg.claims_allowed_by_mode is False
    full = parse_config(config_dict(tmp_path, "https://api.example.com", git_repo))
    assert full.repositories["app"].path == git_repo["path"]


def test_rejects_relative_and_traversal_paths(tmp_path, git_repo):
    data = config_dict(tmp_path, "https://api.example.com", git_repo)
    data["repositories"]["app"]["path"] = "src/app"
    assert any("relative" in e for e in _errors(data))
    data["repositories"]["app"]["path"] = git_repo["root"] + "/src/../../etc"
    assert any("traversal" in e for e in _errors(data))
    data["repositories"]["app"]["path"] = "~/src/app"
    assert _errors(data)
    data = config_dict(tmp_path, "https://api.example.com", git_repo)
    data["execution"]["allowed_roots"] = ["/"]
    assert any("root is not allowed" in e for e in _errors(data))


def test_rejects_paths_outside_allowed_roots(tmp_path, git_repo):
    data = config_dict(tmp_path, "https://api.example.com", git_repo)
    data["repositories"]["app"]["worktree_root"] = "/var/tmp/elsewhere"
    assert any("allowed_roots" in e for e in _errors(data))
    data = config_dict(tmp_path, "https://api.example.com", git_repo)
    data["repositories"]["app"]["worktree_root"] = git_repo["path"] + "/.worktrees"
    assert any("inside the repository" in e for e in _errors(data))


def test_rejects_symlink_escape(tmp_path, git_repo):
    outside = tmp_path / "outside"
    outside.mkdir()
    link = os.path.join(git_repo["root"], "link")
    os.symlink(outside, link)
    data = config_dict(tmp_path, "https://api.example.com", git_repo)
    data["repositories"]["app"]["worktree_root"] = link
    assert any("symlink" in e for e in _errors(data))


def test_rejects_unknown_keys_insecure_url_and_denylisted_env(tmp_path):
    assert any("unknown key" in e for e in _errors({"api_url": "https://x.example.com", "shell": "bash"}))
    assert any("https" in e for e in _errors({"api_url": "http://api.example.com"}))
    parse_config({"api_url": "http://127.0.0.1:8080"})  # loopback allowed for development
    errs = _errors({"api_url": "https://x.example.com", "execution": {"env_allowlist": ["AWS_SECRET_ACCESS_KEY"]}})
    assert any("deny list" in e for e in errs)


def test_provider_options_never_allow_bypass():
    base = {"api_url": "https://x.example.com"}
    errs = _errors({**base, "providers": {"claude_code": {"permission_mode": "bypassPermissions"}}})
    assert any("permission_mode" in e for e in errs)
    errs = _errors({**base, "providers": {"codex": {"allowed_sandboxes": ["danger-full-access"]}}})
    assert any("allowed_sandboxes" in e for e in errs)
    errs = _errors({**base, "providers": {"copilot_cli": {"enabled": True}}})
    assert any("unverified" in e for e in errs)
    errs = _errors(
        {
            **base,
            "providers": {
                "copilot_cli": {
                    "enabled": True,
                    "acknowledged_unverified": True,
                    "argv": ["/usr/bin/copilot", "--allow-all-tools"],
                }
            },
        }
    )
    assert any("permission-bypass" in e for e in errs)


def test_custom_adapter_templates_are_strict():
    base = {"api_url": "https://x.example.com"}
    errs = _errors({**base, "custom_adapters": {"mine": {"argv": ["/opt/agent", "{prompt}"]}}})
    assert any("unknown placeholder" in e for e in errs)
    errs = _errors({**base, "custom_adapters": {"mine": {"argv": ["agent", "{prompt_file}"]}}})
    assert any("absolute path" in e for e in errs)
    errs = _errors({**base, "custom_adapters": {"mine": {"argv": ["/opt/agent", "--dangerously-skip-permissions"]}}})
    assert any("permission-bypass" in e for e in errs)
    cfg = parse_config(
        {**base, "custom_adapters": {"mine": {"argv": ["/opt/agent", "--in={prompt_file}", "{worktree}"]}}}
    )
    assert cfg.custom_adapters["mine"].argv[1] == "--in={prompt_file}"
    errs = _errors({**base, "agents": {"agp_" + "a" * 26: {"custom_adapter": "missing"}}})
    assert any("not defined" in e for e in errs)


def test_execution_requires_repositories():
    errs = _errors({"api_url": "https://x.example.com", "operation_mode": "managed", "execution": {"enabled": True}})
    assert any("repositories" in e for e in errs)


def test_load_config_reports_missing_and_invalid(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.toml")
    bad = tmp_path / "bad.toml"
    bad.write_text("api_url = [")
    with pytest.raises(ConfigError):
        load_config(bad)
    good = tmp_path / "good.toml"
    good.write_text('api_url = "https://api.example.com"\n')
    assert load_config(good).api_url == "https://api.example.com"


def test_root_execution_is_refused(monkeypatch, make_config, git_repo):
    monkeypatch.setattr(safety, "effective_uid", lambda: 0)
    monkeypatch.setattr(service, "effective_uid", lambda: 0)
    with pytest.raises(safety.SafetyError):
        safety.refuse_root_execution()
    cfg = make_config(repo=git_repo)
    enabled, reason = service.local_execution_state(cfg)
    assert enabled is False and "root" in reason
