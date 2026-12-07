"""QA Manager: automated test reports (dashboard read routes).

Reports are written by ``qa.processor`` (from API-key ingestion); these routes
only read them, always inside the authenticated account's project partition.
"""

from __future__ import annotations

from typing import Any

from boto3.dynamodb.conditions import Key

from shared import db
from shared.errors import bad_request
from shared.pagination import decode_cursor, encode_cursor, parse_limit
from shared.responses import ok

from .common import ENVIRONMENTS, SHA_RE, check_id, clean, load_all, must_get, project_pk
from .keys import AREPORT, ARESULT, ASUITE
from .report_model import STATUSES, to_plain

OUTCOMES = ("passed", "failed", "no_tests")
MAX_EXAMINED = 2000  # items examined per filtered page (bounded work per request)
SUMMARY_REPORTS = 200
TREND_LENGTH = 20
_INTERNAL = {"report_id_ref", "api_key_id", "suite_count", "result_count"}


def public_report(item: dict[str, Any]) -> dict[str, Any]:
    out = to_plain(clean(item))
    for key in _INTERNAL:
        out.pop(key, None)
    out.setdefault("artifacts", [])
    out.setdefault("results_truncated", False)
    out.setdefault("totals_mismatch", False)
    out.setdefault("pass_rate", None)
    return out


def _public_suite(item: dict[str, Any]) -> dict[str, Any]:
    out = to_plain(clean(item))
    return {k: out[k] for k in ("index", "name", "totals", "duration_ms") if k in out}


def _public_result(item: dict[str, Any]) -> dict[str, Any]:
    out = to_plain(clean(item))
    keys = ("index", "suite", "name", "classname", "file", "status", "duration_ms", "message")
    return {k: out[k] for k in keys if k in out}


def _filtered_page(
    pk: str, prefix: str, *, limit: int, cursor: str | None, kind: str, forward: bool, keep
) -> tuple[list[dict[str, Any]], str | None]:
    """A page of items matching ``keep``; the cursor holds only a sort key inside ``prefix`` (validated)."""
    position = decode_cursor(cursor, kind)
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(pk) & Key("sk").begins_with(prefix),
        "ScanIndexForward": forward,
        "Limit": min(100, max(limit * 2, 25)),
    }
    if position is not None:
        if not isinstance(position, str) or not position.startswith(prefix) or len(position) > 300:
            raise bad_request("Invalid pagination cursor.", "invalid_cursor")
        kwargs["ExclusiveStartKey"] = {"pk": pk, "sk": position}
    table = db.platform_table()
    found: list[dict[str, Any]] = []
    examined = 0
    while True:
        resp = table.query(**kwargs)
        items = resp.get("Items", [])
        for idx, item in enumerate(items):
            examined += 1
            if keep(item):
                found.append(item)
            if len(found) >= limit or examined >= MAX_EXAMINED:
                more = idx < len(items) - 1 or "LastEvaluatedKey" in resp
                return found, encode_cursor(kind, item["sk"]) if more else None
        if "LastEvaluatedKey" not in resp:
            return found, None
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def _report_filters(params: dict[str, str]):
    suite = params.get("suite") or None
    branch = params.get("branch") or None
    commit = (params.get("commit_sha") or "").strip().lower() or None
    env = params.get("environment") or None
    outcome = params.get("outcome") or None
    if env and env not in ENVIRONMENTS:
        raise bad_request("environment must be one of: " + ", ".join(ENVIRONMENTS), "invalid_filter")
    if outcome and outcome not in OUTCOMES:
        raise bad_request("outcome must be one of: " + ", ".join(OUTCOMES), "invalid_filter")
    if commit and not SHA_RE.match(commit):
        raise bad_request("commit_sha must be a hex commit SHA.", "invalid_filter")
    for name, value in (("suite", suite), ("branch", branch)):
        if value and len(value) > 255:
            raise bad_request(f"{name} is too long.", "invalid_filter")

    def keep(item: dict[str, Any]) -> bool:
        if suite and item.get("suite") != suite:
            return False
        if branch and item.get("branch") != branch:
            return False
        if commit and not str(item.get("commit_sha") or "").startswith(commit):
            return False
        if env and item.get("environment") != env:
            return False
        return not (outcome and item.get("outcome") != outcome)

    return keep


def list_reports_route(ctx):
    pk = project_pk(ctx.account_id, ctx.path("projectId"))
    limit = parse_limit(ctx.params.get("limit"), 25, 100)
    keep = _report_filters(ctx.params)
    items, cursor = _filtered_page(
        pk, AREPORT, limit=limit, cursor=ctx.params.get("cursor"), kind="areport", forward=False, keep=keep
    )
    return ok({"items": [public_report(i) for i in items]}, pagination={"limit": limit, "next_cursor": cursor})


def get_report_route(ctx):
    pk = project_pk(ctx.account_id, ctx.path("projectId"))
    report_id = check_id("report", ctx.path("reportId"), "Report")
    report = public_report(must_get(pk, AREPORT + report_id, "Report"))
    suites = load_all(pk, f"{ASUITE}{report_id}#", maximum=1000)
    report["suites"] = [_public_suite(s) for s in suites]
    return ok(report)


def list_results_route(ctx):
    pk = project_pk(ctx.account_id, ctx.path("projectId"))
    report_id = check_id("report", ctx.path("reportId"), "Report")
    must_get(pk, AREPORT + report_id, "Report")
    limit = parse_limit(ctx.params.get("limit"), 50, 200)
    statuses = [s for s in (ctx.params.get("status") or "").split(",") if s]
    for s in statuses:
        if s not in STATUSES:
            raise bad_request("status must be one of: " + ", ".join(STATUSES), "invalid_filter")
    wanted = set(statuses)
    items, cursor = _filtered_page(
        pk,
        f"{ARESULT}{report_id}#",
        limit=limit,
        cursor=ctx.params.get("cursor"),
        kind="aresult",
        forward=True,
        keep=lambda item: not wanted or item.get("status") in wanted,
    )
    return ok({"items": [_public_result(i) for i in items]}, pagination={"limit": limit, "next_cursor": cursor})


def summary_route(ctx):
    pk = project_pk(ctx.account_id, ctx.path("projectId"))
    branch = ctx.params.get("branch") or None
    reports = load_all(pk, AREPORT, maximum=SUMMARY_REPORTS, forward=False)  # newest first, bounded
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for item in reports:
        if branch and item.get("branch") != branch:
            continue
        key = (item.get("suite") or "", item.get("branch") or "")
        report = public_report(item)
        entry = groups.get(key)
        if entry is None:
            entry = {"suite": report.get("suite"), "latest": report, "trend": []}
            if report.get("branch"):
                entry["branch"] = report["branch"]
            groups[key] = entry
        if len(entry["trend"]) < TREND_LENGTH:
            point = {
                "report_id": report["report_id"],
                "outcome": report.get("outcome"),
                "pass_rate": report.get("pass_rate"),
                "received_at": report.get("received_at"),
            }
            if report.get("commit_sha"):
                point["commit_sha"] = report["commit_sha"]
            entry["trend"].append(point)
    items = sorted(groups.values(), key=lambda e: e["latest"].get("received_at") or "", reverse=True)
    return ok({"items": items})


ROUTES = {
    "GET /v1/qa/projects/{projectId}/automated/reports": list_reports_route,
    "GET /v1/qa/projects/{projectId}/automated/reports/{reportId}": get_report_route,
    "GET /v1/qa/projects/{projectId}/automated/reports/{reportId}/results": list_results_route,
    "GET /v1/qa/projects/{projectId}/automated/summary": summary_route,
}
