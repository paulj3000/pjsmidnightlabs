"""Claude Code adapter: ``claude -p`` (print mode) with stream-json output.

Never adds ``--dangerously-skip-permissions`` or ``--permission-mode bypassPermissions``. The permission mode
``acceptEdits`` is added only when the owner's local configuration explicitly sets it; otherwise the flag is
omitted. ``--allowedTools`` is limited to tools listed in the local configuration.

Documented behaviour this adapter relies on (code.claude.com/docs/en/cli-reference, /headless and
/agent-sdk/typescript, read 2026-12-07; see docs/orchestrator/provider-cli-verification.md):

* ``claude auth status`` prints the authentication status as JSON and exits 0 when logged in, 1 when not
  (added in Claude Code 2.1.41 according to the official changelog). Only the exit code and the documented
  ``authMethod`` enum are used; the output is never logged or reported.
* ``--output-format stream-json`` emits one JSON message per line. The documentation always pairs it with
  ``--verbose`` in print mode, so ``--verbose`` is always passed.
* The ``result`` message carries ``total_cost_usd`` (documented as a client-side *estimate*, not a bill),
  ``usage`` and per-model ``modelUsage``; ``assistant`` messages carry the API message ``usage``.
* ``--max-budget-usd`` stops the run once the client-side cost estimate reaches the amount (print mode only;
  spend can pass the cap).
"""

from __future__ import annotations

import json
from typing import Any

from pml_orchestrator.executor import CommandSpec
from pml_orchestrator.providers.base import (
    AuthResult,
    CommandContext,
    ProviderAdapter,
    _int,
    _short,
    json_event,
    parse_stream_json_result,
    version_tuple,
)
from pml_orchestrator.safety import TOOL_RE, SafetyError

AUTH_STATUS_MIN_VERSION = (2, 1, 41)
MAX_BUDGET_MIN_VERSION = (2, 0, 28)
# Documented values of the ``authMethod`` field of ``claude auth status``.
SUBSCRIPTION_AUTH_METHODS = frozenset({"claude.ai", "oauth_token"})
API_AUTH_METHODS = frozenset({"api_key", "api_key_helper", "third_party"})
_TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
_MODEL_USAGE_KEYS = {
    "inputTokens": "input_tokens",
    "outputTokens": "output_tokens",
    "cacheCreationInputTokens": "cache_creation_input_tokens",
    "cacheReadInputTokens": "cache_read_input_tokens",
}


def _with_total(usage: dict[str, Any]) -> dict[str, Any]:
    tokens = [usage.get(k) for k in _TOKEN_KEYS if isinstance(usage.get(k), int)]
    if tokens:
        usage["total_tokens"] = sum(tokens)
    return usage


