from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "src", Path(__file__).resolve().parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from fake_api import FakeApi  # noqa: E402
from pml_orchestrator import safety  # noqa: E402
from pml_orchestrator.api import OrchestratorClient  # noqa: E402
from pml_orchestrator.config import parse_config  # noqa: E402
from pml_orchestrator.state import StateStore  # noqa: E402
from pmlo_helpers import config_dict, run_git  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_config(monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", "/nonexistent-xdg-config")


@pytest.fixture
def requires_non_root():
    """Tests that execute agent processes. The Orchestrator never executes jobs as root and there is no bypass,
    so as root these tests cannot run: they are skipped with this reason, and fail instead when
    ``PML_TESTS_REQUIRE_NON_ROOT=1`` (set in CI, whose runners are unprivileged) so coverage is never lost
    silently. In a root-only sandbox run them as an unprivileged user: ``scripts/setup_sim_user.sh`` then
    ``scripts/run_tests_unprivileged.sh orchestrator/tests``."""
    if safety.effective_uid() == 0:
        message = "executes agent jobs, which the Orchestrator refuses as root (run as an unprivileged user)"
        if os.environ.get("PML_TESTS_REQUIRE_NON_ROOT") == "1":
            pytest.fail(message + "; PML_TESTS_REQUIRE_NON_ROOT=1 forbids skipping")
        pytest.skip(message)


@pytest.fixture
def fake_api():
    api = FakeApi().start()
    yield api
    api.stop()


@pytest.fixture
def git_repo(tmp_path) -> dict[str, Any]:
    """An allowed root with a bare 'origin' remote, an owner checkout on main, and a worktree root."""
    root = tmp_path / "work"
    origin = root / "origin.git"
    checkout = root / "src" / "app"
    worktrees = root / "worktrees" / "app"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(checkout)], check=True, capture_output=True)
    run_git("checkout", "-q", "-b", "main", cwd=checkout)
    (checkout / "README.md").write_text("hello\n")
    run_git("add", "README.md", cwd=checkout)
    run_git("commit", "-q", "-m", "initial", cwd=checkout)
    run_git("push", "-q", "origin", "main", cwd=checkout)
    return {"root": str(root), "origin": str(origin), "path": str(checkout), "worktree_root": str(worktrees)}


@pytest.fixture
def make_config(tmp_path):
    def _make(api_url: str = "https://api.example.com", repo: dict[str, Any] | None = None, **overrides: Any):
        return parse_config(config_dict(tmp_path, api_url, repo, **overrides))

    return _make


@pytest.fixture
def state(tmp_path):
    store = StateStore(tmp_path / "state")
    yield store
    store.close()


@pytest.fixture
def client_for():
    def _make(api: FakeApi, credential: str | None = None, **kw: Any) -> OrchestratorClient:
        kw.setdefault("sleep", lambda s: None)
        return OrchestratorClient(api.url, credential or api.add_host(), use_env_proxy=False, **kw)

    return _make


@pytest.fixture(autouse=True)
def _no_proxy(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    os.environ.setdefault("LANG", "C.UTF-8")
