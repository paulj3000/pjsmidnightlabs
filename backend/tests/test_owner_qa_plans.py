"""The owner QA plans in docs/qa import cleanly through the QA Manager's own JSON importer (POST .../cases/import).

The plans are documentation, but they are meant to be imported into a real account: a plan that the importer
rejects, or that marks anything as executed, would mislead the owner. Nothing here is ever recorded as passed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from qa_helpers import create_project, qa

DOCS = Path(__file__).resolve().parents[2] / "docs" / "qa"


def _cases(pid: str, tag: str) -> list[dict]:
    status, body = qa("GET", "/cases", pid, query={"tag": tag, "limit": 100})
    assert status == 200, body
    return body["data"]["items"]


@pytest.mark.parametrize(
    "file,prefix,areas,paid",
    [
        ("v0.6-owner-qa-plans.json", "qa-v06", 13, 2),
        ("v0.7-owner-qa-plans.json", "qa-v07", 12, 1),
    ],
)
def test_owner_qa_plan_imports_through_the_qa_importer(aws, file, prefix, areas, paid):
    content = (DOCS / file).read_text(encoding="utf-8")
    rows = json.loads(content)
    pid = create_project(name=f"Owner QA {prefix}")
    status, body = qa("POST", "/cases/import", pid, body={"format": "json", "content": content})
    assert status == 200, body
    data = body["data"]
    assert data["errors"] == [], data["errors"]
    assert (data["created"], data["updated"], data["skipped"]) == (len(rows), 0, 0)

    imported = _cases(pid, "owner-qa")
    assert len(imported) == len(rows)
    assert len(_cases(pid, "real-provider")) == paid
    for n in range(1, areas + 1):
        assert _cases(pid, f"{prefix}-{n:02d}"), f"no case for plan tag {prefix}-{n:02d}"
    for row in rows:
        # every case starts as "Not run" and nothing claims to have been executed or passed
        assert "Status until executed: Not run." in row["description"]
        assert "result" not in row and "status" not in row
        assert row["steps"] and all(s["instruction"] and s["expected_result"] for s in row["steps"])
        for part in ("Evidence to capture:", "Pass/fail criteria:", "Cleanup:"):
            assert part in row["description"], (row["title"], part)
    # importing never creates runs or executions
    status, runs = qa("GET", "/runs", pid)
    assert status == 200 and runs["data"]["items"] == []
