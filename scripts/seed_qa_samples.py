"""Seed sample QA Manager data into the LOCAL development API (never a deployed environment).

Creates three projects marked "[Sample]" — Learning Adventure Island, PJSStocks and PJS Midnight Labs — each with
a few test cases, a test plan, a completed run with mixed results, a defect from the failed execution, and one
automated test report sent through ``POST /v1/qa/reports`` with a sample API key.

Usage (with ``make dev`` or ``python scripts/local_api.py`` running)::

    PML_ENVIRONMENT=local python scripts/seed_qa_samples.py --email you@example.com [--api http://127.0.0.1:8787]

Then sign in to the local site (mock sign-in) with the same e-mail address to see the data: the user id is derived
from the e-mail exactly like the frontend's mock authentication does (``--user`` overrides it).

The script refuses to run unless ``PML_ENVIRONMENT`` is ``local`` or ``test`` and the API URL points at this
machine (localhost / 127.0.0.1 / ::1). Projects whose name already exists are skipped, so running it twice does not
duplicate data. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

DEFAULT_API = "http://127.0.0.1:8787"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
LOCAL_ENVIRONMENTS = {"local", "test"}
MARK = "[Sample]"

SAMPLES: list[dict[str, Any]] = [
    {
        "name": "Learning Adventure Island",
        "description": "Educational platformer for kids: worlds, quizzes and progress tracking.",
        "repository": "sample-org/learning-adventure-island",
        "feature": "Gameplay",
        "cases": [
            ("Jump arc reaches the next platform", "critical", ["gameplay", "smoke"]),
            ("Quiz answer unlocks the gate", "high", ["quiz"]),
            ("Progress is saved between sessions", "high", ["progress"]),
            ("Narration can be muted", "medium", ["accessibility"]),
        ],
        "suite": "unity-playmode",
        "framework": "unity",
    },
    {
        "name": "PJSStocks",
        "description": "Portfolio tracker: watchlists, price alerts and performance charts.",
        "repository": "sample-org/pjsstocks",
        "feature": "Portfolio",
        "cases": [
            ("Add a ticker to the watchlist", "critical", ["watchlist", "smoke"]),
            ("Price alert fires above the threshold", "high", ["alerts"]),
            ("Performance chart shows the selected range", "medium", ["charts"]),
            ("CSV export of holdings", "low", ["export"]),
        ],
        "suite": "api-integration",
        "framework": "pytest",
    },
    {
        "name": "PJS Midnight Labs",
        "description": "Agent monitoring platform with GitHub integration and the QA Manager.",
        "repository": "sample-org/pjsmidnightlabs",
        "feature": "Platform",
        "cases": [
            ("Agent report appears on the dashboard", "critical", ["reporting", "smoke"]),
            ("Notification can be dismissed", "medium", ["notifications"]),
            ("Defect cannot be verified without a retest", "high", ["qa"]),
            ("Evidence download is an attachment", "high", ["qa", "security"]),
        ],
        "suite": "frontend-unit",
        "framework": "vitest",
    },
]
# Results given to the plan's cases in the sample run (one each, in case order).
RUN_RESULTS = ("passed", "failed", "blocked", "passed")


class SeedError(RuntimeError):
    pass


def mock_user_id(email: str) -> str:
    """The user id the frontend's mock sign-in uses for an e-mail (frontend/src/auth/mockAuth.ts)."""
    return "mock-" + re.sub(r"[^a-z0-9]", "-", email.lower())


def check_target(api: str, environ: dict[str, str] | None = None) -> str:
    """Return the normalized API base URL, or raise SeedError when this is not a local development target."""
    env = os.environ if environ is None else environ
    stage = (env.get("PML_ENVIRONMENT") or "").strip().lower()
    if stage not in LOCAL_ENVIRONMENTS:
        raise SeedError("Refusing to seed: set PML_ENVIRONMENT=local (sample data is for local development only).")
    parts = urlsplit(api)
    if parts.scheme not in ("http", "https") or parts.hostname not in LOCAL_HOSTS:
        raise SeedError(f"Refusing to seed {api!r}: the API must be on localhost (e.g. {DEFAULT_API}).")
    if parts.path not in ("", "/"):
        raise SeedError("Give the API base URL without a path, e.g. http://127.0.0.1:8787.")
    return f"{parts.scheme}://{parts.netloc}"


