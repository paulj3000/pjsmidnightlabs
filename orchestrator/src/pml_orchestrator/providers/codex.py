"""OpenAI Codex CLI adapter: ``codex exec - --json --sandbox workspace-write -C <worktree>``.

The prompt is read from stdin (``-``). ``danger-full-access`` and the approvals/sandbox bypass flag are never
used; only the sandboxes listed in the local configuration (``workspace-write`` by default) are accepted.

``--json`` output (verified from the open-source CLI, ``codex-rs/exec/src/exec_events.rs`` and
``event_processor_with_jsonl_output.rs``, read 2026-12-07 — the developers.openai.com documentation was not
reachable from the verification environment): one ``ThreadEvent`` per line, ``type`` one of ``thread.started``,
``turn.started``, ``turn.completed`` (``usage``: ``input_tokens``, ``cached_input_tokens``,
``cache_write_input_tokens``, ``output_tokens``, ``reasoning_output_tokens`` — thread totals so far),
``turn.failed`` (``error.message``), ``item.started`` / ``item.updated`` / ``item.completed`` (``item.type``
``agent_message``, ``reasoning``, ``command_execution``, ``file_change``, ``mcp_tool_call``, ``collab_tool_call``,
``web_search``, ``todo_list``, ``error``) and ``error`` (``message``). Configuration warnings, deprecation notices
and model reroutes are emitted as completed ``error`` items, so those are classified as warnings. Codex reports
tokens, not cost.

Authentication: ``codex login status`` exits 0 when credentials are configured and 1 otherwise (``Not logged in``
on stderr). Its output can contain a masked API key or an account e-mail, so only the exit code and a fixed set
of leading phrases are used; the output is never logged or reported.
"""

from __future__ import annotations

import json
from typing import Any

from pml_orchestrator.executor import CommandSpec
from pml_orchestrator.providers.base import AuthResult, CommandContext, ProviderAdapter, _int, _short, json_event
from pml_orchestrator.safety import SafetyError

_USAGE_KEYS = (
    "input_tokens",
    "cached_input_tokens",
    "cache_write_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
)


def _usage(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    usage = {k: v for k in _USAGE_KEYS if (v := _int(raw.get(k))) is not None}
    if "input_tokens" in usage or "output_tokens" in usage:
        # Cached input is part of input_tokens and reasoning output part of output_tokens in this schema.
        usage["total_tokens"] = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
    return usage


class CodexAdapter(ProviderAdapter):
    name = "codex"
    default_binary = "codex"
    supported_params = frozenset({"model", "sandbox"})
    usage_reporting = "tokens"
    live_usage = False  # usage arrives with turn.completed
    cost_enforcement = "unknown"  # tokens only; no price table is shipped, so no estimate is made
    resource_isolation = "provider_sandbox"  # --sandbox workspace-write (or read-only)

    def check_auth(self, version: str | None) -> AuthResult:
        res = self.probe(["login", "status"])
        if res is None:
            return AuthResult(detail="'codex login status' could not be run")
        first = ((res.stderr or res.stdout).strip().splitlines() or [""])[0]
        if res.returncode == 0:
            billing = "subscription" if first.startswith("Logged in using ChatGPT") else None
            if first.startswith("API key configured"):
                billing = "api"
            return AuthResult("authenticated", billing, "'codex login status' reports credentials")
        if res.returncode == 1 and first.startswith("Not logged in"):
            return AuthResult("unauthenticated", None, "'codex login status' reports not logged in")
        return AuthResult(detail=f"'codex login status' could not determine the status (exit {res.returncode})")

    def validate_params(self, template: str, params: dict[str, Any] | None) -> dict[str, Any]:
        clean = super().validate_params(template, params)
        sandbox = clean.get("sandbox", "workspace-write")
        if sandbox not in ("read-only", "workspace-write") or sandbox not in self.config.allowed_sandboxes:
            raise SafetyError("sandbox mode is not allowed by the local configuration")
        clean["sandbox"] = sandbox
        return clean

    def _build(self, template: str, params: dict[str, Any], ctx: CommandContext) -> CommandSpec:
        argv = [self.require_binary(), "exec", "-", "--json", "--sandbox", params["sandbox"], "-C", ctx.worktree]
        if "model" in params:
            argv += ["--model", params["model"]]
        return CommandSpec(argv=argv, prompt_via="stdin")

    def parse_output(self, stdout_tail: list[str]) -> dict[str, Any]:
        summary: str | None = None
        reported: dict[str, Any] = {}
        for line in stdout_tail:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            item = event.get("item")
            if (
                event.get("type") == "item.completed"
                and isinstance(item, dict)
                and item.get("type") == "agent_message"
                and isinstance(item.get("text"), str)
            ):
                summary = item["text"][:4000]
            usage = event.get("usage")
            if event.get("type") == "turn.completed" and isinstance(usage, dict):
                # turn.completed carries the thread's totals so far: the last one wins (never summed).
                reported = {k: usage[k] for k in _USAGE_KEYS if isinstance(usage.get(k), int)}
        out: dict[str, Any] = {}
        if summary:
            out["summary"] = summary
        if reported:
            out["usage"] = {"provider_reported": reported}
        return out

    def parse_event(self, line: str) -> dict[str, Any] | None:
        if not line.strip():
            return None
        event = json_event(line)
        if event is None:
            return {"kind": "progress"}
        etype = event.get("type")
        if etype == "turn.completed":
            return {"kind": "completion", "is_error": False, "usage": self._set_usage(_usage(event.get("usage")))}
        if etype == "turn.failed":
            error = event.get("error") if isinstance(event.get("error"), dict) else {}
            return {"kind": "error", "final": True, "message": _short(error.get("message", "turn failed"))}
        if etype == "error":
            return {"kind": "error", "message": _short(event.get("message", "error"))}
        item = event.get("item") if isinstance(event.get("item"), dict) else {}
        if etype == "item.completed" and item.get("type") == "error":
            return {"kind": "warning", "message": _short(item.get("message", ""))}
        if etype == "item.completed" and item.get("type") == "command_execution" and item.get("status") == "declined":
            return {"kind": "warning", "message": "a command was declined by the sandbox/approval policy"}
        return {"kind": "progress"}
