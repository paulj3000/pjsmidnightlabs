"""AI Command Center (v0.6, spec sections 13 and 49): natural-language request -> classified intent -> a registered
AI feature run. The Command Center itself never executes, approves, merges, deploys or changes anything: it only
enqueues an analysis run of an allowlisted feature (``ai_engine.runs.enqueue_run``, budgets and the AI on/off switch
apply) and records the exchange in a persistent, searchable, deletable conversation.

Intent classification is deterministic and server-side (keyword rules, ``INTENTS``): the request text never selects
code, tools or arbitrary features. A request that asks to execute something is refused with an explanation, and an
unknown request gets a helpful refusal with suggested questions. Intents route to PML02's project-manager features
when they are registered (``pm.*``) and fall back to the engine's project brief.

Storage (platform table, ``pk = ACCT#<account_id>#AICONV``):

======================  =============================================================================================
sk                      item
======================  =============================================================================================
CONV#<conversation_id>  title, scope (account | project | agent | qa | repository), project_id, message count,
                        lower-case search text, created/updated (TTL ``expires_at``: retention)
MSG#<conv>#<ulid>       one message: role (user | assistant), text, intent, feature, run_id, refusal, suggestions
======================  =============================================================================================
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from boto3.dynamodb.conditions import Key

from shared import db
from shared.errors import ApiError, bad_request, not_found
from shared.ids import is_ulid, ulid
from shared.pagination import decode_cursor, encode_cursor, parse_limit
from shared.timeutil import now, now_iso

CONV_ID_RE = re.compile(r"^aiconv_[0-9a-z]{26}$")
PROJECT_RE = re.compile(r"^prj_[0-9a-z]{26}$")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SCOPES = ("account", "project", "repository", "agent", "qa")
MAX_MESSAGE = 2000
MAX_MESSAGES = 200
RETENTION_DAYS = 90
INPUT_KEYS = ("question", "request", "focus", "instruction", "goal")


@dataclass(frozen=True)
class Intent:
    name: str
    label: str
    features: tuple[str, ...]  # first registered one wins
    patterns: tuple[str, ...]
    needs_project: bool = True


INTENTS: tuple[Intent, ...] = (
    Intent(
        "multi_agent_plan",
        "Multi-agent development plan",
        ("coord.multi_agent_plan",),
        (r"\bmulti[- ]?agent\b", r"\bassign .* to agents\b", r"\bworkstreams?\b", r"\bparallel\b.*\bagents?\b"),
    ),
    Intent(
        "prompts",
        "Development prompts",
        ("coord.prompt_generator",),
        (r"\bprompts?\b",),
    ),
    Intent(
        "agents",
        "Agent coordination",
        ("coord.agent_coordinator",),
        (
            r"\bagents?\b.*\b(work on|next|idle|available|assign|best|suited|blocked)\b",
            r"\b(idle|available|blocked) agents?\b",
            r"\bwho should\b",
        ),
    ),
    Intent(
        "execution",
        "Execution monitoring",
        ("coord.execution_monitor",),
        (r"\bjobs?\b", r"\b(stuck|failing|failed|running) (work|builds?|jobs?|agents?)\b", r"\bexecution\b"),
    ),
    Intent(
        "cross_project",
        "Cross-project focus",
        ("pm.cross_project", "pm.portfolio"),
        (r"\ball (my )?projects\b", r"\bacross projects\b", r"\bwhere should i focus\b"),
        needs_project=False,
    ),
    Intent(
        "prioritization",
        "Task prioritization",
        ("pm.task_prioritization", "pm.prioritization", "engine.project_brief"),
        (r"\bpriorit", r"\bwork on next\b", r"\bready for development\b", r"\bwhat should\b.*\bnext\b"),
    ),
    Intent(
        "risks",
        "Risks and dependencies",
        ("pm.risk_analysis", "pm.risks", "engine.project_brief"),
        (r"\brisks?\b", r"\bdependenc", r"\bpreventing release\b", r"\bblock(ed|ing|ers?)\b"),
    ),
    Intent(
        "planning",
        "Development plan",
        ("pm.development_plan", "pm.planning", "coord.multi_agent_plan"),
        (r"\bdevelopment plan\b", r"\btoday'?s plan\b", r"\bplan for\b", r"\bremains? before\b"),
    ),
    Intent(
        "requirements",
        "Requirements",
        ("pm.requirements_generation", "pm.requirements"),
        (r"\brequirements?\b",),
    ),
    Intent(
        "report",
        "Report",
        ("pm.daily_report", "pm.report", "engine.project_brief"),
        (r"\breport\b", r"\bthis week\b", r"\blast week\b", r"\bsummary\b"),
    ),
    Intent(
        "status",
        "Project status",
        ("pm.project_status", "engine.project_brief"),
        (r"\bstatus\b", r"\bprogress\b", r"\bhow is\b", r"\bon track\b", r"\bhealth\b", r"\bverified\b"),
    ),
)
EXECUTION_PATTERNS = (
    r"\b(run|execute|dispatch|deploy|merge|push|delete|drop|approve|start)\b.*\b(job|jobs|pr|pull request|"
    r"production|branch|database|everything|command|shell|it)\b",
    r"\b(rm -rf|sudo|curl |bash |powershell)\b",
    r"\b(disable|bypass|turn off)\b.*\b(approval|budget|limit|security|emergency)\b",
)
SUGGESTIONS = (
    "What is the current status of my project?",
    "What should my agents work on next?",
    "Which agents are idle?",
    "What is preventing release?",
    "Generate prompts for my available agents.",
    "Plan the next work for my agents in parallel workstreams.",
    "Which jobs are stuck or failing?",
    "Analyze all my projects and identify where I should focus.",
)


def partition(account_id: str) -> str:
    return f"ACCT#{account_id}#AICONV"


def _clean(text: Any, limit: int) -> str:
    return CONTROL_RE.sub("", str(text or "")).strip()[:limit]


def classify(message: str) -> dict[str, Any]:
    """Deterministic intent classification. Returns {intent, label, feature|None, refusal|None, needs_project}."""
    from ai_engine import features

    text = " ".join(message.lower().split())
    for pattern in EXECUTION_PATTERNS:
        if re.search(pattern, text):
            return {
                "intent": "execution_request",
                "label": "Execution request",
                "feature": None,
                "needs_project": False,
                "refusal": "The Command Center does not execute, approve, merge, deploy or change settings. It "
                "analyses your projects and proposes recommendations that you review in the Recommendation Center; "
                "execution jobs still go through the Orchestrator's approvals.",
            }
    for intent in INTENTS:
        if any(re.search(p, text) for p in intent.patterns):
            feature = next((f for f in intent.features if _runnable(features.get_feature(f))), None)
            if feature is None:
                return {
                    "intent": intent.name,
                    "label": intent.label,
                    "feature": None,
                    "needs_project": intent.needs_project,
                    "refusal": f"{intent.label} is not available on this platform yet.",
                }
            return {
                "intent": intent.name,
                "label": intent.label,
                "feature": feature,
                "needs_project": intent.needs_project,
                "refusal": None,
            }
    return {
        "intent": "unknown",
        "label": "Unrecognised request",
        "feature": None,
        "needs_project": False,
        "refusal": "I could not match this request to an AI analysis. Try one of the suggested questions.",
    }


def _runnable(spec: Any) -> bool:
    return spec is not None and not spec.internal


def feature_input(spec: Any, message: str) -> dict[str, Any]:
    """Map the request text onto the feature's input schema (only a known free-text key; nothing else)."""
    props = (spec.input_schema or {}).get("properties") or {}
    for key in INPUT_KEYS:
        prop = props.get(key)
        if isinstance(prop, dict) and prop.get("type") in ("string", ["string", "null"]):
            limit = int(prop.get("maxLength") or 300)
            return {key: message[:limit]}
    return {}