class LocalApi:
    def __init__(self, base: str, user: str, email: str) -> None:
        self.base = base
        self.token = f"Bearer dev:{user}:{email}"

    def call(
        self, method: str, path: str, body: Any = None, *, api_key: str | None = None, headers: dict | None = None
    ) -> Any:
        data = None if body is None else json.dumps(body).encode("utf-8")
        hdrs = {"Content-Type": "application/json", **(headers or {})}
        if api_key:
            hdrs["X-API-Key"] = api_key
        else:
            hdrs["Authorization"] = self.token
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=hdrs)  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=30) as resp:  # noqa: S310 - localhost only (check_target)
                payload = json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            raise SeedError(f"{method} {path} failed with HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            message = f"Cannot reach the local API at {self.base} ({exc.reason}). Start it with `make dev`."
            raise SeedError(message) from exc
        return payload.get("data", payload)


def _sha() -> str:
    return secrets.token_hex(20)


def _case_payload(sample: dict[str, Any], title: str, priority: str, tags: list[str]) -> dict[str, Any]:
    return {
        "title": title,
        "feature": sample["feature"],
        "priority": priority,
        "test_type": "functional",
        "tags": ["sample", *tags],
        "preconditions": f"{MARK} Seeded sample data for local development.",
        "steps": [
            {"instruction": "Open the feature under test", "expected_result": "The screen loads without errors"},
            {"instruction": f"Check: {title.lower()}", "expected_result": "It behaves as described"},
        ],
        "expected_result": title,
        "estimated_minutes": 5,
    }


def seed_project(api: LocalApi, sample: dict[str, Any], api_key: str, existing: set[str]) -> str | None:
    name = f"{MARK} {sample['name']}"
    if name in existing:
        print(f"skip   {name} (already exists)")
        return None
    project = api.call(
        "POST",
        "/v1/projects",
        {"name": name, "description": f"{MARK} {sample['description']}", "status": "testing"},
    )
    pid = project["project_id"]
    qa = f"/v1/qa/projects/{pid}"
    case_ids = [
        api.call("POST", f"{qa}/cases", _case_payload(sample, title, priority, tags))["case_id"]
        for title, priority, tags in sample["cases"]
    ]
    plan = api.call(
        "POST",
        f"{qa}/plans",
        {
            "name": f"{MARK} Release smoke",
            "description": f"{MARK} Sample plan.",
            "subsystem": sample["feature"],
            "target_release": "v1.0.0",
            "repository": sample["repository"],
            "environment": "staging",
            "status": "ready",
            "case_ids": case_ids,
        },
    )
    commit = _sha()
    run = api.call(
        "POST",
        f"{qa}/runs",
        {
            "plan_id": plan["plan_id"],
            "name": f"{MARK} Staging smoke run",
            "environment": "staging",
            "repository": sample["repository"],
            "branch": "main",
            "commit_sha": commit,
            "tester": "Sample tester",
        },
    )
    run_id = run["run_id"]
    failed_case = None
    for case_id, result in zip(case_ids, RUN_RESULTS, strict=False):
        path = f"{qa}/runs/{run_id}/executions/{case_id}/finalize"
        if result == "failed":
            failed_case = case_id
            body = {
                "steps": [
                    {"index": 1, "result": "passed"},
                    {"index": 2, "result": "failed", "actual_result": "Nothing happened after the action"},
                ],
                "notes": f"{MARK} Sample failure.",
            }
        else:
            body = {"result": result, "notes": f"{MARK} Sample result."}
        api.call("POST", path, body)
    api.call("POST", f"{qa}/runs/{run_id}/complete", {})
    defect = None
    if failed_case:
        defect = api.call(
            "POST",
            f"{qa}/defects",
            {"run_id": run_id, "case_id": failed_case, "severity": "high", "tags": ["sample"]},
        )
    report = {
        "schema_version": "1",
        "project_id": pid,
        "suite": sample["suite"],
        "framework": sample["framework"],
        "environment": "staging",
        "repository": sample["repository"],
        "branch": "main",
        "commit_sha": commit,
        "workflow": {"conclusion": "success"},
        "results": [
            {"name": "test_loads", "status": "passed", "duration_ms": 120},
            {"name": "test_main_flow", "status": "passed", "duration_ms": 340},
            {"name": "test_edge_case", "status": "failed", "duration_ms": 80, "message": "AssertionError: sample"},
            {"name": "test_optional", "status": "skipped", "message": "not configured locally"},
        ],
        "metadata": {"seed": "sample"},
    }
    accepted = api.call("POST", "/v1/qa/reports", report, api_key=api_key, headers={"Idempotency-Key": f"seed-{pid}"})
    print(
        f"seeded {name}: {len(case_ids)} cases, plan {plan['plan_id']}, run {run_id}, "
        f"defect {defect['key'] if defect else '-'}, report {accepted.get('report_id')}"
    )
    return pid


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default=DEFAULT_API, help=f"local API base URL (default {DEFAULT_API})")
    parser.add_argument("--email", default="dev@example.com", help="e-mail address you sign in with locally")
    parser.add_argument("--user", help="development user id (default: derived from --email like mock sign-in)")
    args = parser.parse_args(argv)
    try:
        base = check_target(args.api)
        api = LocalApi(base, args.user or mock_user_id(args.email), args.email)
        listed = api.call("GET", "/v1/projects?include_archived=true&limit=200")
        existing = {p.get("name") for p in listed.get("items", [])}
        pending = [s for s in SAMPLES if f"{MARK} {s['name']}" not in existing]
        api_key = None
        if pending:
            created = api.call("POST", "/v1/api-keys", {"name": f"{MARK} QA seed reporter"})
            api_key = created["api_key"]
        for sample in SAMPLES:
            seed_project(api, sample, api_key or "", existing)
    except SeedError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Done. Sign in at http://localhost:5173 as {args.email} and open QA.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