class ClaudeCodeAdapter(ProviderAdapter):
    name = "claude_code"
    default_binary = "claude"
    supported_params = frozenset({"model", "max_turns", "allowed_tools"})
    usage_reporting = "tokens_and_cost"
    live_usage = True  # tokens while running (assistant messages); the cost estimate arrives with the result
    cost_enforcement = "provider_reported"

    def __init__(self, config: Any = None) -> None:
        super().__init__(config)
        self._message_usage: dict[str, dict[str, int]] = {}
        self._final_usage: dict[str, Any] | None = None

    # ------------------------------------------------------------------ detection

    def check_auth(self, version: str | None) -> AuthResult:
        found = version_tuple(version)
        if found is None or found < AUTH_STATUS_MIN_VERSION:
            return AuthResult(detail="'claude auth status' needs Claude Code 2.1.41 or newer")
        res = self.probe(["auth", "status"])
        if res is None:
            return AuthResult(detail="'claude auth status' could not be run")
        try:
            data = json.loads(res.stdout)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            # Exit codes are only trusted together with the documented JSON output.
            return AuthResult(detail="'claude auth status' returned no JSON status")
        method = data.get("authMethod")
        billing = None
        if method in SUBSCRIPTION_AUTH_METHODS:
            billing = "subscription"
        elif method in API_AUTH_METHODS:
            billing = "api"
        if res.returncode == 0:
            return AuthResult("authenticated", billing, "'claude auth status' reports logged in")
        if res.returncode == 1:
            return AuthResult("unauthenticated", None, "'claude auth status' reports not logged in")
        return AuthResult(detail=f"'claude auth status' exited with {res.returncode}")

    # ------------------------------------------------------------------ commands

    def validate_params(self, template: str, params: dict[str, Any] | None) -> dict[str, Any]:
        clean = super().validate_params(template, params)
        tools = clean.get("allowed_tools")
        if tools is not None:
            if not isinstance(tools, list) or len(tools) > 50 or not all(isinstance(t, str) for t in tools):
                raise SafetyError("allowed_tools must be a list of tool names")
            for tool in tools:
                if not TOOL_RE.match(tool):
                    raise SafetyError("invalid tool name in allowed_tools")
                if tool not in self.config.allowed_tools:
                    raise SafetyError("allowed_tools contains a tool that is not allowed in the local configuration")
        return clean

    def _build(self, template: str, params: dict[str, Any], ctx: CommandContext) -> CommandSpec:
        argv = [self.require_binary(), "-p", "--output-format", "stream-json", "--verbose"]
        if "max_turns" in params:
            argv += ["--max-turns", str(params["max_turns"])]
        if "model" in params:
            argv += ["--model", params["model"]]
        if params.get("allowed_tools"):
            argv += ["--allowedTools", ",".join(params["allowed_tools"])]
        if self.config.permission_mode == "acceptEdits":
            argv += ["--permission-mode", "acceptEdits"]
        budget = ctx.max_cost_usd
        if (
            self.config.pass_budget_limit
            and isinstance(budget, int | float)
            and not isinstance(budget, bool)
            and 0 < budget <= 100_000
        ):
            argv += ["--max-budget-usd", f"{float(budget):.2f}"]
        return CommandSpec(argv=argv, prompt_via="stdin")

    # ------------------------------------------------------------------ results

    def parse_output(self, stdout_tail: list[str]) -> dict[str, Any]:
        return parse_stream_json_result(stdout_tail)

    def _live_usage(self) -> dict[str, Any]:
        if self._final_usage is not None:
            return dict(self._final_usage)
        totals: dict[str, Any] = {}
        for usage in self._message_usage.values():
            for key, value in usage.items():
                totals[key] = totals.get(key, 0) + value
        return _with_total(totals)

    def _assistant_usage(self, event: dict[str, Any]) -> bool:
        message = event.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("usage"), dict):
            return False
        msg_id = message.get("id") if isinstance(message.get("id"), str) else f"anon-{len(self._message_usage)}"
        # Several assistant messages of one API call share ``message.id``: keep the largest value per field.
        current = self._message_usage.setdefault(msg_id, {})
        changed = False
        for key in _TOKEN_KEYS:
            value = _int(message["usage"].get(key))
            if value is not None and value > current.get(key, -1):
                current[key] = value
                changed = True
        return changed

    def _result_usage(self, event: dict[str, Any]) -> dict[str, Any]:
        usage: dict[str, Any] = {}
        model_usage = event.get("modelUsage")
        if isinstance(model_usage, dict) and model_usage:
            # Documented as covering the main loop, subagents and internal calls; preferred for accounting.
            for per_model in model_usage.values():
                if not isinstance(per_model, dict):
                    continue
                for src, dst in _MODEL_USAGE_KEYS.items():
                    value = _int(per_model.get(src))
                    if value is not None:
                        usage[dst] = usage.get(dst, 0) + value
        elif isinstance(event.get("usage"), dict):
            for key in _TOKEN_KEYS:
                value = _int(event["usage"].get(key))
                if value is not None:
                    usage[key] = value
        cost = event.get("total_cost_usd")
        if isinstance(cost, int | float) and not isinstance(cost, bool) and cost >= 0:
            usage["cost_usd"] = float(cost)  # client-side estimate (documented), never an exact bill
        return _with_total(usage)

    def parse_event(self, line: str) -> dict[str, Any] | None:
        if not line.strip():
            return None
        event = json_event(line)
        if event is None:
            return {"kind": "progress"}
        etype, subtype = event.get("type"), event.get("subtype")
        if etype == "system":
            return self._system_event(event, subtype)
        if etype == "rate_limit_event":
            info = event.get("rate_limit_info") if isinstance(event.get("rate_limit_info"), dict) else {}
            if info.get("status") == "rejected":
                return {"kind": "error", "message": "rate limit reached (request rejected)"}
            if info.get("status") == "allowed_warning":
                return {"kind": "warning", "message": "approaching a usage limit"}
            return {"kind": "progress"}
        if etype == "assistant":
            changed = self._assistant_usage(event)
            if isinstance(event.get("error"), str):
                out: dict[str, Any] = {"kind": "error", "message": _short(f"assistant error: {event['error']}")}
                if changed:
                    out["usage"] = self._set_usage(self._live_usage())
                return out
            if changed:
                return {"kind": "usage", "usage": self._set_usage(self._live_usage())}
            return {"kind": "progress"}
        if etype == "result":
            # A run may print more than one result (a later turn can follow); each carries cumulative totals.
            self._final_usage = self._result_usage(event)
            out = {
                "kind": "completion",
                "is_error": event.get("is_error") is True,
                "subtype": _short(subtype or "", 60),
                "usage": self._set_usage(self._live_usage()),
            }
            if out["is_error"]:
                out["message"] = _short(f"run ended with an error ({subtype or 'unknown'})")
            return out
        return {"kind": "progress"}

    @staticmethod
    def _system_event(event: dict[str, Any], subtype: Any) -> dict[str, Any]:
        if subtype == "api_retry":
            attempt, retries = _int(event.get("attempt")), _int(event.get("max_retries"))
            reason = event.get("error", "unknown")
            return {"kind": "warning", "message": _short(f"API request retry {attempt}/{retries} ({reason})")}
        if subtype == "permission_denied":
            return {"kind": "warning", "message": _short(f"permission denied for tool {event.get('tool_name')}")}
        if subtype == "informational" and event.get("level") == "warning":
            return {"kind": "warning", "message": _short(event.get("content", ""))}
        if subtype in ("model_refusal_fallback", "model_refusal_no_fallback"):
            return {"kind": "warning", "message": _short(f"model refusal ({subtype})")}
        return {"kind": "progress"}
