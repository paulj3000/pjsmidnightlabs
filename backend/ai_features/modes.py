"""AI operating modes (v0.6, spec section 26): the ONE place that decides whether a recommendation may be approved,
applied or auto-applied. Used by the Recommendation Center API, the recommendation store and the AI worker
(``on_result`` hooks of features). See docs/ai/operating-modes.md.

* ``advisory`` (default): recommendations are informational. No approval, no apply, no auto-apply.
* ``assisted``: an authorized (signed-in account) user approves a recommendation and then applies it.
* ``policy``: as assisted, plus auto-apply of recommendations that match an owner-enabled policy rule. Only
  low-impact rules exist (``AUTO_APPLY_RULES``: draft task creation, internal report, owner notification). High and
  irreversible recommendations, execution jobs, cancellations, external synchronization and everything else always
  need a person.

Policies are stored next to the AI settings (``ACCT#<a>#AI`` / ``RECPOLICY``), versioned and audited. Nothing in this
module (or any AI setting) can change Orchestrator settings: remote execution, approvals, WIP limits, budgets and the
emergency stop are owned by ``execution.settings`` and are never written here.
"""

from __future__ import annotations

from typing import Any

from botocore.exceptions import ClientError

from shared import db
from shared.errors import ApiError, bad_request, conflict, validation_error
from shared.timeutil import now_iso

POLICY_SK = "RECPOLICY"
MODES = ("advisory", "assisted", "policy")
# Owner-selectable auto-apply rules. Each is narrow and low impact by construction (see ``matching_rule``).
AUTO_APPLY_RULES = {
    "draft_task": "Create a draft (backlog) task proposed by AI.",
    "internal_report": "File an informational AI report (no platform change).",
    "owner_notification": "Send an in-app notification to the owner.",
}
POLICY_ACTOR = "ai-policy"


def _partition(account_id: str) -> str:
    from ai_engine.settings import partition

    return partition(account_id)


def account_mode(account_id: str) -> str:
    from ai_engine.settings import get_settings

    mode = str(get_settings(account_id).get("mode") or "advisory")
    return mode if mode in MODES else "advisory"


def get_policy(account_id: str) -> dict[str, Any]:
    item = (
        db.platform_table()
        .get_item(Key={"pk": _partition(account_id), "sk": POLICY_SK}, ConsistentRead=True)
        .get("Item")
    )
    if item and item.get("account_id") != account_id:
        item = None
    rules = [r for r in (item or {}).get("auto_apply") or [] if r in AUTO_APPLY_RULES]
    return {
        "auto_apply": rules,
        "available_rules": [{"rule": k, "description": v} for k, v in AUTO_APPLY_RULES.items()],
        "version": int((item or {}).get("version") or 0),
        "updated_at": (item or {}).get("updated_at"),
        "updated_by": (item or {}).get("updated_by"),
        "note": "Auto-apply happens only in policy mode, only for low-impact recommendations matching an enabled "
        "rule. High-impact and irreversible actions, execution jobs, cancellations and external synchronization "
        "always need a person; Orchestrator approvals, WIP limits, budgets and the emergency stop still apply.",
    }


def update_policy(account_id: str, payload: Any, actor: str) -> dict[str, Any]:
    if not isinstance(payload, dict) or set(payload) - {"auto_apply", "version"}:
        raise bad_request("Send {auto_apply: [rule, ...], version?}.")
    rules = payload.get("auto_apply")
    if not isinstance(rules, list) or len(rules) > len(AUTO_APPLY_RULES):
        raise validation_error([{"field": "auto_apply", "issue": "must be a list of rule names"}])
    unknown = [str(r)[:40] for r in rules if r not in AUTO_APPLY_RULES]
    if unknown:
        raise validation_error(
            [
                {
                    "field": "auto_apply",
                    "issue": "only these low-impact rules can be automated: " + ", ".join(AUTO_APPLY_RULES),
                }
            ]
        )
    current = get_policy(account_id)
    version = current["version"]
    if "version" in payload and payload["version"] != version:
        raise conflict("The AI policy was changed since you loaded it. Reload and retry.", "version_conflict")
    clean = list(dict.fromkeys(rules))
    try:
        db.platform_table().put_item(
            Item={
                "pk": _partition(account_id),
                "sk": POLICY_SK,
                "account_id": account_id,
                "auto_apply": clean,
                "version": version + 1,
                "updated_at": now_iso(),
                "updated_by": str(actor)[:200],
            },
            ConditionExpression="attribute_not_exists(sk) OR #v = :v",
            ExpressionAttributeNames={"#v": "version"},
            ExpressionAttributeValues={":v": version},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise conflict("The AI policy was changed concurrently. Reload and retry.", "version_conflict") from exc
        raise
    from activity.service import record_audit

    record_audit(
        account_id,
        actor,
        "ai.policy.updated",
        "ai_config",
        "recommendation_policy",
        {"auto_apply": clean, "previous": current["auto_apply"]},
    )
    return get_policy(account_id)


# ---------------------------------------------------------------- decisions


def matching_rule(item: dict[str, Any]) -> str | None:
    """The auto-apply rule a recommendation falls under, or None. Low impact only, never execution."""
    if item.get("impact") != "low":
        return None
    kind = item.get("kind")
    action = item.get("action") or {}
    op = action.get("type")
    params = action.get("params") or {}
    if (
        kind == "task"
        and op == "create_task"
        and params.get("status") in (None, "backlog")
        and not params.get("assigned_agent_id")
    ):
        return "draft_task"
    if kind == "report" and op == "notify_owner":
        return "owner_notification"
    if kind == "report" and op in ("record_report", None):
        return "internal_report"
    return None


def can_approve(account_id: str, item: dict[str, Any] | None = None, *, mode: str | None = None) -> tuple[bool, str]:
    mode = mode or account_mode(account_id)
    if mode == "advisory":
        return False, "Advisory mode: recommendations are informational. An owner can switch to assisted mode."
    return True, ""


def can_apply(account_id: str, item: dict[str, Any], *, mode: str | None = None) -> tuple[bool, str]:
    mode = mode or account_mode(account_id)
    if mode == "advisory":
        return False, "Advisory mode: AI recommendations cannot change the platform."
    return True, ""


def auto_apply_allowed(account_id: str, item: dict[str, Any], *, mode: str | None = None) -> tuple[bool, str]:
    mode = mode or account_mode(account_id)
    if mode != "policy":
        return False, "Auto-apply needs policy mode."
    rule = matching_rule(item)
    if rule is None:
        return False, "No low-impact policy rule covers this recommendation."
    if rule not in get_policy(account_id)["auto_apply"]:
        return False, f"The owner has not enabled the {rule!r} rule."
    return True, rule


def require_approve(account_id: str, item: dict[str, Any]) -> None:
    allowed, reason = can_approve(account_id, item)
    if not allowed:
        raise ApiError(409, "ai_mode_advisory", reason)


def require_apply(account_id: str, item: dict[str, Any]) -> None:
    allowed, reason = can_apply(account_id, item)
    if not allowed:
        raise ApiError(409, "ai_mode_advisory", reason)


def capabilities(account_id: str, item: dict[str, Any], *, mode: str | None = None) -> dict[str, Any]:
    mode = mode or account_mode(account_id)
    approve_ok, approve_reason = can_approve(account_id, item, mode=mode)
    apply_ok, apply_reason = can_apply(account_id, item, mode=mode)
    return {
        "mode": mode,
        "can_approve": approve_ok,
        "can_apply": apply_ok,
        "reason": approve_reason or apply_reason or None,
        "auto_apply_rule": matching_rule(item),
    }
