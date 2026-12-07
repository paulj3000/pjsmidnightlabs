"""Every v0.5 route must be registered in the CDK HTTP API, and the scheduled entry points must exist.

* Dashboard routes (``execution.routes.V5_ROUTES``) live in ``DASHBOARD_ROUTES_V5`` in
  ``amplify/pml/resources.ts`` (Cognito JWT, shared dashboard integration); checked in both directions.
* Host-facing routes (``orchestrator_api.handler.ROUTES``) live in ``ORCHESTRATOR_ROUTES`` (no Cognito
  authorizer: host credential auth happens in code) and must never be dashboard routes.
* The EventBridge targets named in resources.ts resolve to callables that accept ``(event, context)``.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

from dashboard.handler import ROUTES
from execution.routes import V5_ROUTES
from orchestrator_api.handler import ROUTES as ORCHESTRATOR_ROUTES

RESOURCES = Path(__file__).resolve().parents[2] / "amplify" / "pml" / "resources.ts"
ROUTE_RE = re.compile(r"\[apigwv2\.HttpMethod\.([A-Z]+),\s*'([^']+)'\]")


def _text() -> str:
    return RESOURCES.read_text()


def _list_block(name: str) -> str:
    match = re.search(rf"const {name}: Array<\[apigwv2\.HttpMethod, string\]> = \[(.*?)\n\];", _text(), re.S)
    assert match, f"{name} not found in {RESOURCES}"
    return match.group(1)


def _routes(name: str) -> list[str]:
    return [f"{method} {path}" for method, path in ROUTE_RE.findall(_list_block(name))]


def _orchestrator_cdk_routes() -> list[str]:
    match = re.search(r"const ORCHESTRATOR_ROUTES: readonly string\[\] = \[(.*?)\n\];", _text(), re.S)
    assert match, "ORCHESTRATOR_ROUTES not found in resources.ts"
    return re.findall(r"'([A-Z]+ /[^']+)'", match.group(1))


def _handler_of(function_id: str) -> str:
    match = re.search(rf"makeFunction\('{function_id}',.*?handler: '([^']+)'", _text(), re.S)
    assert match, f"{function_id} not found in resources.ts"
    return match.group(1)


def test_v05_routes_are_merged_into_the_dashboard_handler():
    assert set(V5_ROUTES) <= set(ROUTES)


def test_every_v05_route_is_registered_in_cdk():
    missing = sorted(set(V5_ROUTES) - set(_routes("DASHBOARD_ROUTES_V5")))
    assert not missing, f"v0.5 routes missing from DASHBOARD_ROUTES_V5 in amplify/pml/resources.ts: {missing}"


def test_no_stale_or_duplicate_v05_cdk_routes():
    listed = _routes("DASHBOARD_ROUTES_V5")
    stale = sorted(set(listed) - set(V5_ROUTES))
    assert not stale, f"DASHBOARD_ROUTES_V5 entries without a v0.5 handler: {stale}"
    duplicates = sorted({r for r in listed if listed.count(r) > 1})
    assert not duplicates, f"duplicate DASHBOARD_ROUTES_V5 entries: {duplicates}"


def test_v05_routes_are_not_registered_twice_across_dashboard_lists():
    earlier = set()
    for name in ("DASHBOARD_ROUTES", "DASHBOARD_ROUTES_V3", "DASHBOARD_ROUTES_V4"):
        earlier |= set(_routes(name))
    assert not earlier & set(V5_ROUTES)


def test_literal_segments_sit_beside_their_parameter_routes():
    """HTTP APIs prefer literal segments, so these literals are reachable next to the ``{id}`` routes."""
    listed = set(_routes("DASHBOARD_ROUTES_V5")) | set(ROUTES)
    for literal, parameter in [
        ("GET /v1/jobs/overview", "GET /v1/jobs/{jobId}"),
        ("GET /v1/rules/catalogue", "GET /v1/rules/{ruleId}"),
        ("GET /v1/hosts/enrollment-tokens", "GET /v1/hosts/{hostId}"),
        ("GET /v1/notifications/preferences", "GET /v1/notifications"),
        ("POST /v1/notifications/read-all", "POST /v1/notifications/{notificationId}/read"),
    ]:
        assert literal in listed and parameter in listed


def test_orchestrator_routes_are_registered_without_cognito_and_are_not_dashboard_routes():
    cdk = _orchestrator_cdk_routes()
    assert sorted(cdk) == sorted(ORCHESTRATOR_ROUTES)
    assert len(cdk) == len(set(cdk))
    assert all(key.split(" ", 1)[1].startswith("/v1/orchestrator/") for key in cdk)
    assert not set(ORCHESTRATOR_ROUTES) & set(ROUTES)
    assert not any(path.startswith("/v1/orchestrator") for _method, path in ROUTE_RE.findall(_text()))
    block = re.search(r"for \(const routeKey of ORCHESTRATOR_ROUTES\) \{(.*?)\n    \}", _text(), re.S)
    assert block, "orchestrator route registration loop not found"
    assert "HttpNoneAuthorizer" in block.group(1)
    assert "jwt" not in block.group(1)
    assert _handler_of("OrchestratorApiFunction") == "orchestrator_api.handler.handler"


def test_scheduled_entry_points_exist_and_accept_event_and_context():
    for function_id in ("ExecutionMaintenanceFunction", "HostHealthFunction", "OrchestratorApiFunction"):
        module_name, _, attr = _handler_of(function_id).rpartition(".")
        fn = getattr(importlib.import_module(module_name), attr)
        assert callable(fn)
        assert fn.__code__.co_argcount >= 2, f"{function_id} handler must accept (event, context)"


def test_no_infrastructure_setting_enables_execution():
    text = _text()
    for flag in ("REMOTE_EXECUTION", "AUTOMATIC_DISPATCH", "EXECUTION_ENABLED", "HOST_EXECUTION"):
        assert flag not in text.upper().replace("'", ""), flag


def test_host_health_schedule_handler_ignores_the_eventbridge_event(aws):
    from hosts import health_schedule

    event = {"source": "aws.events", "detail-type": "Scheduled Event", "time": "2026-01-01T00:00:00Z"}
    assert health_schedule.handler(event, None) == {"checked": 0, "offline": 0}


def test_maintenance_handler_runs_with_an_eventbridge_event(aws):
    from execution import maintenance

    result = maintenance.handler({"source": "aws.events"}, None)
    # v0.5.1: the schedule also runs the workflow-rule processor (outbox replay, retries, reconciliation).
    assert set(result) == {"leases", "expired", "auto_dispatch", "rules"}
    assert not any(isinstance(v, dict) and "error" in v for v in result.values())
