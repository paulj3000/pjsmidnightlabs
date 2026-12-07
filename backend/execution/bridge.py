"""Seams between the jobs workstream and the modules it depends on.

Every call into execution settings, hosts, the v0.4 Task Manager and notifications goes through one small
function here, so (a) tests can monkeypatch it and (b) the jobs code keeps working while a dependency is
still a stub: when the official function is missing the raw item is read from its documented key
(``execution/keys.py``, ``work/keys.py``) and merged with the documented defaults.
"""

from __future__ import annotations

import inspect
import logging
from typing import Any

from qa.common import get_item, load_all
from shared.errors import ApiError, not_found
from shared.logs import get_logger, log

from . import keys
from .common import DEFAULT_PROJECT_POLICY, DEFAULT_SETTINGS

logger = get_logger("execution.bridge")
MAX_HOSTS_LOADED = 500


def _official(module_name: str, attr: str):
    try:
        module = __import__(module_name, fromlist=[attr])
    except ImportError:  # pragma: no cover
        return None
    fn = getattr(module, attr, None)
    return fn if callable(fn) else None


def _call(fn, *args, **kwargs):
    """Call ``fn``; ``NotImplementedError`` (a stub) is reported as ``None`` so the fallback runs."""
    try:
        return True, fn(*args, **kwargs)
    except NotImplementedError:
        return False, None


# ---------------------------------------------------------------- settings / policy


def get_settings(account_id: str) -> dict[str, Any]:
    fn = _official("execution.settings", "get_settings")
    if fn is not None:
        done, value = _call(fn, account_id)
        if done and isinstance(value, dict):
            return {**DEFAULT_SETTINGS, **value}
    item = get_item(keys.orch_partition(account_id), keys.SETTINGS_SK, consistent=True) or {}
    if item and item.get("account_id") not in (None, account_id):
        item = {}
    return {**DEFAULT_SETTINGS, **{k: v for k, v in item.items() if k in DEFAULT_SETTINGS or k == "version"}}


def get_project_policy(account_id: str, project_id: str) -> dict[str, Any]:
    fn = _official("execution.settings", "get_project_policy")
    if fn is not None:
        done, value = _call(fn, account_id, project_id)
        if done and isinstance(value, dict):
            return {**DEFAULT_PROJECT_POLICY, **value}
    item = get_item(keys.orch_partition(account_id), f"{keys.PROJEXEC}{project_id}", consistent=True) or {}
    if item and item.get("account_id") not in (None, account_id):
        item = {}
    return {**DEFAULT_PROJECT_POLICY, **{k: v for k, v in item.items() if k in DEFAULT_PROJECT_POLICY}}


# ---------------------------------------------------------------- hosts


def get_host(account_id: str, host_id: str) -> dict[str, Any] | None:
    """Raw host item of this account, or None."""
    fn = _official("hosts.hosts", "get_host")
    if fn is not None:
        try:
            done, value = _call(fn, account_id, host_id)
        except ApiError:
            return None
        if done:
            return value if isinstance(value, dict) else None
    item = get_item(keys.orch_partition(account_id), f"{keys.HOST}{host_id}", consistent=True)
    if not item or item.get("account_id") != account_id:
        return None
    return item


def list_hosts(account_id: str) -> list[dict[str, Any]]:
    fn = _official("hosts.hosts", "load_hosts")
    if fn is not None:
        done, value = _call(fn, account_id)
        if done:
            return [i for i in value or [] if i.get("account_id") == account_id and i.get("host_id")]
    items = load_all(keys.orch_partition(account_id), keys.HOST, maximum=MAX_HOSTS_LOADED)
    return [i for i in items if i.get("account_id") == account_id and i.get("host_id")]


def host_max_concurrent(host: dict[str, Any]) -> int:
    """Configured concurrency capped by what the host reports (``hosts.hosts.effective_max_concurrent``)."""
    fn = _official("hosts.hosts", "effective_max_concurrent")
    if fn is not None:
        done, value = _call(fn, host)
        if done and isinstance(value, int):
            return value
    return int(host.get("max_concurrent") or 1)


def host_status(host: dict[str, Any], settings: dict[str, Any]) -> str:
    fn = _official("hosts.hosts", "host_status") or _official("hosts.health", "host_status")
    if fn is not None:
        try:
            params = inspect.signature(fn).parameters
            done, value = _call(fn, host, settings) if len(params) >= 2 else _call(fn, host)
            if done and isinstance(value, str):
                return value
        except (TypeError, ValueError, KeyError):
            pass
    return computed_host_status(host, settings)