# ---------------------------------------------------------------- conversations


def _conv_key(account_id: str, conversation_id: str) -> dict[str, str]:
    return {"pk": partition(account_id), "sk": f"CONV#{conversation_id}"}


def _expiry() -> int:
    return int(now().timestamp()) + RETENTION_DAYS * 86400


def _public_conv(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "conversation_id": item["conversation_id"],
        "title": item.get("title"),
        "scope": item.get("scope", "account"),
        "project_id": item.get("project_id"),
        "message_count": int(item.get("message_count") or 0),
        "created_at": item.get("created_at"),
        "updated_at": item.get("updated_at"),
    }


def _public_msg(item: dict[str, Any]) -> dict[str, Any]:
    return {
        k: item.get(k)
        for k in (
            "message_id",
            "role",
            "text",
            "intent",
            "intent_label",
            "feature",
            "run_id",
            "refusal",
            "suggestions",
            "project_id",
            "created_at",
        )
        if item.get(k) is not None
    }


def _get_conv(account_id: str, conversation_id: str) -> dict[str, Any]:
    if not isinstance(conversation_id, str) or not CONV_ID_RE.match(conversation_id):
        raise not_found("Conversation not found.")
    item = db.platform_table().get_item(Key=_conv_key(account_id, conversation_id), ConsistentRead=True).get("Item")
    if not item or item.get("account_id") != account_id:
        raise not_found("Conversation not found.")
    return item


