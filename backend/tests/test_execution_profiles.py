"""Agent and execution profiles: fixed command templates, parameter schemas, env allowlists, isolation."""

from __future__ import annotations

import pytest

from backend_helpers import dash
from execution_helpers import create_agent_profile, create_execution_profile
from orch_helpers import account_id_for, create_project


def _exec(body, sub="user-a"):
    return dash("POST /v1/execution-profiles", sub, body=body)


BASE = {"name": "Claude", "provider": "claude_code", "command_template": "claude_code_print"}


def test_create_and_read_execution_profile(aws):
    status, data = _exec({**BASE, "parameters": {"model": "sonnet", "max_turns": 20, "allowed_tools": ["Read"]}})
    assert status == 201, data
    profile = data["data"]
    assert profile["parameters"] == {"model": "sonnet", "max_turns": 20, "allowed_tools": ["Read"]}
    assert profile["version"] == 1 and profile["max_output_bytes"] == 1024 * 1024
    status, data = dash(
        "GET /v1/execution-profiles/{executionProfileId}",
        "user-a",
        path_params={"executionProfileId": profile["execution_profile_id"]},
    )
    assert status == 200 and data["data"]["name"] == "Claude"
    assert [p["execution_profile_id"] for p in dash("GET /v1/execution-profiles")[1]["data"]["items"]] == [
        profile["execution_profile_id"]
    ]


@pytest.mark.parametrize(
    "body",
    [
        {**BASE, "command": "claude -p hi"},
        {**BASE, "args": ["--dangerously-skip-permissions"]},
        {**BASE, "shell": "/bin/bash"},
        {**BASE, "parameters": {"flags": "--dangerously-skip-permissions"}},
        {**BASE, "parameters": {"permission_mode": "bypassPermissions"}},
        {**BASE, "parameters": {"model": "--dangerously-skip-permissions"}},
        {**BASE, "parameters": {"allowed_tools": ["Bash; rm -rf /"]}},
        {**BASE, "parameters": {"sandbox": "workspace-write"}},  # not a parameter of this template
        {
            "name": "Codex",
            "provider": "codex",
            "command_template": "codex_exec",
            "parameters": {"sandbox": "danger-full-access"},
        },
        {**BASE, "command_template": "codex_exec"},
        {**BASE, "command_template": "bash"},
        {**BASE, "provider": "shell"},
        {**BASE, "env_allowlist": ["AWS_SECRET_ACCESS_KEY"]},
        {**BASE, "env_allowlist": ["lower_case"]},
        {**BASE, "max_duration_seconds": 10},
    ],
)
def test_arbitrary_commands_and_invalid_parameters_are_rejected(aws, body):
    status, data = _exec(body)
    assert status == 422, (body, data)


def test_copilot_requires_acknowledgement(aws):
    body = {"name": "Copilot", "provider": "copilot_cli", "command_template": "copilot_prompt"}
    status, data = _exec(body)
    assert status == 422 and data["error"]["details"][0]["field"] == "acknowledge_unverified"
    status, data = _exec({**body, "acknowledge_unverified": True})
    assert status == 201 and data["data"]["unverified"] is True


def test_codex_sandbox_and_patch_with_versioning(aws):
    status, data = _exec(
        {"name": "Codex", "provider": "codex", "command_template": "codex_exec", "parameters": {"sandbox": "read-only"}}
    )
    assert status == 201
    pid = data["data"]["execution_profile_id"]
    path = {"executionProfileId": pid}
    status, data = dash(
        "PATCH /v1/execution-profiles/{executionProfileId}",
        "user-a",
        path_params=path,
        body={"parameters": {"sandbox": "workspace-write"}, "expected_version": 1},
    )
    assert status == 200 and data["data"]["version"] == 2
    status, data = dash(
        "PATCH /v1/execution-profiles/{executionProfileId}",
        "user-a",
        path_params=path,
        body={"name": "x", "expected_version": 1},
    )
    assert status == 409 and data["error"]["code"] == "version_conflict"
    status, data = dash(
        "PATCH /v1/execution-profiles/{executionProfileId}", "user-a", path_params=path, body={"command": "ls"}
    )
    assert status == 422


