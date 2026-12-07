"""Every v0.4 dashboard route (Task Manager and Integration Engine) must be registered in the CDK HTTP API.

The v0.4 routes live in ``DASHBOARD_ROUTES_V4`` in ``amplify/pml/resources.ts``; this checks that list
against ``WORK_ROUTES`` and ``INTEGRATION_ROUTES`` in both directions, and that the public provider
webhook is registered outside the Cognito-protected dashboard lists.
"""

from __future__ import annotations

import re
from pathlib import Path

from dashboard.handler import ROUTES
from integrations.routes import INTEGRATION_ROUTES
from work.routes import WORK_ROUTES

RESOURCES = Path(__file__).resolve().parents[2] / "amplify" / "pml" / "resources.ts"
ROUTE_RE = re.compile(r"\[apigwv2\.HttpMethod\.([A-Z]+),\s*'([^']+)'\]")
WEBHOOK_PATH = "/v1/integrations/trello/webhooks/{connectionId}"


def _list_block(name: str) -> str:
    text = RESOURCES.read_text()
    match = re.search(rf"const {name}: Array<\[apigwv2\.HttpMethod, string\]> = \[(.*?)\n\];", text, re.S)
    assert match, f"{name} not found in {RESOURCES}"
    return match.group(1)


def _routes(name: str) -> list[str]:
    return [f"{method} {path}" for method, path in ROUTE_RE.findall(_list_block(name))]


V4_ROUTES = {**WORK_ROUTES, **INTEGRATION_ROUTES}


def test_v04_route_tables_are_merged_into_the_dashboard_handler():
    assert set(V4_ROUTES) <= set(ROUTES)
    assert not set(WORK_ROUTES) & set(INTEGRATION_ROUTES)


def test_every_v04_route_is_registered_in_cdk():
    registered = set(_routes("DASHBOARD_ROUTES_V4"))
    missing = sorted(set(V4_ROUTES) - registered)
    assert not missing, f"v0.4 routes missing from DASHBOARD_ROUTES_V4 in amplify/pml/resources.ts: {missing}"


def test_no_stale_or_duplicate_v04_cdk_routes():
    listed = _routes("DASHBOARD_ROUTES_V4")
    stale = sorted(set(listed) - set(V4_ROUTES))
    assert not stale, f"DASHBOARD_ROUTES_V4 entries without a v0.4 handler: {stale}"
    duplicates = sorted({r for r in listed if listed.count(r) > 1})
    assert not duplicates, f"duplicate DASHBOARD_ROUTES_V4 entries: {duplicates}"


def test_v04_routes_are_not_registered_twice_across_dashboard_lists():
    earlier = set(_routes("DASHBOARD_ROUTES")) | set(_routes("DASHBOARD_ROUTES_V3"))
    assert not earlier & set(V4_ROUTES)


def test_public_webhook_is_not_a_dashboard_route_and_is_registered_without_cognito():
    assert not any(key.endswith(WEBHOOK_PATH) for key in ROUTES)
    text = RESOURCES.read_text()
    assert f"const integrationWebhookPath = '{WEBHOOK_PATH}';" in text
    block = re.search(r"path: integrationWebhookPath,(.*?)\}\);", text, re.S)
    assert block, "integration webhook route registration not found"
    assert "HttpMethod.HEAD" in block.group(1) and "HttpMethod.POST" in block.group(1)
    assert "HttpNoneAuthorizer" in block.group(1)
    assert "jwt" not in block.group(1)
