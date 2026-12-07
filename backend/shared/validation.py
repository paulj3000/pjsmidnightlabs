"""Validation for the simple reporting protocol.

A report contains ``agent``, ``message``, an optional top-level ``status``
string and an optional ``data`` object of arbitrary key/value JSON.

v0.2 adds *optional* agent context fields (all backwards compatible; existing
clients that send only ``agent``/``message``/``data`` are unaffected):

* ``event`` – ``"message"`` (default) or ``"heartbeat"`` (``message`` optional;
  updates connectivity without adding a message to the history).
* ``project_id``, ``assignment``, ``session_id``
* ``host`` ``{hostname, os}``, ``ai`` ``{provider, model}``
* ``git`` ``{repository, branch, commit_sha, pull_request, issue}``
* ``execution`` ``{started_at, completed_at}``
* ``metadata`` – flat key/value pairs (strings, numbers, booleans, null)

Everything else is managed by the server.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from .config import Settings
from .errors import ApiError, bad_request, validation_error
from .report_context import promote_to_legacy, validate_report_context

CONTEXT_FIELDS = {"project_id", "assignment", "session_id", "host", "ai", "git", "execution", "metadata"}
# v0.5.1: optional structured ``context`` object (see shared/report_context.py).
ALLOWED_FIELDS = {"agent", "message", "status", "data", "event", "context"} | CONTEXT_FIELDS
EVENTS = ("message", "heartbeat")
MAX_STATUS_LENGTH = 64
MAX_METADATA_KEYS = 50
PROJECT_ID_RE = re.compile(r"^prj_[0-9a-z]{26}$")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,128}$")
HOSTNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,252})$")
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
BRANCH_RE = re.compile(r"^(?![/.-])(?!.*\.\.)(?!.*//)[A-Za-z0-9._/+-]{1,255}(?<![/.])$")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
METADATA_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


@dataclass(frozen=True)
class ReportInput:
    agent: str
    message: str
    data: dict[str, Any] | None
    status: str | None = None
    event: str = "message"
    context: dict[str, Any] = field(default_factory=dict)
    report_context: dict[str, Any] = field(default_factory=dict)


def _reject_constant(value: str) -> Any:
    raise ValueError(f"Unsupported JSON constant: {value}")


def parse_json_body(body: str) -> Any:
    try:
        return json.loads(body, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise bad_request("Request body must be valid JSON.", "invalid_json") from exc


def json_depth(value: Any, limit: int) -> int:
    """Return the nesting depth of ``value`` (scalars are 0, ``{}`` is 1).

    Stops descending once ``limit`` is exceeded to bound work on hostile input.
    """
    stack: list[tuple[Any, int]] = [(value, 0)]
    deepest = 0
    while stack:
        node, depth = stack.pop()
        if isinstance(node, dict | list):
            depth += 1
            deepest = max(deepest, depth)
            if depth > limit:
                return depth
            children = node.values() if isinstance(node, dict) else node
            stack.extend((child, depth) for child in children)
        elif isinstance(node, float) and not math.isfinite(node):
            raise ValueError("non-finite number")
    return deepest


def _has_disallowed_control(text: str, allow_newlines: bool) -> bool:
    for ch in text:
        if unicodedata.category(ch) == "Cc":
            if allow_newlines and ch in "\n\r\t":
                continue
            return True
    return False


def validate_report(payload: Any, settings: Settings) -> ReportInput:
    if not isinstance(payload, dict):
        raise validation_error([{"field": "body", "issue": "must be a JSON object"}])

    issues: list[dict[str, str]] = []
    unknown = sorted(set(payload) - ALLOWED_FIELDS)
    if unknown:
        issues.append(
            {
                "field": ",".join(unknown)[:200],
                "issue": "unknown field; place custom values inside 'data'",
            }
        )

    agent = payload.get("agent")
    if not isinstance(agent, str) or not agent.strip():
        issues.append({"field": "agent", "issue": "required non-empty string"})
    else:
        agent = unicodedata.normalize("NFC", agent.strip())
        if len(agent) > settings.max_agent_name_length:
            issues.append({"field": "agent", "issue": f"must be at most {settings.max_agent_name_length} characters"})
        elif _has_disallowed_control(agent, allow_newlines=False):
            issues.append({"field": "agent", "issue": "must not contain control characters"})

    event = payload.get("event", "message")
    if event not in EVENTS:
        issues.append({"field": "event", "issue": "must be 'message' or 'heartbeat'"})
        event = "message"

    message = payload.get("message")
    if event == "heartbeat" and message is None:
        message = "Heartbeat"
    if not isinstance(message, str) or not message.strip():
        issues.append({"field": "message", "issue": "required non-empty string"})
    else:
        if len(message) > settings.max_message_length:
            issues.append({"field": "message", "issue": f"must be at most {settings.max_message_length} characters"})
        elif _has_disallowed_control(message, allow_newlines=True):
            issues.append({"field": "message", "issue": "must not contain control characters"})

    status = payload.get("status")
    if status is not None:
        if not isinstance(status, str) or not status.strip():
            issues.append({"field": "status", "issue": "must be a non-empty string when provided"})
        else:
            status = status.strip()
            if len(status) > MAX_STATUS_LENGTH:
                issues.append({"field": "status", "issue": f"must be at most {MAX_STATUS_LENGTH} characters"})
            elif _has_disallowed_control(status, allow_newlines=False):
                issues.append({"field": "status", "issue": "must not contain control characters"})

    data = payload.get("data")
    if data is not None:
        if not isinstance(data, dict):
            issues.append({"field": "data", "issue": "must be a JSON object of key/value pairs"})
        else:
            try:
                depth = json_depth(data, settings.max_data_depth)
            except ValueError:
                issues.append({"field": "data", "issue": "numbers must be finite"})
            else:
                if depth > settings.max_data_depth:
                    issues.append(
                        {"field": "data", "issue": f"nesting depth must be at most {settings.max_data_depth}"}
                    )

    context = validate_context(payload, issues)
    report_context = validate_report_context(payload.get("context"), issues)
    if report_context:
        promote_to_legacy(report_context, context, issues)

    if issues:
        raise validation_error(issues)
    return ReportInput(
        agent=agent,
        message=message,
        data=data or None,
        status=status,
        event=event,
        context=context,
        report_context=report_context,
    )


def _short_text(value: Any, name: str, limit: int, issues: list) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        issues.append({"field": name, "issue": "must be a non-empty string when provided"})
        return None
    text = value.strip()
    if len(text) > limit:
        issues.append({"field": name, "issue": f"must be at most {limit} characters"})
        return None
    if _has_disallowed_control(text, allow_newlines=False):
        issues.append({"field": name, "issue": "must not contain control characters"})
        return None
    return text


def _object(payload: dict, name: str, allowed: set[str], issues: list) -> dict | None:
    value = payload.get(name)
    if value is None:
        return None
    if not isinstance(value, dict):
        issues.append({"field": name, "issue": "must be an object"})
        return None
    unknown = sorted(set(value) - allowed)
    if unknown:
        issues.append(
            {"field": f"{name}.{unknown[0][:32]}", "issue": f"unknown field; allowed: {', '.join(sorted(allowed))}"}
        )
        return None
    return value


def _positive_int(value: Any, name: str, issues: list) -> int | None:
    if value is None:
        return None
    if isinstance(value, str) and value.strip().lstrip("#").isdigit():
        value = int(value.strip().lstrip("#"))
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 2_000_000_000:
        issues.append({"field": name, "issue": "must be a positive integer"})
        return None
    return value


def _timestamp(value: Any, name: str, issues: list) -> str | None:
    if value is None:
        return None
    from .timeutil import iso, parse_iso

    try:
        return iso(parse_iso(value))
    except (ValueError, TypeError, OverflowError):
        issues.append({"field": name, "issue": "must be an ISO-8601 timestamp"})
        return None


def validate_context(payload: dict[str, Any], issues: list[dict[str, str]]) -> dict[str, Any]:
    """Validate and normalise the optional v0.2 agent context fields. Returns only the fields present."""
    ctx: dict[str, Any] = {}

    project_id = payload.get("project_id")
    if project_id is not None:
        if not isinstance(project_id, str) or not PROJECT_ID_RE.match(project_id.strip()):
            issues.append({"field": "project_id", "issue": "must be a project id such as prj_01j…"})
        else:
            ctx["project_id"] = project_id.strip()

    assignment = _short_text(payload.get("assignment"), "assignment", 500, issues)
    if assignment:
        ctx["assignment"] = assignment

    session_id = payload.get("session_id")
    if session_id is not None:
        if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id.strip()):
            issues.append({"field": "session_id", "issue": "must be 1-128 characters: letters, digits, . _ : @ / -"})
        else:
            ctx["session_id"] = session_id.strip()

    host = _object(payload, "host", {"hostname", "os"}, issues)
    if host:
        out = {}
        hostname = host.get("hostname")
        if hostname is not None:
            if not isinstance(hostname, str) or not HOSTNAME_RE.match(hostname.strip()):
                issues.append({"field": "host.hostname", "issue": "must be a valid host name"})
            else:
                out["hostname"] = hostname.strip()
        os_name = _short_text(host.get("os"), "host.os", 100, issues)
        if os_name:
            out["os"] = os_name
        if out:
            ctx["host"] = out

    ai = _object(payload, "ai", {"provider", "model"}, issues)
    if ai:
        out = {}
        for key, limit in (("provider", 64), ("model", 128)):
            text = _short_text(ai.get(key), f"ai.{key}", limit, issues)
            if text:
                out[key] = text
        if out:
            ctx["ai"] = out

    git = _object(payload, "git", {"repository", "branch", "commit_sha", "pull_request", "issue"}, issues)
    if git:
        out = {}
        repo = git.get("repository")
        if repo is not None:
            text = (
                repo.strip().removeprefix("https://github.com/").removesuffix(".git") if isinstance(repo, str) else None
            )
            if not text or not REPOSITORY_RE.match(text):
                issues.append({"field": "git.repository", "issue": "must be 'owner/name'"})
            else:
                out["repository"] = text
        branch = git.get("branch")
        if branch is not None:
            text = branch.strip().removeprefix("refs/heads/") if isinstance(branch, str) else None
            if not text or not BRANCH_RE.match(text):
                issues.append({"field": "git.branch", "issue": "must be a valid branch name"})
            else:
                out["branch"] = text
        sha = git.get("commit_sha")
        if sha is not None:
            text = sha.strip().lower() if isinstance(sha, str) else None
            if not text or not SHA_RE.match(text):
                issues.append({"field": "git.commit_sha", "issue": "must be a 7-40 character hexadecimal SHA"})
            else:
                out["commit_sha"] = text
        for key in ("pull_request", "issue"):
            number = _positive_int(git.get(key), f"git.{key}", issues)
            if number is not None:
                out[key] = number
        if out:
            ctx["git"] = out

    execution = _object(payload, "execution", {"started_at", "completed_at"}, issues)
    if execution:
        out = {}
        for key in ("started_at", "completed_at"):
            ts = _timestamp(execution.get(key), f"execution.{key}", issues)
            if ts:
                out[key] = ts
        if out.get("started_at") and out.get("completed_at") and out["completed_at"] < out["started_at"]:
            issues.append({"field": "execution.completed_at", "issue": "must not be earlier than started_at"})
        elif out:
            ctx["execution"] = out

    metadata = payload.get("metadata")
    if metadata is not None:
        if not isinstance(metadata, dict):
            issues.append({"field": "metadata", "issue": "must be an object of key/value pairs"})
        elif len(metadata) > MAX_METADATA_KEYS:
            issues.append({"field": "metadata", "issue": f"must have at most {MAX_METADATA_KEYS} keys"})
        else:
            out = {}
            for key, value in metadata.items():
                if not isinstance(key, str) or not METADATA_KEY_RE.match(key):
                    issues.append(
                        {"field": f"metadata.{str(key)[:32]}", "issue": "keys must be 1-64 of A-Z a-z 0-9 _ . -"}
                    )
                    break
                if isinstance(value, float) and not math.isfinite(value):
                    issues.append({"field": f"metadata.{key}", "issue": "numbers must be finite"})
                    break
                if isinstance(value, str):
                    if len(value) > 500:
                        issues.append({"field": f"metadata.{key}", "issue": "must be at most 500 characters"})
                        break
                elif value is not None and not isinstance(value, bool | int | float):
                    issues.append(
                        {"field": f"metadata.{key}", "issue": "values must be strings, numbers, booleans or null"}
                    )
                    break
                out[key] = value
            else:
                if out:
                    ctx["metadata"] = out
    return ctx


def extract_scalar(data: dict[str, Any] | None, key: str, max_length: int = 256) -> str | None:
    """Pull a well-known optional field (e.g. ``project``/``status``) for indexing and display."""
    if not data:
        return None
    value = data.get(key)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str | int | float):
        text = str(value).strip()
        return text[:max_length] if text else None
    return None


def ensure_size(body: bytes, settings: Settings) -> None:
    if len(body) > settings.max_request_bytes:
        raise ApiError(
            413,
            "payload_too_large",
            f"Request body must be at most {settings.max_request_bytes} bytes.",
        )
