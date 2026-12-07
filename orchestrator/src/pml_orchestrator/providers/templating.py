"""Placeholder substitution for locally defined argv templates ({prompt_file}, {worktree}, {model} only)."""

from __future__ import annotations

import re

from pml_orchestrator.config import CUSTOM_PLACEHOLDERS
from pml_orchestrator.safety import SafetyError

_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")


def render_argv(template: list[str], values: dict[str, str | None]) -> list[str]:
    out: list[str] = []
    for arg in template:

        def sub(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in CUSTOM_PLACEHOLDERS:
                raise SafetyError(f"placeholder '{{{name}}}' is not allowed")
            value = values.get(name)
            if value is None:
                raise SafetyError(f"placeholder '{{{name}}}' has no value for this job")
            return value

        rendered = _PLACEHOLDER_RE.sub(sub, arg)
        if rendered == "" and arg:
            continue  # never produce empty arguments
        out.append(rendered)
    return out