def test_agent_profile_validation(aws):
    project_id = create_project("user-a")
    execution = create_execution_profile()
    agent = create_agent_profile(
        "user-a",
        project_id,
        execution["execution_profile_id"],
        env_refs=["GITHUB_TOKEN_REF"],
        capabilities=["python", "react"],
        max_cost_usd=2.5,
    )
    assert agent["enabled"] is True and agent["approval_policy"] == "always"
    assert agent["env_refs"] == ["GITHUB_TOKEN_REF"] and agent["max_cost_usd"] == 2.5
    bad = [
        {"repositories": ["not a repo"]},
        {"repositories": ["../etc/passwd"]},
        {"env_refs": ["PML_HOST_CREDENTIAL"]},
        {"provider": "codex"},  # execution profile uses another provider
        {"role": "root"},
        {"command": "ls"},
        {"host_id": "hst_" + "0" * 26},
        {"project_ids": ["prj_" + "0" * 26]},
        {"reporting_agent_id": "bob"},
        {"max_concurrent": 0},
    ]
    for extra in bad:
        payload = {
            "name": "Bad",
            "provider": "simulated",
            "execution_profile_id": execution["execution_profile_id"],
            **extra,
        }
        status, data = dash("POST /v1/agent-profiles", "user-a", body=payload)
        assert status == 422, (extra, data)


def test_agent_profile_patch_and_filters(aws):
    project_id = create_project("user-a")
    execution = create_execution_profile()
    agent = create_agent_profile("user-a", project_id, execution["execution_profile_id"])
    path = {"agentProfileId": agent["agent_profile_id"]}
    status, data = dash(
        "PATCH /v1/agent-profiles/{agentProfileId}", "user-a", path_params=path, body={"enabled": False, "model": None}
    )
    assert status == 200 and data["data"]["enabled"] is False and data["data"]["version"] == 2
    items = dash("GET /v1/agent-profiles", "user-a", query={"project_id": project_id})[1]["data"]["items"]
    assert [i["agent_profile_id"] for i in items] == [agent["agent_profile_id"]]
    assert dash("GET /v1/agent-profiles", "user-a", query={"enabled": "true"})[1]["data"]["items"] == []


def test_profiles_are_isolated_per_account(aws):
    project_id = create_project("user-a")
    execution = create_execution_profile()
    agent = create_agent_profile("user-a", project_id, execution["execution_profile_id"])
    account_id_for("user-b")
    for route, key, value in (
        ("GET /v1/agent-profiles/{agentProfileId}", "agentProfileId", agent["agent_profile_id"]),
        ("PATCH /v1/agent-profiles/{agentProfileId}", "agentProfileId", agent["agent_profile_id"]),
        ("GET /v1/execution-profiles/{executionProfileId}", "executionProfileId", execution["execution_profile_id"]),
        (
            "PATCH /v1/execution-profiles/{executionProfileId}",
            "executionProfileId",
            execution["execution_profile_id"],
        ),
    ):
        kw = {"body": {"name": "stolen"}} if route.startswith("PATCH") else {}
        status, _ = dash(route, "user-b", path_params={key: value}, **kw)
        assert status == 404, route
        status, _ = dash(route, "user-a", path_params={key: "garbage"}, **kw)
        assert status == 404, route
    assert dash("GET /v1/agent-profiles", "user-b")[1]["data"]["items"] == []
    assert dash("GET /v1/execution-profiles", "user-b")[1]["data"]["items"] == []
    # user-b cannot reference user-a's execution profile or project.
    status, _ = dash(
        "POST /v1/agent-profiles",
        "user-b",
        body={"name": "x", "provider": "simulated", "execution_profile_id": execution["execution_profile_id"]},
    )
    assert status == 422
    status, _ = dash(
        "POST /v1/agent-profiles", "user-b", body={"name": "x", "provider": "simulated", "project_ids": [project_id]}
    )
    assert status == 422
