"""v0.5.1: hosts report how each local resource limit is enforced; the server stores and shows it."""

from __future__ import annotations

from hosts.facts import RESOURCE_LIMITS, validate_heartbeat, validate_registration
from orch_helpers import get_host, heartbeat, host_facts, register_host

ALL_ENFORCED = dict.fromkeys(RESOURCE_LIMITS, "enforced")


def test_heartbeat_stores_resource_enforcement_and_isolation(aws):
    host = register_host()
    report = {
        **ALL_ENFORCED,
        "memory": "unavailable",
        "cpu": "not_configured",
        "max_artifact_bytes": "unsupported",
    }
    status, data = heartbeat(host["credential"], resource_enforcement=report, isolation="rlimit")
    assert status == 200, data
    detail = get_host(host["host_id"])
    assert detail["resource_enforcement"] == report
    assert detail["isolation"] == "rlimit"


def test_unknown_limits_and_statuses_are_ignored_not_rejected(aws):
    host = register_host()
    status, data = heartbeat(
        host["credential"],
        resource_enforcement={"memory": "enforced", "gpu": "enforced", "cpu": "partially", "disk": 3},
        isolation="firecracker",
    )
    assert status == 200, data
    detail = get_host(host["host_id"])
    assert detail["resource_enforcement"] == {"memory": "enforced"}
    assert detail["isolation"] == "none"


def test_resource_enforcement_must_be_an_object(aws):
    host = register_host()
    assert heartbeat(host["credential"], resource_enforcement=["memory"])[0] == 422
    # Unknown top-level fields are still refused (privacy: usernames, paths, IPs are never stored).
    assert heartbeat(host["credential"], resource_limits_raw={"memory": 1})[0] == 422


def test_registration_accepts_resource_facts():
    facts = validate_registration(
        {**host_facts(), "resource_enforcement": {"max_duration": "enforced"}, "isolation": "systemd_scope"}
    )
    assert facts["resource_enforcement"] == {"max_duration": "enforced"} and facts["isolation"] == "systemd_scope"


def test_hosts_without_the_facts_read_as_empty(aws):
    host = register_host()
    assert heartbeat(host["credential"])[0] == 200
    detail = get_host(host["host_id"])
    assert detail["resource_enforcement"] == {} and detail["isolation"] is None
    assert "resource_enforcement" not in validate_heartbeat({"cpu_percent": 1})
