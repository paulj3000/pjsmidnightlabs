"""v0.6 AI context retrieval and knowledge base: tenant isolation (including manipulated ids and cursors), size
budgeting, provenance, redaction; knowledge CRUD and keyword search."""

from __future__ import annotations

import json

import pytest
from work_helpers import create_project, create_task

from accounts.service import find_account_id_for_user
from ai_api import handler as ai_handler
from ai_engine import context, features, knowledge
from ai_engine.builtin import PROJECT_BRIEF
from ai_engine.features import ContextItem, ContextNeed, FeatureSpec, PromptTemplate
from ai_engine.testing import enable_simulated
from backend_helpers import api_event, body, dash
from shared.errors import ApiError
from shared.pagination import encode_cursor

SECRET = "ghp_" + "c" * 36
KB = "/v1/ai/projects/{projectId}/knowledge"


def call(route_key, sub="user-a", **kw):
    resp = ai_handler.handler(api_event(route_key, sub, **kw), None)
    return resp["statusCode"], body(resp)


def account(sub):
    dash("GET /v1/account", sub)
    return find_account_id_for_user(sub)


@pytest.fixture
def two_tenants(aws, monkeypatch):
    monkeypatch.setenv("PML_AI_ENABLED", "true")
    a, b = account("user-a"), account("user-b")
    pa = create_project()
    pb = create_project("user-b")
    create_task(pa, title=f"Rotate token {SECRET} owner@example.com")
    create_task(pb, "user-b", title="Tenant B confidential task")
    enable_simulated(a)
    enable_simulated(b)
    return {"a": a, "b": b, "pa": pa, "pb": pb}


def doc(t, sub="user-a", project=None, **fields):
    payload = {"title": "Release runbook", "kind": "runbook", "content": "Deploy with blue green. Rollback plan."}
    payload.update(fields)
    status, data = call(f"POST {KB}", sub, path_params={"projectId": project or t["pa"]}, body=payload)
    assert status == 201, data
    return data["data"]


def test_context_is_scoped_redacted_and_has_provenance(two_tenants):
    t = two_tenants
    bundle = context.build(t["a"], t["pa"], PROJECT_BRIEF, {})
    text = json.dumps([b.items[i].data for b in bundle.blocks for i in range(len(b.items))], default=str)
    assert SECRET not in text and "owner@example.com" not in text
    assert "Tenant B" not in text
    prov = bundle.provenance()
    assert prov and all(p["project_id"] == t["pa"] and p["retrieved_at"] for p in prov)
    assert any(p["ref"].startswith("task:tsk_") for p in prov)


@pytest.mark.parametrize("who", ["foreign", "bogus", "malformed"])
def test_foreign_or_manipulated_project_ids_never_leak(two_tenants, who):
    t = two_tenants
    pid = {"foreign": t["pb"], "bogus": "prj_" + "0" * 26, "malformed": "prj_../../ACCT#x"}[who]
    with pytest.raises(ApiError) as exc:
        context.build(t["a"], pid, PROJECT_BRIEF, {})
    assert exc.value.status == 404
    status, data = call("POST /v1/ai/runs", body={"feature": "engine.project_brief", "project_id": pid, "input": {}})
    assert status == 404, data
    assert "Tenant B" not in json.dumps(data)


def test_context_builder_gets_the_authenticated_account_only(two_tenants):
    seen = []

    def builder(req):
        seen.append(req.account_id)
        return [
            ContextItem("note:1", "note", "test", {"text": f"key {SECRET}"}),
            ContextItem("bad ref with spaces", "note", "test", {"text": "dropped"}),
        ]

    spec = FeatureSpec(
        name="test.builder",
        title="Builder",
        input_schema={"type": "object", "additionalProperties": False, "properties": {}},
        output_schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "summary": {"type": "string"},
                "evidence_refs": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["summary", "evidence_refs"],
        },
        prompt=PromptTemplate("test.builder", "1", "s", "t"),
        requires_project=False,
        context_builder=builder,
        simulated_output=lambda sim: {"summary": "ok", "evidence_refs": list(sim.refs)},
    )
    features.register_feature(spec)
    try:
        status, data = call("POST /v1/ai/runs", body={"feature": "test.builder", "input": {}})
        assert status in (200, 202), data
        run = data["data"]
        assert run["status"] == "succeeded" and run["output"]["evidence_refs"] == ["note:1"]
        assert seen == [two_tenants["a"]]
        status, b = call("GET /v1/ai/runs/{runId}/body", path_params={"runId": run["run_id"]})
        assert SECRET not in json.dumps(b)
    finally:
        features.unregister_feature("test.builder")


