"""Production readiness (v0.5.1): ``GET /v1/readiness``.

One account-level, tenant-scoped snapshot of whether this deployment and this account are ready for production
use. Every component reports one status:

=================  =================================================================================
configured         set up, but nothing has been *observed* working yet (never shown as healthy)
not_configured     not set up (often a deliberate safe default, e.g. remote execution off)
healthy            set up **and** observed working just now or recently (a heartbeat, a read, a result)
degraded           set up, but something observed needs attention (offline hosts, DLQ messages, …)
unsupported        this deployment cannot provide the capability
unverified         cannot be checked from here (no data, no permission, module not installed)
failed             set up but observed broken (unusable credentials, failing owner QA cases, …)
=================  =================================================================================

Rules (owner requirements):

* ``healthy`` only for something actually observed; config presence alone is ``configured``.
* Details are short and non-sensitive: no secrets, ARNs, AWS account ids, queue URLs, host names of internals.
* Every read is scoped to the caller's account; platform-wide facts (configuration, dead-letter queues) are
  reported qualitatively, never as other tenants' data.
* Each check is isolated: an exception in one check makes that component ``unverified`` instead of failing the
  whole page.

Optional modules owned by other workstreams are imported tolerantly (``execution.budgets``,
``notifications.email``); when absent the component reads ``unverified`` / ``not_configured``.
"""

from __future__ import annotations

import importlib
import logging
import os
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from shared import db
from shared.config import get_settings
from shared.logs import get_logger, log
from shared.responses import ok
from shared.timeutil import iso, now, parse_iso

logger = get_logger("readiness")

STATUSES = ("configured", "not_configured", "healthy", "degraded", "unsupported", "unverified", "failed")
ATTENTION = frozenset({"degraded", "failed"})
MAX_PROJECTS_FOR_QA = 50
MAX_RULE_EXECUTIONS = 500
RULE_WINDOW_HOURS = 24
STUCK_AFTER_MINUTES = 15
OWNER_QA_TAG = "owner-qa"
# Friendly names only; URLs never leave this module.
DLQ_SETTINGS = (
    ("dlq_url", "report ingestion"),
    ("github_dlq_url", "GitHub events"),
    ("qa_dlq_url", "QA reports"),
    ("integration_dlq_url", "integration sync"),
)
EMAIL_ENV_HINTS = ("SES_FROM_ADDRESS", "EMAIL_FROM_ADDRESS", "EMAIL_SENDER", "SES_SENDER")


def _component(cid: str, name: str, status: str, detail: str, docs: str | None = None, **extra: Any) -> dict[str, Any]:
    if status not in STATUSES:  # pragma: no cover - programming error guard
        status = "unverified"
    out: dict[str, Any] = {"id": cid, "name": name, "status": status, "detail": detail[:300], "docs": docs}
    out.update({k: v for k, v in extra.items() if v is not None})
    return out


def _optional(module: str) -> Any:
    try:
        return importlib.import_module(module)
    except ImportError:
        return None


def _ago(ts: Any, at) -> float | None:
    try:
        return (at - parse_iso(str(ts))).total_seconds()
    except (ValueError, TypeError):
        return None


