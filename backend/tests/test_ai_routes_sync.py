"""Three-way sync of the AI API routes (v0.6), like the CDK route-sync tests of the core API:

* the handler's explicit route table (``backend/ai_api/handler.py`` ``ROUTES``, which merges ``routes.py``,
  ``pm_routes.py``, ``qa_routes.py`` (v0.7) and ``coord_routes.py``),
* the CDK route list ``AI_ROUTES`` in ``amplify/ai/resources.ts`` (API Gateway only forwards listed routes), and
* the public contract ``docs/api/openapi.yaml`` (every ``/v1/ai`` path and method)

must list exactly the same routes, in both directions, without duplicates; and the only unauthenticated route
(``GET /v1/ai/health``) must be unauthenticated in all three places.
"""

from __future__ import annotations

import re
from pathlib import Path

from ai_api import coord_routes, pm_routes, qa_routes
from ai_api import handler as ai_handler
from ai_api import routes as engine_routes

ROOT = Path(__file__).resolve().parents[2]
RESOURCES = ROOT / "amplify" / "ai" / "resources.ts"
OPENAPI = ROOT / "docs" / "api" / "openapi.yaml"
CDK_ROUTE_RE = re.compile(r"\[apigwv2\.HttpMethod\.([A-Z]+),\s*'([^']+)',\s*'(jwt|none)'\]")
METHODS = ("get", "put", "post", "delete", "patch")


def cdk_routes() -> list[tuple[str, str]]:
    """``[(route_key, auth)]`` of ``AI_ROUTES`` (order and duplicates kept)."""
    text = RESOURCES.read_text()
    match = re.search(r"export const AI_ROUTES: ReadonlyArray<[^=]*> = \[(.*?)\n\];", text, re.S)
    assert match, f"AI_ROUTES not found in {RESOURCES}"
    return [(f"{m} {p}", auth) for m, p, auth in CDK_ROUTE_RE.findall(match.group(1))]


def openapi_routes() -> dict[str, bool]:
    """``{route_key: public}`` for every ``/v1/ai`` operation of the OpenAPI document (``public`` when the operation
    declares ``security: []``). Parsed by indentation: paths at 2 spaces, methods at 4, operation keys at 6."""
    out: dict[str, bool] = {}
    path: str | None = None
    current: str | None = None
    for line in OPENAPI.read_text().splitlines():
        if m := re.match(r"^  (/[^:\s]*):\s*$", line):
            path, current = m.group(1), None
            continue
        if re.match(r"^\S", line):  # a new top-level section ends the paths
            path, current = None, None
            continue
        if path is None or not path.startswith("/v1/ai"):
            continue
        if m := re.match(r"^    ([a-z]+):\s*$", line):
            if m.group(1) in METHODS:
                current = f"{m.group(1).upper()} {path}"
                assert current not in out, f"duplicate OpenAPI operation {current}"
                out[current] = False
            else:
                current = None
            continue
        if current and re.match(r"^      security:\s*\[\]\s*$", line):
            out[current] = True
    return out


def handler_routes() -> dict[str, bool]:
    """``{route_key: public}`` of the handler's explicit table."""
    return {key: not route.authenticated for key, route in ai_handler.ROUTES.items()}


def test_handler_table_merges_every_module_table():
    merged = set(engine_routes.ROUTES) | set(pm_routes.ROUTES) | set(qa_routes.ROUTES) | set(coord_routes.ROUTES)
    assert merged <= set(ai_handler.ROUTES)
    assert set(ai_handler.ROUTES) - merged == {"GET /v1/ai/health", "GET /v1/ai/status"}


def test_cdk_ai_routes_match_the_handler_in_both_directions():
    listed = [key for key, _ in cdk_routes()]
    assert listed, "no routes parsed from AI_ROUTES"
    duplicates = sorted({k for k in listed if listed.count(k) > 1})
    assert not duplicates, f"duplicate AI_ROUTES entries: {duplicates}"
    handler = set(handler_routes())
    missing = sorted(handler - set(listed))
    assert not missing, f"handler routes missing from AI_ROUTES in amplify/ai/resources.ts: {missing}"
    stale = sorted(set(listed) - handler)
    assert not stale, f"AI_ROUTES entries without a handler route: {stale}"


def test_openapi_documents_exactly_the_ai_routes():
    documented = openapi_routes()
    assert documented, "no /v1/ai operations parsed from docs/api/openapi.yaml"
    handler = set(handler_routes())
    missing = sorted(handler - set(documented))
    assert not missing, f"AI routes missing from docs/api/openapi.yaml: {missing}"
    stale = sorted(set(documented) - handler)
    assert not stale, f"docs/api/openapi.yaml documents AI routes the handler does not serve: {stale}"


def test_only_the_health_route_is_public_everywhere():
    public = {"GET /v1/ai/health"}
    assert {k for k, is_public in handler_routes().items() if is_public} == public
    assert {k for k, auth in cdk_routes() if auth == "none"} == public
    assert {k for k, is_public in openapi_routes().items() if is_public} == public


def test_the_parsers_detect_drift(tmp_path, monkeypatch):
    """The checks above are only as good as the parsers: a route removed from either file must be noticed."""
    resources = tmp_path / "resources.ts"
    resources.write_text(RESOURCES.read_text().replace("  [apigwv2.HttpMethod.PUT, '/v1/ai/policy', 'jwt'],\n", ""))
    openapi = tmp_path / "openapi.yaml"
    text = OPENAPI.read_text()
    start = text.index("  /v1/ai/command:\n")
    end = text.index("\n  /", start + 1) + 1
    openapi.write_text(text[:start] + text[end:])
    monkeypatch.setitem(globals(), "RESOURCES", resources)
    monkeypatch.setitem(globals(), "OPENAPI", openapi)
    assert "PUT /v1/ai/policy" not in {k for k, _ in cdk_routes()}
    assert "POST /v1/ai/command" not in openapi_routes()
    assert "GET /v1/ai/conversations" in openapi_routes()  # the next path is still parsed
