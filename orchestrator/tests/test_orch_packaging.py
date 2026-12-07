from __future__ import annotations

import ast
import sys
import tomllib
from pathlib import Path

from pml_orchestrator.config import load_config

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "pml_orchestrator"


def test_example_config_is_valid_and_safe():
    cfg = load_config(ROOT / "config.example.toml")
    assert cfg.execution_enabled is False and cfg.operation_mode == "monitoring"
    assert not cfg.providers["claude_code"].enabled and cfg.providers["claude_code"].permission_mode == "default"


def test_stdlib_only():
    allowed_optional = {"pjsmidnightlabs"}
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for name in names:
                top = name.split(".")[0]
                assert top in sys.stdlib_module_names or top in allowed_optional or top == "pml_orchestrator", (
                    path,
                    name,
                )


def test_no_shell_true_anywhere():
    for path in SRC.rglob("*.py"):
        assert "shell=True" not in path.read_text(), path


def test_pyproject_and_service_unit():
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert meta["project"]["name"] == "pjsmidnightlabs-orchestrator"
    assert meta["project"]["dependencies"] == []
    assert meta["project"]["scripts"]["pml-orchestrator"] == "pml_orchestrator.cli:main"
    unit = (ROOT / "systemd" / "pml-orchestrator.service").read_text()
    for line in (
        "Restart=on-failure",
        "NoNewPrivileges=true",
        "ProtectSystem=strict",
        "PrivateTmp=true",
        "ReadWritePaths=",
    ):
        assert line in unit
    assert "USER pml" in (ROOT / "Dockerfile").read_text()