def test_size_budget_drops_items_and_marks_truncation(two_tenants):
    t = two_tenants
    for i in range(30):
        create_task(t["pa"], title=f"Task number {i} " + "x" * 150, description="d" * 2000)
    spec = FeatureSpec(
        name="test.small",
        title="Small",
        input_schema={"type": "object", "additionalProperties": False, "properties": {}},
        output_schema=PROJECT_BRIEF.output_schema,
        prompt=PromptTemplate("test.small", "1", "s", "t"),
        context=(ContextNeed("project"), ContextNeed("tasks", limit=100)),
        max_context_tokens=1500,
    )
    bundle = context.build(t["a"], t["pa"], spec, {})
    assert bundle.truncated_for_size is True
    tasks = next(b for b in bundle.blocks if b.kind == "tasks")
    assert tasks.truncated and 0 < len(tasks.items) < 31
    assert sum(context.estimate_tokens(i.data) + 8 for b in bundle.blocks for i in b.items) <= 1500


def _facts_builder(req):
    return [ContextItem(f"fact:{i}", "fact", "test", {"metric": i, "text": "f" * 200}) for i in range(3)]


def _priority_spec(name, *, builder_priority=None, tasks_priority=None, project_required=True, budget=2500):
    extra = {} if builder_priority is None else {"context_builder_priority": builder_priority}
    tasks = ContextNeed("tasks", limit=100, priority=tasks_priority)
    return FeatureSpec(
        name=name,
        title="Priority",
        input_schema={"type": "object", "additionalProperties": False, "properties": {}},
        output_schema=PROJECT_BRIEF.output_schema,
        prompt=PromptTemplate(name, "1", "s", "t"),
        context=(ContextNeed("project", required=project_required), tasks),
        context_builder=_facts_builder,
        max_context_tokens=budget,
        **extra,
    )


def _many_tasks(t):
    for i in range(30):
        create_task(t["pa"], title=f"Task number {i} " + "x" * 150, description="d" * 2000)


def test_context_builder_block_with_declared_priority_survives_truncation(two_tenants):
    """A feature-declared builder priority keeps its (small, high-value) facts; lower-priority needs go first."""
    t = two_tenants
    _many_tasks(t)
    bundle = context.build(t["a"], t["pa"], _priority_spec("test.prio", builder_priority=90), {})
    blocks = {b.kind: b for b in bundle.blocks}
    assert bundle.truncated_for_size is True
    assert [i.ref for i in blocks["feature"].items] == ["fact:0", "fact:1", "fact:2"]
    assert blocks["feature"].truncated is False
    assert blocks["tasks"].truncated and len(blocks["tasks"].items) < 31
    assert blocks["project"].items and blocks["project"].truncated is False
    # data blocks keep their declared order in the prompt (only the truncation order changes)
    assert [b.kind for b in bundle.blocks] == ["project", "tasks", "feature"]


def test_context_need_priority_and_required_needs_are_truncated_last(two_tenants):
    t = two_tenants
    _many_tasks(t)
    # an explicit need priority above the builder's: the builder block is truncated first
    bundle = context.build(t["a"], t["pa"], _priority_spec("test.prio2", builder_priority=60, tasks_priority=70), {})
    blocks = {b.kind: b for b in bundle.blocks}
    assert blocks["feature"].items == [] and blocks["feature"].truncated
    # required needs are always kept longest, whatever priority the builder declares
    full = context.build(t["a"], t["pa"], _priority_spec("test.prio3", budget=200000), {})
    project = next(b for b in full.blocks if b.kind == "project")
    project_tokens = sum(context.estimate_tokens(i.data) + 8 for i in project.items)
    tiny = _priority_spec("test.prio3", builder_priority=100, budget=project_tokens + 10)
    bundle = context.build(t["a"], t["pa"], tiny, {})
    blocks = {b.kind: b for b in bundle.blocks}
    assert blocks["tasks"].items == [] and blocks["feature"].items == []
    assert blocks["project"].items  # required: the last thing to go


def test_default_builder_priority_keeps_the_previous_truncation_order(two_tenants):
    """Backward compatible: without a declared priority the builder block (listed last) is truncated first."""
    t = two_tenants
    _many_tasks(t)
    bundle = context.build(t["a"], t["pa"], _priority_spec("test.prio4", project_required=False), {})
    blocks = {b.kind: b for b in bundle.blocks}
    assert blocks["feature"].items == [] and blocks["feature"].truncated


@pytest.mark.parametrize("bad", [-1, 101, "high", 1.5])
def test_context_priority_is_validated(bad):
    with pytest.raises(ValueError):
        features.validate_spec(_priority_spec("test.bad", builder_priority=bad))
    with pytest.raises(ValueError):
        features.validate_spec(_priority_spec("test.bad", tasks_priority=bad))


# ---------------------------------------------------------------- knowledge base