def computed_host_status(host: dict[str, Any], settings: dict[str, Any]) -> str:
    """Contract order: disabled > maintenance > offline > delayed > busy > online; unknown before a heartbeat."""
    from shared.timeutil import parse_iso

    from .clock import now

    if not host.get("enabled", True):
        return "disabled"
    if host.get("maintenance"):
        return "maintenance"
    last = host.get("last_heartbeat_at")
    if not last:
        return "unknown"
    try:
        age = (now() - parse_iso(str(last))).total_seconds()
    except ValueError:
        return "unknown"
    if age > int(settings.get("offline_after_seconds", 600)):
        return "offline"
    if age > int(settings.get("delayed_after_seconds", 180)):
        return "delayed"
    return "online"


# ---------------------------------------------------------------- tasks (v0.4)


def get_task(account_id: str, project_id: str, task_id: str) -> dict[str, Any]:
    """Raw task item (404 when missing). Uses ``work.tasks.get_task`` when available."""
    from work.keys import TASK, work_partition

    fn = _official("work.tasks", "get_task")
    if fn is not None:
        done, value = _call(fn, account_id, project_id, task_id)
        if done:
            return value
    item = get_item(work_partition(account_id, project_id), f"{TASK}{task_id}")
    if not item or item.get("account_id") != account_id:
        raise not_found("Task not found.")
    return item


def load_tasks(account_id: str, project_id: str) -> list[dict[str, Any]]:
    from work.keys import TASK, work_partition

    fn = _official("work.tasks", "load_tasks")
    if fn is not None:
        done, value = _call(fn, account_id, project_id)
        if done:
            return list(value or [])
    items = load_all(work_partition(account_id, project_id), TASK)
    return [i for i in items if i.get("account_id") == account_id and i.get("task_id")]


def unsatisfied_dependencies(account_id: str, project_id: str, task_id: str) -> list[dict[str, Any]]:
    fn = _official("work.dependencies", "unsatisfied")
    if fn is None:
        return []
    done, value = _call(fn, account_id, project_id, task_id)
    return list(value or []) if done else []


def record_task_result(
    account_id: str,
    project_id: str,
    task_id: str,
    actor: str,
    *,
    commits: list[dict[str, Any]],
    pull_requests: list[dict[str, Any]],
    duration_seconds: int | None,
    job_id: str,
    outcome: str,
) -> None:
    """Record an agent job result on the task: links (``source="agent"``) and actual duration.

    Never transitions, verifies or completes the task. Fail-safe: errors are logged, never raised.
    """
    fn = _official("work.tasks", "update_links")
    if fn is None:
        return
    add: dict[str, list] = {}
    if commits:
        add["commits"] = commits
    if pull_requests:
        add["pull_requests"] = pull_requests
    kwargs: dict[str, Any] = {"add": add, "source": "agent"}
    try:
        params = inspect.signature(fn).parameters
        accepts_any = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
        if duration_seconds is not None and ("actual_duration_seconds" in params or accepts_any):
            kwargs["actual_duration_seconds"] = duration_seconds
        if "details" in params or accepts_any:
            kwargs["details"] = {"job_id": job_id, "outcome": outcome}
        fn(account_id, project_id, task_id, actor, **kwargs)
    except NotImplementedError:
        return
    except Exception as exc:
        log(logger, logging.WARNING, "task result not recorded", job_id=job_id, error=type(exc).__name__)


# ---------------------------------------------------------------- notifications (v0.5)


def notify(
    account_id: str,
    *,
    type: str,
    severity: str,
    title: str,
    project_id: str | None = None,
    link: str | None = None,
    dedupe_key: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Create a stored notification when the notifications v2 hook exists; tolerate its absence."""
    fn = _official("notifications.service", "notify") or _official("notifications.store", "notify")
    if fn is None:
        return
    offered = {
        "type": type,
        "severity": severity,
        "title": title,
        "project_id": project_id,
        "link": link,
        "dedupe_key": dedupe_key,
        "details": details,
    }
    try:
        params = inspect.signature(fn).parameters
        accepts_any = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
        kwargs = {k: v for k, v in offered.items() if v is not None and (accepts_any or k in params)}
        fn(account_id, **kwargs)
    except (NotImplementedError, ApiError):
        return
    except Exception as exc:
        log(logger, logging.WARNING, "notification not stored", type=type, error=type_name(exc))


def type_name(exc: BaseException) -> str:
    return type(exc).__name__
