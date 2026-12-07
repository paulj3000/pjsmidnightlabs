"""Every dashboard route (including the QA Manager's) must be registered in the CDK HTTP API."""

from __future__ import annotations

import re
from pathlib import Path

from dashboard.handler import ROUTES

RESOURCES = Path(__file__).resolve().parents[2] / "amplify" / "pml" / "resources.ts"


def _registered() -> set[str]:
    text = RESOURCES.read_text()
    found = re.findall(r"\[apigwv2\.HttpMethod\.([A-Z]+),\s*'([^']+)'\]", text)
    return {f"{method} {path}" for method, path in found}


def test_every_dashboard_route_is_registered_in_cdk():
    missing = sorted(set(ROUTES) - _registered())
    assert not missing, f"routes missing from amplify/pml/resources.ts: {missing}"


def test_no_stale_cdk_routes():
    stale = sorted(_registered() - set(ROUTES))
    assert not stale, f"CDK routes without a handler: {stale}"