def test_knowledge_crud_search_and_redaction(two_tenants):
    t = two_tenants
    created = doc(t, content=f"Blue green deploys. Token {SECRET}. Rollback within ten minutes.")
    assert created["doc_id"].startswith("kdoc_") and created["untrusted"] is True
    assert SECRET not in created["content"]  # redacted at ingest
    doc(t, title="Coding standards", kind="standards", content="Use type hints. Review every change.")
    status, data = call(f"GET {KB}", path_params={"projectId": t["pa"]}, query={"q": "rollback deploy"})
    assert status == 200 and data["data"]["items"][0]["doc_id"] == created["doc_id"]
    path = {"projectId": t["pa"], "docId": created["doc_id"]}
    status, data = call(f"PUT {KB}/{{docId}}", path_params=path, body={"title": "Runbook v2", "version": 1})
    assert status == 200 and data["data"]["version"] == 2
    status, data = call(f"PUT {KB}/{{docId}}", path_params=path, body={"title": "stale", "version": 1})
    assert status == 409
    hits = knowledge.search(t["a"], t["pa"], "rollback")
    assert hits and "excerpt" in hits[0] and SECRET not in hits[0]["excerpt"]
    status, _ = call(f"DELETE {KB}/{{docId}}", path_params=path)
    assert status == 200
    status, _ = call(f"GET {KB}/{{docId}}", path_params=path)
    assert status == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "", "content": "x"},
        {"title": "t", "content": ""},
        {"title": "t", "content": "x" * (48 * 1024 + 1)},
        {"title": "t", "content": "x", "kind": "binary"},
        {"title": "t", "content": "x", "source": {"type": "github", "url": "http://insecure"}},
        {"title": "t", "content": "x", "source": {"type": "github", "commit_sha": "NOTHEX"}},
        {"title": "t", "content": "x", "account_id": "acct_other"},
    ],
)
def test_knowledge_validation(two_tenants, payload):
    status, data = call(f"POST {KB}", path_params={"projectId": two_tenants["pa"]}, body=payload)
    assert status in (400, 422), data


def test_knowledge_is_tenant_isolated_including_ids_and_cursors(two_tenants):
    t = two_tenants
    mine = doc(t)
    theirs = doc(t, "user-b", project=t["pb"], title="B secret plan", content="Tenant B confidential roadmap")
    # foreign project, foreign doc id, doc id under my project, manipulated ids
    for project, doc_id in (
        (t["pb"], theirs["doc_id"]),
        (t["pa"], theirs["doc_id"]),
        (t["pa"], "kdoc_../../x"),
        (t["pa"], "DOC#" + theirs["doc_id"]),
    ):
        status, data = call(f"GET {KB}/{{docId}}", path_params={"projectId": project, "docId": doc_id})
        assert status == 404 and "confidential" not in json.dumps(data)
        status, _ = call(
            f"PUT {KB}/{{docId}}", path_params={"projectId": project, "docId": doc_id}, body={"title": "x"}
        )
        assert status == 404
        status, _ = call(f"DELETE {KB}/{{docId}}", path_params={"projectId": project, "docId": doc_id})
        assert status == 404
    status, _ = call(f"GET {KB}", path_params={"projectId": t["pb"]})
    assert status == 404
    status, _ = call(f"POST {KB}", path_params={"projectId": t["pb"]}, body={"title": "x", "content": "y"})
    assert status == 404
    assert knowledge.search(t["a"], t["pa"], "confidential roadmap") == []
    # a cursor crafted to point at another tenant's key is rejected or confined to the caller's partition
    for raw in (
        {"pk": f"ACCT#{t['b']}#AIKB#{t['pb']}", "sk": "DOC#" + theirs["doc_id"]},
        theirs["doc_id"][5:],
        "not-a-ulid",
    ):
        cursor = encode_cursor("kdoc", raw)
        status, data = call(f"GET {KB}", path_params={"projectId": t["pa"]}, query={"cursor": cursor})
        assert status in (200, 400), data
        assert "confidential" not in json.dumps(data) and theirs["doc_id"] not in json.dumps(data)
    status, data = call(f"GET {KB}", path_params={"projectId": t["pa"]})
    assert [d["doc_id"] for d in data["data"]["items"]] == [mine["doc_id"]]


def test_run_ids_and_cursors_cannot_cross_tenants(two_tenants):
    t = two_tenants
    status, data = call("POST /v1/ai/runs", "user-b", body={"feature": "engine.smoke_test", "input": {}})
    assert status in (200, 202), data
    theirs = data["data"]["run_id"]
    for key in ("GET /v1/ai/runs/{runId}", "GET /v1/ai/runs/{runId}/body"):
        for run_id in (theirs, theirs.upper(), "airun_../x", f"ACCT#{t['b']}#AIRUN"):
            status, data = call(key, path_params={"runId": run_id})
            assert status == 404, (key, run_id)
    for raw in (theirs[6:], {"pk": f"ACCT#{t['b']}#AIRUN", "sk": f"RUN#{theirs}"}, "zz"):
        cursor = encode_cursor("airun", raw)
        status, data = call("GET /v1/ai/runs", query={"cursor": cursor})
        assert status in (200, 400)
        assert theirs not in json.dumps(data)
    status, data = call("GET /v1/ai/runs")
    assert data["data"]["items"] == []
    status, data = call("GET /v1/ai/usage")
    assert data["data"]["items"] == []
