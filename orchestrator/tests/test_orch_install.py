"""install.sh / uninstall.sh in a temporary HOME (no systemd, no sudo, no network unless PML_INSTALL_E2E=1).

The scripts refuse to run as root; the test sandbox may run as root, so a fake ``id`` (and a recording fake
``systemctl``) is put first on PATH. That shim exists only in tests — the scripts have no root override.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from pml_orchestrator.config import load_config

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "install" / "install.sh"
UNINSTALL = ROOT / "install" / "uninstall.sh"
CONFIG_REL = ".config/pml-orchestrator/config.toml"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="bash is required")


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture
def shim(tmp_path):
    bin_dir = tmp_path / "shim"
    bin_dir.mkdir()
    (bin_dir / "id").write_text('#!/bin/sh\necho "${FAKE_UID:-1000}"\n')
    (bin_dir / "systemctl").write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path}/systemctl.calls"\n')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    return bin_dir


def run(script: Path, home: Path, shim: Path, *args: str, uid: str = "1000", extra_env=None):
    env = {
        "HOME": str(home),
        "PATH": f"{shim}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "FAKE_UID": uid,
        "LANG": "C",
    }
    for key in ("HTTPS_PROXY", "https_proxy", "SSL_CERT_FILE", "PIP_CERT", "REQUESTS_CA_BUNDLE", "PIP_INDEX_URL"):
        if key in os.environ and extra_env is not None:
            env[key] = os.environ[key]
    env.update(extra_env or {})
    return subprocess.run(["bash", str(script), *args], env=env, capture_output=True, text=True, timeout=600)


@pytest.mark.parametrize("mode", ["monitoring", "hybrid", "managed"])
def test_install_writes_safe_config_for_each_mode(home, shim, mode):
    res = run(INSTALL, home, shim, "--api-url", "https://api.example.com", "--mode", mode, "--skip-install")
    assert res.returncode == 0, res.stderr
    cfg_path = home / CONFIG_REL
    assert oct(cfg_path.stat().st_mode & 0o777) == "0o600"
    assert oct((home / ".config/pml-orchestrator").stat().st_mode & 0o777) == "0o700"
    cfg = load_config(cfg_path)
    assert cfg.operation_mode == mode and cfg.execution_enabled is False
    assert cfg.api_url == "https://api.example.com"
    assert all(r.startswith(str(home)) for r in cfg.allowed_roots)
    assert not cfg.providers["claude_code"].enabled and not cfg.providers["copilot_cli"].enabled
    assert "@API_URL@" not in cfg_path.read_text() and "@HOME@" not in cfg_path.read_text()
    assert (home / ".local/state/pml-orchestrator").is_dir()
    assert not (home / ".local/share/pml-orchestrator/venv").exists()  # --skip-install


def test_install_is_idempotent_and_never_overwrites_config(home, shim):
    args = ("--api-url", "https://api.example.com", "--skip-install")
    assert run(INSTALL, home, shim, *args).returncode == 0
    cfg_path = home / CONFIG_REL
    cfg_path.write_text(cfg_path.read_text() + "\n# owner edit\n")
    res = run(INSTALL, home, shim, *args, "--mode", "managed")
    assert res.returncode == 0 and "left unchanged" in res.stdout
    assert "# owner edit" in cfg_path.read_text() and 'operation_mode = "monitoring"' in cfg_path.read_text()


@pytest.mark.parametrize(
    "args",
    [
        (),  # no --api-url
        ("--api-url", "http://api.example.com"),
        ("--api-url", "https://user@api.example.com"),
        ("--api-url", "https://api.example.com/#x"),
        ("--api-url", "https://api.example.com", "--mode", "yolo"),
        ("--api-url", "https://api.example.com", "--git-url", "https://github.com/o/r.git", "--git-ref", "main"),
        ("--api-url", "https://api.example.com", "--git-url", "http://github.com/o/r.git", "--git-ref", "v0.5.1"),
        ("--api-url", "https://api.example.com", "--git-ref", "v0.5.1"),
        ("--api-url", "https://api.example.com", "--sudo"),
    ],
)
def test_install_rejects_unsafe_arguments(home, shim, args):
    res = run(INSTALL, home, shim, *args, "--skip-install")
    assert res.returncode != 0
    assert not (home / CONFIG_REL).exists()


def test_install_and_uninstall_refuse_root(home, shim):
    res = run(INSTALL, home, shim, "--api-url", "https://api.example.com", "--skip-install", uid="0")
    assert res.returncode != 0 and "root" in res.stderr and not (home / ".config").exists()
    res = run(UNINSTALL, home, shim, uid="0")
    assert res.returncode != 0 and "root" in res.stderr


def test_install_dry_run_changes_nothing(home, shim):
    res = run(INSTALL, home, shim, "--api-url", "https://api.example.com", "--dry-run", "--systemd")
    assert res.returncode == 0, res.stderr
    assert "would run:" in res.stdout
    assert list(home.iterdir()) == []


def test_systemd_unit_installed_not_enabled(home, shim, tmp_path):
    res = run(INSTALL, home, shim, "--api-url", "https://api.example.com", "--skip-install", "--systemd")
    assert res.returncode == 0, res.stderr
    unit = home / ".config/systemd/user/pml-orchestrator.service"
    assert unit.exists() and "ExecStart=" in unit.read_text()
    calls = (tmp_path / "systemctl.calls").read_text() if (tmp_path / "systemctl.calls").exists() else ""
    assert "enable" not in calls and "start" not in calls  # at most a daemon-reload
    # a unit the owner wrote is never replaced
    unit.write_text("[Service]\nExecStart=/bin/true\n")
    run(INSTALL, home, shim, "--api-url", "https://api.example.com", "--skip-install", "--systemd")
    assert unit.read_text() == "[Service]\nExecStart=/bin/true\n"


def test_uninstall_keeps_config_and_never_touches_other_files(home, shim, tmp_path):
    assert (
        run(INSTALL, home, shim, "--api-url", "https://api.example.com", "--skip-install", "--systemd").returncode == 0
    )
    # simulate an installed venv, a credential, logs, plus things that must never be touched
    venv = home / ".local/share/pml-orchestrator/venv/bin"
    venv.mkdir(parents=True)
    (venv / "pml-orchestrator").write_text("#!/bin/sh\n")
    (home / ".local/bin").mkdir(parents=True)
    (home / ".local/bin/pml-orchestrator").symlink_to(venv / "pml-orchestrator")
    (home / ".local/share/pml-orchestrator/credentials.json").write_text("{}")
    (home / ".local/state/pml-orchestrator/logs").mkdir(parents=True)
    keep = [
        home / "src/app/.git/HEAD",
        home / "pml-worktrees/app/job-1/file.txt",
        home / ".claude/settings.json",
        home / ".codex/config.toml",
        home / ".local/share/other-app/data",
    ]
    for path in keep:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    res = run(UNINSTALL, home, shim)
    assert res.returncode == 0, res.stderr
    assert not (home / ".local/share/pml-orchestrator/venv").exists()
    assert not (home / ".local/bin/pml-orchestrator").exists()
    assert not (home / ".config/systemd/user/pml-orchestrator.service").exists()
    assert (home / CONFIG_REL).exists() and (home / ".local/share/pml-orchestrator/credentials.json").exists()
    assert (home / ".local/state/pml-orchestrator/logs").is_dir()
    assert all(p.exists() for p in keep)
    # --purge needs --yes, then removes only the Orchestrator's own directories
    assert run(UNINSTALL, home, shim, "--purge").returncode != 0 and (home / CONFIG_REL).exists()
    res = run(UNINSTALL, home, shim, "--purge", "--yes")
    assert res.returncode == 0, res.stderr
    for d in (".config/pml-orchestrator", ".local/share/pml-orchestrator", ".local/state/pml-orchestrator"):
        assert not (home / d).exists()
    assert all(p.exists() for p in keep)


def test_uninstall_leaves_foreign_link_and_unit(home, shim):
    (home / ".local/bin").mkdir(parents=True)
    (home / ".local/bin/pml-orchestrator").write_text("#!/bin/sh\n# the owner's own wrapper\n")
    unit = home / ".config/systemd/user/pml-orchestrator.service"
    unit.parent.mkdir(parents=True)
    unit.write_text("[Service]\nExecStart=/bin/true\n")
    assert run(UNINSTALL, home, shim).returncode == 0
    assert (home / ".local/bin/pml-orchestrator").exists() and unit.exists()


@pytest.mark.skipif(os.environ.get("PML_INSTALL_E2E") != "1", reason="set PML_INSTALL_E2E=1 (needs pip/network)")
def test_real_install_from_local_path(home, shim):
    res = run(INSTALL, home, shim, "--api-url", "https://api.example.com", extra_env={})
    assert res.returncode == 0, res.stdout + res.stderr
    exe = home / ".local/bin/pml-orchestrator"
    out = subprocess.run([str(exe), "config", "validate"], env={"HOME": str(home)}, capture_output=True, text=True)
    assert out.returncode == 0 and "configuration is valid" in out.stdout
    assert run(INSTALL, home, shim, "--api-url", "https://api.example.com", extra_env={}).returncode == 0
    assert run(UNINSTALL, home, shim).returncode == 0 and not exe.exists()