def _minutes(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "less than a minute"
    if minutes < 120:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    return f"{minutes // 60} hours"


# ---------------------------------------------------------------- checks


def check_application(ctx: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    missing = [
        label
        for label, value in (
            ("report queue", settings.queue_url),
            ("sign-in configuration", settings.cognito_client_id or settings.is_local),
            ("platform table", settings.platform_table),
        )
        if not value
    ]
    if missing:
        return _component(
            "application",
            "Application configuration",
            "failed",
            "Missing required configuration: " + ", ".join(missing) + ".",
            "/docs/orchestrator/troubleshooting",
        )
    # The request was authenticated and the account record was read: the API and its database were observed.
    return _component(
        "application",
        "Application configuration",
        "healthy",
        "The API answered this request and your account data was read just now.",
        environment="local" if settings.is_local else "deployed",
    )


def check_github(ctx: dict[str, Any]) -> dict[str, Any]:
    from github import config as gh_config
    from github import service as github

    name, docs = "GitHub App", "/docs/github-integration"
    config = gh_config.load_config()
    if not config.configured:
        if config.invalid:
            detail = "GitHub App credentials are stored but not usable; the platform owner must replace them."
            return _component("github_app", name, "failed", detail, docs)
        return _component(
            "github_app", name, "not_configured", "The GitHub App is not set up for this deployment.", docs
        )
    installs = github.list_installations(ctx["account_id"])
    active = [i for i in installs if i.get("status", "active") == "active"]
    if not installs:
        return _component(
            "github_app", name, "configured", "The GitHub App is set up; your account has not installed it yet.", docs
        )
    if len(active) < len(installs):
        return _component(
            "github_app",
            name,
            "degraded",
            f"{len(installs) - len(active)} of {len(installs)} installation(s) are suspended or removed.",
            docs,
        )
    return _component(
        "github_app", name, "configured", f"{len(active)} installation(s) connected to your account.", docs
    )


def check_trello(ctx: dict[str, Any]) -> dict[str, Any]:
    from integrations import connections

    name, docs = "Trello integration", "/docs/integrations/trello"
    items = [c for c in connections.list_connections(ctx["account_id"]) if c.get("provider") in (None, "trello")]
    live = [c for c in items if c.get("status") != "disconnected"]
    if not live:
        return _component("trello", name, "not_configured", "No Trello connection.", docs)
    errored = [c for c in live if c.get("last_error") or c.get("status") not in ("active", None)]
    if errored:
        return _component(
            "trello", name, "degraded", f"{len(errored)} of {len(live)} connection(s) report an error.", docs
        )
    synced = [c for c in live if c.get("last_sync_at")]
    if synced:
        latest = max(str(c["last_sync_at"]) for c in synced)
        return _component("trello", name, "healthy", f"{len(live)} connection(s); last successful sync {latest}.", docs)
    return _component("trello", name, "configured", f"{len(live)} connection(s); no sync observed yet.", docs)


def _hosts(ctx: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if "hosts" not in ctx:
        from execution import settings as exec_settings
        from hosts import hosts as host_store

        ctx["exec_settings"] = exec_settings.get_settings(ctx["account_id"])
        ctx["hosts"] = [h for h in host_store.load_hosts(ctx["account_id"]) if not h.get("deregistered_at")]
    return ctx["hosts"], ctx["exec_settings"]


def check_orchestrator_api(ctx: dict[str, Any]) -> dict[str, Any]:
    name, docs = "Orchestrator API", "/docs/orchestrator"
    hosts, settings = _hosts(ctx)
    at = ctx["at"]
    ages = [a for a in (_ago(h.get("last_heartbeat_at"), at) for h in hosts) if a is not None]
    window = int(settings.get("offline_after_seconds", 600))
    if ages and min(ages) <= window:
        return _component(
            "orchestrator_api",
            name,
            "healthy",
            f"A host reached the Orchestrator API {_minutes(min(ages))} ago.",
            docs,
        )
    if ages:
        return _component(
            "orchestrator_api",
            name,
            "degraded",
            f"No host has reached the Orchestrator API for {_minutes(min(ages))}.",
            "/docs/orchestrator/troubleshooting",
        )
    if os.environ.get("ORCHESTRATOR_API_ENABLED", "").lower() in {"0", "false", "no"}:
        return _component("orchestrator_api", name, "unsupported", "The Orchestrator API is disabled here.", docs)
    return _component(
        "orchestrator_api",
        name,
        "unverified",
        "No host has contacted the Orchestrator API yet, so its availability has not been observed.",
        "/docs/orchestrator/installation",
    )


def check_email(ctx: dict[str, Any]) -> dict[str, Any]:
    name, docs = "Email notifications", "/docs/orchestrator/notifications"
    module = _optional("notifications.email")
    reader = getattr(module, "readiness", None) if module else None
    if callable(reader):
        result = reader(ctx["account_id"]) or {}
        status = result.get("status") if result.get("status") in STATUSES else "unverified"
        if status == "healthy" and not result.get("observed"):
            status = "configured"  # never healthy without an observation
        return _component("email", name, status, str(result.get("detail") or "Email status reported."), docs)
    owner_config = getattr(module, "owner_config", None) if module else None
    configured = getattr(module, "is_configured", None) if module else None
    if callable(owner_config):  # v0.5.1 SES email: sender + identity ARN set and valid
        flag = bool((owner_config() or {}).get("configured"))
    elif callable(configured):
        flag = bool(configured())
    else:
        flag = any(os.environ.get(k) for k in EMAIL_ENV_HINTS)
    if flag:
        return _component(
            "email", name, "configured", "An email sender is configured; delivery has not been verified here.", docs
        )
    return _component("email", name, "not_configured", "Email delivery is not configured; in-app only.", docs)


def check_hosts(ctx: dict[str, Any]) -> dict[str, Any]:
    from hosts import hosts as host_store

    name, docs = "Registered hosts", "/docs/orchestrator/installation"
    hosts, settings = _hosts(ctx)
    if not hosts:
        return _component("hosts", name, "not_configured", "No host is registered.", docs, count=0, online=0)
    statuses = [host_store.host_status(h, settings, ctx["at"]) for h in hosts]
    online = sum(1 for s in statuses if s in ("online", "busy"))
    unseen = sum(1 for s in statuses if s == "unknown")
    counts = {"count": len(hosts), "online": online}
    if online == len(hosts):
        return _component("hosts", name, "healthy", f"{online} of {len(hosts)} host(s) online.", docs, **counts)
    if online:
        return _component("hosts", name, "degraded", f"{online} of {len(hosts)} host(s) online.", docs, **counts)
    if unseen == len(hosts):
        return _component(
            "hosts", name, "unverified", f"{len(hosts)} host(s) registered; none has sent a heartbeat.", docs, **counts
        )
    return _component("hosts", name, "degraded", f"None of {len(hosts)} host(s) is online.", docs, **counts)


def check_providers(ctx: dict[str, Any]) -> dict[str, Any]:
    from hosts import hosts as host_store

    name, docs = "Agent providers", "/docs/orchestrator/installation"
    hosts, settings = _hosts(ctx)
    if not hosts:
        return _component("providers", name, "unverified", "No host has reported provider facts.", docs)
    ready: set[str] = set()
    installed: set[str] = set()
    for host in hosts:
        online = host_store.host_status(host, settings, ctx["at"]) in ("online", "busy")
        for fact in host.get("providers") or []:
            if not isinstance(fact, dict) or not fact.get("available"):
                continue
            provider = str(fact.get("provider") or "")[:32]
            installed.add(provider)
            if online and fact.get("authenticated") is True:
                ready.add(provider)
    if ready:
        return _component(
            "providers",
            name,
            "healthy",
            "Reported ready on an online host: " + ", ".join(sorted(ready)) + ".",
            docs,
            providers=sorted(installed),
        )
    if installed:
        return _component(
            "providers",
            name,
            "configured",
            "Installed (" + ", ".join(sorted(installed)) + "); sign-in not confirmed on an online host.",
            docs,
            providers=sorted(installed),
        )
    return _component("providers", name, "degraded", "No host reports an available provider CLI.", docs)


def check_budgets(ctx: dict[str, Any]) -> dict[str, Any]:
    name, docs = "Budget enforcement", "/docs/orchestrator/costs"
    module = _optional("execution.budgets")
    getter = getattr(module, "get_account_settings", None) if module else None
    if not callable(getter):
        return _component(
            "budgets", name, "unverified", "Budget enforcement is not available in this deployment.", docs
        )
    settings = getter(ctx["account_id"]) or {}
    limits = [k for k in ("daily_limit_usd", "monthly_limit_usd") if settings.get(k) not in (None, "", 0)]
    if not limits:
        return _component(
            "budgets", name, "not_configured", "No account spending limit is set (job limits may still apply).", docs
        )
    return _component(
        "budgets",
        name,
        "configured",
        "Account limits set ("
        + ", ".join(k.split("_")[0] for k in limits)
        + "). Only provider-reported costs are enforced as hard limits; other amounts are estimates.",
        docs,
    )


def check_remote_execution(ctx: dict[str, Any]) -> dict[str, Any]:
    name, docs = "Remote execution permissions", "/docs/orchestrator/security"
    _hosts_list, settings = _hosts(ctx)
    if settings.get("emergency_stop"):
        return _component("remote_execution", name, "degraded", "Emergency stop is active.", docs)
    if not settings.get("remote_execution_enabled"):
        return _component(
            "remote_execution", name, "not_configured", "Remote execution is off (the safe default).", docs
        )
    parts = ["Remote execution is on"]
    parts.append("jobs need approval" if settings.get("require_approval", True) else "jobs run without approval")
    parts.append("automatic dispatch on" if settings.get("automatic_dispatch_enabled") else "automatic dispatch off")
    return _component("remote_execution", name, "configured", "; ".join(parts) + ".", docs)


def check_rules(ctx: dict[str, Any]) -> dict[str, Any]:
    from execution.keys import RULE, RULEEXEC, orch_partition
    from qa import common as qc

    name, docs = "Workflow rule processing", "/docs/orchestrator/rules"
    pk = orch_partition(ctx["account_id"])
    rules = [r for r in qc.load_all(pk, RULE, maximum=500) if r.get("account_id") == ctx["account_id"]]
    rules = [
        r for r in rules if str(r.get("sk", "")).startswith(RULE) and not str(r.get("sk", "")).startswith(RULEEXEC)
    ]
    if not rules:
        return _component("rules", name, "not_configured", "No workflow rules.", docs)
    since = ctx["at"] - timedelta(hours=RULE_WINDOW_HOURS)
    executions = [
        e
        for e in qc.load_all(pk, RULEEXEC, maximum=MAX_RULE_EXECUTIONS, forward=False)
        if e.get("account_id") == ctx["account_id"]
    ]
    recent = [e for e in executions if (_ago(e.get("at"), since) or 0) <= 0]
    failed = sum(1 for e in recent if e.get("outcome") in ("failed", "error"))
    stuck = sum(
        1
        for e in recent
        if e.get("outcome") in ("pending", "running") and (_ago(e.get("at"), ctx["at"]) or 0) > STUCK_AFTER_MINUTES * 60
    )
    if failed or stuck:
        bits = [f"{failed} failed" if failed else "", f"{stuck} stuck" if stuck else ""]
        return _component(
            "rules",
            name,
            "degraded",
            f"In the last {RULE_WINDOW_HOURS} h: " + ", ".join(b for b in bits if b) + " rule execution(s).",
            docs,
        )
    if recent:
        return _component(
            "rules",
            name,
            "healthy",
            f"{len(recent)} rule execution(s) in the last {RULE_WINDOW_HOURS} h, none failed.",
            docs,
        )
    return _component(
        "rules", name, "unverified", f"{len(rules)} rule(s); none ran in the last {RULE_WINDOW_HOURS} h.", docs
    )


def _sqs() -> Any:
    return db.sqs_client()


def check_queues(ctx: dict[str, Any]) -> dict[str, Any]:
    name, docs = "Queue health", "/docs/orchestrator/troubleshooting"
    settings = get_settings()
    present = [(label, getattr(settings, attr, "")) for attr, label in DLQ_SETTINGS if getattr(settings, attr, "")]
    if not present:
        return _component("queues", name, "unverified", "Dead-letter queues are not visible to this service.", docs)
    with_messages: list[str] = []
    unreadable = 0
    for label, url in present:
        try:
            attrs = _sqs().get_queue_attributes(QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"])[
                "Attributes"
            ]
            if int(attrs.get("ApproximateNumberOfMessages", "0")) > 0:
                with_messages.append(label)
        except (ClientError, BotoCoreError, KeyError, ValueError) as exc:
            unreadable += 1
            log(logger, logging.WARNING, "dlq attributes unreadable", error=type(exc).__name__)
    if with_messages:
        return _component(
            "queues",
            name,
            "degraded",
            "Messages are waiting in the dead-letter queue for: " + ", ".join(with_messages) + ".",
            docs,
        )
    if unreadable == len(present):
        return _component("queues", name, "unverified", "Dead-letter queue depth could not be read.", docs)
    checked = len(present) - unreadable
    detail = f"{checked} dead-letter queue(s) checked just now; all empty."
    if unreadable:
        detail += f" {unreadable} could not be read."
    return _component("queues", name, "healthy" if not unreadable else "degraded", detail, docs)


def check_owner_qa(ctx: dict[str, Any]) -> dict[str, Any]:
    from projects.service import load_projects
    from qa.cases import load_cases
    from qa.keys import qa_partition

    name, docs = "Required owner QA", "/docs/operations/owner-qa-v0.5.1"
    account_id = ctx["account_id"]
    projects = [p for p in load_projects(account_id) if p.get("status") != "archived"][:MAX_PROJECTS_FOR_QA]
    cases: list[dict[str, Any]] = []
    for project in projects:
        for case in load_cases(account_id, qa_partition(account_id, project["project_id"])):
            tags = [str(t).lower() for t in case.get("tags") or []]
            if OWNER_QA_TAG in tags and case.get("status", "active") == "active":
                cases.append(case)
    if not cases:
        return _component("owner_qa", name, "not_configured", "Owner QA plans have not been imported.", docs, total=0)
    results = [str(c.get("latest_result") or "not_run") for c in cases]
    failing = sum(1 for r in results if r in ("failed", "blocked"))
    passed = sum(1 for r in results if r == "passed")
    not_passed = len(cases) - passed
    counts = {"total": len(cases), "not_passed": not_passed}
    if failing:
        return _component(
            "owner_qa",
            name,
            "failed",
            f"{failing} owner QA case(s) failed or blocked; {not_passed} not passed.",
            docs,
            **counts,
        )
    if not_passed:
        return _component(
            "owner_qa",
            name,
            "unverified",
            f"{not_passed} of {len(cases)} owner QA case(s) not passed yet.",
            docs,
            **counts,
        )
    return _component("owner_qa", name, "healthy", f"All {len(cases)} owner QA case(s) passed.", docs, **counts)


CHECKS: tuple[tuple[str, str, Callable[[dict[str, Any]], dict[str, Any]]], ...] = (
    ("application", "Application configuration", check_application),
    ("github_app", "GitHub App", check_github),
    ("trello", "Trello integration", check_trello),
    ("orchestrator_api", "Orchestrator API", check_orchestrator_api),
    ("email", "Email notifications", check_email),
    ("hosts", "Registered hosts", check_hosts),
    ("providers", "Agent providers", check_providers),
    ("budgets", "Budget enforcement", check_budgets),
    ("remote_execution", "Remote execution permissions", check_remote_execution),
    ("rules", "Workflow rule processing", check_rules),
    ("queues", "Queue health", check_queues),
    ("owner_qa", "Required owner QA", check_owner_qa),
)


def readiness(account_id: str) -> dict[str, Any]:
    at = now()
    ctx: dict[str, Any] = {"account_id": account_id, "at": at}
    components: list[dict[str, Any]] = []
    for cid, name, check in CHECKS:
        try:
            components.append(check(ctx))
        except Exception as exc:  # each check is isolated; never fail the page or leak the error text
            log(logger, logging.WARNING, "readiness check failed", check=cid, error=type(exc).__name__)
            components.append(_component(cid, name, "unverified", "This check could not be completed right now."))
    summary = {status: sum(1 for c in components if c["status"] == status) for status in STATUSES}
    return {
        "generated_at": iso(at),
        "components": components,
        "summary": summary,
        "attention_required": sum(1 for c in components if c["status"] in ATTENTION),
    }


def readiness_route(ctx):
    return ok(readiness(ctx.account_id))


ROUTES: dict[str, Callable[[Any], dict]] = {"GET /v1/readiness": readiness_route}