def _messages(account_id: str, conversation_id: str) -> list[dict[str, Any]]:
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(partition(account_id)) & Key("sk").begins_with(f"MSG#{conversation_id}#"),
        Limit=MAX_MESSAGES,
    )
    return [i for i in resp.get("Items", []) if i.get("account_id") == account_id]


def get_conversation(account_id: str, conversation_id: str) -> dict[str, Any]:
    conv = _get_conv(account_id, conversation_id)
    return {**_public_conv(conv), "messages": [_public_msg(m) for m in _messages(account_id, conversation_id)]}


def list_conversations(account_id: str, params: dict[str, str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    limit = parse_limit(params.get("limit"), 25, 100)
    position = decode_cursor(params.get("cursor"), "aiconv")
    if position is not None and (not isinstance(position, str) or not is_ulid(position.upper())):
        raise bad_request("Invalid pagination cursor.", "invalid_cursor")
    query = _clean(params.get("q"), 200).lower()
    project_id = params.get("project_id") or None
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(partition(account_id)) & Key("sk").begins_with("CONV#"),
        "ScanIndexForward": False,
        "Limit": 100,
    }
    if position:
        kwargs["ExclusiveStartKey"] = _conv_key(account_id, f"aiconv_{position.lower()}")
    out: list[dict[str, Any]] = []
    last = None
    more = False
    for _ in range(5):
        resp = db.platform_table().query(**kwargs)
        for item in resp.get("Items", []):
            if item.get("account_id") != account_id:
                continue
            last = item
            if query and query not in str(item.get("search_lc") or ""):
                continue
            if project_id and item.get("project_id") != project_id:
                continue
            out.append(_public_conv(item))
            if len(out) >= limit:
                break
        if len(out) >= limit:
            more = True
            break
        if not resp.get("LastEvaluatedKey"):
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    cursor = encode_cursor("aiconv", last["conversation_id"][7:]) if more and last else None
    return out, {"limit": limit, "next_cursor": cursor}


def delete_conversation(account_id: str, conversation_id: str, actor: str) -> dict[str, Any]:
    _get_conv(account_id, conversation_id)
    table = db.platform_table()
    for msg in _messages(account_id, conversation_id):
        table.delete_item(Key={"pk": msg["pk"], "sk": msg["sk"]})
    table.delete_item(Key=_conv_key(account_id, conversation_id))
    from activity.service import record_audit

    record_audit(account_id, actor, "ai.conversation.deleted", "ai_conversation", conversation_id)
    return {"conversation_id": conversation_id, "deleted": True}


def _put_message(account_id: str, conversation_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    message_ulid = ulid()
    item = {
        "pk": partition(account_id),
        "sk": f"MSG#{conversation_id}#{message_ulid}",
        "account_id": account_id,
        "conversation_id": conversation_id,
        "message_id": f"aimsg_{message_ulid.lower()}",
        "created_at": now_iso(),
        "expires_at": _expiry(),
        **{k: v for k, v in fields.items() if v is not None},
    }
    db.platform_table().put_item(Item=item)
    return item


def ask(account_id: str, actor: str, payload: Any) -> dict[str, Any]:
    """Handle one Command Center request: classify, (maybe) enqueue a feature run, record both messages."""
    from ai_engine import features, runs

    if not isinstance(payload, dict) or set(payload) - {
        "message",
        "project_id",
        "conversation_id",
        "scope",
        "feature",
        "idempotency_key",
    }:
        raise bad_request("Send {message, project_id?, conversation_id?, scope?, feature?, idempotency_key?}.")
    message = _clean(payload.get("message"), MAX_MESSAGE)
    if not message:
        raise ApiError(
            422, "validation_error", "The request failed validation.", [{"field": "message", "issue": "required"}]
        )
    project_id = payload.get("project_id") or None
    if project_id is not None and (not isinstance(project_id, str) or not PROJECT_RE.match(project_id)):
        raise not_found("Project not found.")
    if project_id is not None:
        from projects.service import project_exists

        if not project_exists(account_id, project_id):
            raise not_found("Project not found.")
    scope = payload.get("scope") or ("project" if project_id else "account")
    if scope not in SCOPES:
        raise bad_request("Unknown conversation scope.")
    if payload.get("feature") is not None:  # explicit choice from the UI's feature list
        spec = features.get_feature(str(payload.get("feature")))
        if not _runnable(spec):
            raise ApiError(404, "ai_feature_unknown", "Unknown AI feature.")
        decision = {
            "intent": "explicit",
            "label": spec.title,
            "feature": spec.name,
            "needs_project": spec.requires_project,
            "refusal": None,
        }
    else:
        decision = classify(message)
    conv_id = payload.get("conversation_id")
    at = now_iso()
    if conv_id:
        conv = _get_conv(account_id, conv_id)
    else:
        conv_id = f"aiconv_{ulid().lower()}"
        conv = {
            **_conv_key(account_id, conv_id),
            "account_id": account_id,
            "conversation_id": conv_id,
            "title": message[:120],
            "scope": scope,
            "project_id": project_id,
            "message_count": 0,
            "search_lc": "",
            "created_at": at,
            "created_by": actor[:200],
        }
    spec = features.get_feature(decision["feature"]) if decision.get("feature") else None
    refusal = decision.get("refusal")
    if spec is not None and spec.requires_project and not project_id:
        refusal = f"{decision['label']} needs a project. Choose a project and ask again."
    _put_message(account_id, conv_id, {"role": "user", "text": message, "project_id": project_id})
    run = None
    error = None
    if refusal is None and spec is not None:
        try:
            run = runs.enqueue_run(
                account_id,
                actor=actor,
                feature=spec.name,
                input=feature_input(spec, message),
                project_id=project_id if spec.requires_project else None,
                idempotency_key=payload.get("idempotency_key"),
            )
        except ApiError as err:
            error = {"code": err.code, "message": err.message}
            refusal = err.message
    reply = _put_message(
        account_id,
        conv_id,
        {
            "role": "assistant",
            "text": (
                f"Started {decision['label'].lower()} ({spec.name}). Results appear here when the run finishes; any "
                "proposed actions wait for your review in the Recommendation Center."
                if run
                else refusal
            ),
            "intent": decision["intent"],
            "intent_label": decision["label"],
            "feature": spec.name if spec else None,
            "run_id": (run or {}).get("run_id"),
            "refusal": refusal if run is None else None,
            "suggestions": list(SUGGESTIONS[:4]) if run is None else None,
            "project_id": project_id,
        },
    )
    count = int(conv.get("message_count") or 0) + 2
    search = (str(conv.get("search_lc") or "") + " " + message.lower())[-4000:]
    db.platform_table().put_item(
        Item={**conv, "message_count": count, "search_lc": search, "updated_at": now_iso(), "expires_at": _expiry()}
    )
    return {
        "conversation_id": conv_id,
        "classification": {
            "intent": decision["intent"],
            "label": decision["label"],
            "feature": spec.name if spec else None,
            "operation": "read_only_analysis" if run else "none",
        },
        "run": run,
        "error": error,
        "reply": _public_msg(reply),
        "executes_actions": False,
    }
