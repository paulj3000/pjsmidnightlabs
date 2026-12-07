"""The frontend's hand-copied orchestrator constants (frontend/src/components/orchestrator/constants.ts) must match
the backend. The rule pages fetch the catalogue from GET /v1/rules/catalogue; the copy is only their fallback."""

from __future__ import annotations

import re
from pathlib import Path

CONSTANTS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "components" / "orchestrator" / "constants.ts"


def _source() -> str:
    return CONSTANTS.read_text(encoding="utf-8")


def _string_array(name: str) -> list[str]:
    m = re.search(rf"(?:export )?const {name}[^=]*=\s*\[(.*?)\]", _source(), re.S)
    assert m, name
    return re.findall(r"'([^']+)'", m.group(1))


def _object_keys(name: str) -> list[str]:
    m = re.search(rf"export const {name}[^=]*=\s*\{{(.*?)\n\}}", _source(), re.S)
    assert m, name
    return re.findall(r"^\s{2}'?([a-z_.]+)'?:", m.group(1), re.M)


def test_job_constants_match_execution_common():
    from execution import common, jobs
    from execution.dispatch import DISPATCHABLE

    assert _string_array("PROMPT_VARIABLES") == list(common.PROMPT_VARIABLES)
    assert set(_string_array("RETRYABLE_STATUSES")) == set(common.RETRYABLE_STATUSES)
    assert set(_string_array("LEASED_STATUSES")) == set(common.LEASED_STATUSES)
    assert set(_string_array("DISPATCHABLE_STATUSES")) == set(DISPATCHABLE)
    assert set(_string_array("RESCHEDULABLE_STATUSES")) == set(jobs.EDITABLE_STATUSES)
    # cancel_job: leased → cancelling (already cancelling is a no-op); otherwise a direct → cancelled transition,
    # except recovery_required, which is resolved through reconcile.
    direct = {s for s in common.JOB_STATUSES if "cancelled" in common.JOB_TRANSITIONS[s]}
    cancellable = (direct | set(common.LEASED_STATUSES)) - {"cancelling", "recovery_required"}
    assert set(_string_array("CANCELLABLE_STATUSES")) == cancellable
    assert _object_keys("PROMPT_KINDS") == list(common.PROMPT_KINDS)
    assert _object_keys("RECONCILE_RESOLUTIONS") == list(common.RECONCILE_RESOLUTIONS)


def test_fallback_rule_catalogue_and_notification_types_match():
    from notifications.store import NOTIFICATION_TYPES
    from rules import catalogue

    assert _string_array("NOTIFICATION_TYPES") == list(NOTIFICATION_TYPES)
    assert _object_keys("RULE_TRIGGERS") == list(catalogue.TRIGGERS)
    assert _object_keys("RULE_ACTIONS") == list(catalogue.ACTIONS)
    assert _string_array("RECOMMENDABLE_STATUSES") == list(catalogue.RECOMMENDABLE_STATUSES)
    source = _source()
    for name, spec in catalogue.TRIGGERS.items():
        label = re.escape(spec["label"])
        conditions = ", ".join(f"'{c}'" for c in spec["conditions"])
        assert re.search(rf"'{re.escape(name)}': \{{ label: '{label}', conditions: \[{conditions}\] \}}", source), name
    for name, spec in catalogue.ACTIONS.items():
        block = re.search(rf"\n  {name}: \{{(.*?)\n  \}},", source, re.S)
        assert block, name
        assert f"label: '{spec['label']}'" in block.group(1)
        assert f"automatic: {'true' if spec['automatic'] else 'false'}" in block.group(1)
        assert re.findall(r"([a-z_]+): \{ type:", block.group(1)) == list(spec["parameters"]), name
