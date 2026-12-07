"""Storage primitives of execution jobs (shared by jobs, dispatch, the Orchestrator API and maintenance).

Items (all additive to ``execution/keys.py``):

* ``ACCT#<a>#JOBS`` / ``JOB#<job_id>``: the job (versioned; ``fence`` incremented per claim).
* ``ACCT#<a>#JOBS`` / ``JOBHIST#<job_id>#<ulid>``, ``APPROVAL#<job_id>#<ulid>``, ``ATTEMPT#<job_id>#<n>``.
* ``ACCT#<a>#JOBS`` / ``SLOT#HOST#<host_id>`` and ``SLOT#AGENT#<agent_profile_id>``: string set ``jobs`` of the
  job ids currently leased on that host / agent. A claim adds the job id in the same transaction as the job
  update, conditioned on ``size(jobs) < max_concurrent``; every transition out of a leased status deletes it in the
  same transaction. Set add/delete is idempotent, so the counters cannot drift.
* ``JOBDEADLINE#<shard>`` / ``<deadline>#<account_id>#<job_id>``: marker read by the maintenance evaluator to
  expire jobs that waited too long for approval or a host (deleted when processed; TTL as a backstop).

Sparse ``gsi1`` (one use per job at a time): ``ACCT#<a>#JOBQ#<host_id>`` when dispatched and waiting for that
host; ``JOBPENDING#<shard>`` (``<rank>#<not_before>#<account_id>#<job_id>``) when queued/scheduled but not yet
dispatched (read by automatic dispatch); ``JOBLEASE#<shard>`` while leased.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any

from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from qa.common import get_item
from qa.settings import plain
from shared import db
from shared.config import get_settings
from shared.errors import conflict, not_found
from shared.ids import ulid

from . import keys
from .clock import now, now_iso
from .common import LEASED_STATUSES, PRIORITY_RANK, check_id

SLOT_HOST = "SLOT#HOST#"
SLOT_AGENT = "SLOT#AGENT#"
PENDING_SHARDS = 4
DEADLINE_SHARDS = 4
WAIT_DEADLINE_SECONDS = 7 * 86400
HASHED_FIELDS = (
    "prompt",
    "repository",
    "base_branch",
    "target_branch",
    "working_directory_ref",
    "agent_profile_id",
    "execution_profile_id",
    "provider",
    "command_template",
    "parameters",
    "env_allowlist",
    "limits",
)
_ser = TypeSerializer()


# ---------------------------------------------------------------- keys


def job_pk(account_id: str) -> str:
    return keys.jobs_partition(account_id)


def job_sk(job_id: str) -> str:
    return f"{keys.JOB}{job_id}"


def pending_gsi(job_id: str) -> str:
    return f"JOBPENDING#{keys.shard_of(job_id, PENDING_SHARDS)}"


def deadline_pk(job_id: str) -> str:
    return f"JOBDEADLINE#{keys.shard_of(job_id, DEADLINE_SHARDS)}"


def rank(priority: Any) -> int:
    return PRIORITY_RANK.get(str(priority or "medium"), 2)


def queue_keys(account_id: str, job: dict[str, Any], host_id: str | None, not_before: str) -> dict[str, str]:
    job_id = job["job_id"]
    if host_id:
        return {
            "gsi1pk": keys.job_queue_gsi(account_id, host_id),
            "gsi1sk": f"{rank(job.get('priority'))}#{not_before}#{job_id}",
        }
    return {
        "gsi1pk": pending_gsi(job_id),
        "gsi1sk": f"{rank(job.get('priority'))}#{not_before}#{account_id}#{job_id}",
    }


def lease_keys(account_id: str, job_id: str, lease_expires_at: str) -> dict[str, str]:
    return {"gsi1pk": keys.lease_gsi(job_id), "gsi1sk": f"{lease_expires_at}#{account_id}#{job_id}"}


# ---------------------------------------------------------------- values


def dynamo(value: Any) -> Any:
    """Floats → Decimal recursively (DynamoDB rejects floats)."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: dynamo(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [dynamo(v) for v in value]
    return value


def serialize(values: dict[str, Any]) -> dict[str, Any]:
    return {k: _ser.serialize(dynamo(v)) for k, v in values.items()}


def prompt_hash(job: dict[str, Any]) -> str:
    """SHA-256 hex of the UTF-8 rendered prompt (contract). The host recomputes it and refuses a mismatch."""
    return hashlib.sha256(str(job.get("prompt") or "").encode("utf-8")).hexdigest()


def execution_hash(job: dict[str, Any]) -> str:
    """SHA-256 over the prompt and every field that changes what would run (repository, branches, profiles,
    provider, template, parameters, env allowlist, limits). Internal: approval binds to this AND ``prompt_hash``
    so changing anything that would run (not only the prompt text) requires a new approval."""
    material = {name: plain(job.get(name)) for name in HASHED_FIELDS}
    raw = json.dumps(material, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def hashes(job: dict[str, Any]) -> dict[str, str]:
    return {"prompt_hash": prompt_hash(job), "execution_hash": execution_hash(job)}


def approval_matches(job: dict[str, Any]) -> bool:
    """True when the recorded approval covers the job exactly as it would run now."""
    return bool(job.get("approved_prompt_hash")) and (
        job.get("approved_prompt_hash") == prompt_hash(job)
        and job.get("approved_execution_hash") == execution_hash(job)
    )


def normalise_hash(value: Any) -> str | None:
    """Accepts ``<hex>`` or ``sha256:<hex>``; returns lowercase hex or None."""
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    if value.startswith("sha256:"):
        value = value[len("sha256:") :]
    return value if len(value) == 64 and all(c in "0123456789abcdef" for c in value) else None


# ---------------------------------------------------------------- reads


def get_job(account_id: str, job_id: str, *, consistent: bool = False) -> dict[str, Any]:
    check_id("job", job_id, "Job")
    item = get_item(job_pk(account_id), job_sk(job_id), consistent=consistent)
    if not item or item.get("account_id") != account_id:
        raise not_found("Job not found.")
    return item


def find_job(account_id: str, job_id: str) -> dict[str, Any] | None:
    try:
        return get_job(account_id, job_id, consistent=True)
    except Exception:
        return None


def attempt_item(account_id: str, job_id: str, attempt: int) -> dict[str, Any] | None:
    item = get_item(job_pk(account_id), keys.attempt_sk(job_id, attempt), consistent=True)
    return item if item and item.get("account_id") == account_id else None


def slot_jobs(account_id: str, prefix: str, owner_id: str) -> set[str]:
    item = get_item(job_pk(account_id), f"{prefix}{owner_id}", consistent=True) or {}
    return set(item.get("jobs") or set())


# ---------------------------------------------------------------- updates


class Update:
    """One conditional update of a job (usable on its own or inside a transaction).

    Always increments ``version``. By default it also requires the job to still have the status and version that
    were read, so concurrent writers can never both apply a transition; host calls instead condition on the
    lease id and fence.
    """

    def __init__(
        self, account_id: str, job: dict[str, Any], *, check_status: bool = True, check_version: bool = False
    ) -> None:
        self.key = {"pk": job_pk(account_id), "sk": job_sk(job["job_id"])}
        self.job = job
        self.sets: dict[str, Any] = {}
        self.removes: list[str] = []
        self.conditions = ["attribute_exists(sk)"]
        self.values: dict[str, Any] = {}
        self.names: dict[str, str] = {"#status": "status"}
        if check_status:
            self.conditions.append("#status = :expect_status")
            self.values[":expect_status"] = job.get("status")
        if check_version:
            self.conditions.append("version = :expect_version")
            self.values[":expect_version"] = int(job.get("version", 1))

    def set(self, **fields: Any) -> Update:
        for name, value in fields.items():
            if value is None:
                self.remove(name)
            else:
                self.sets[name] = value
                if name in self.removes:
                    self.removes.remove(name)
        return self

    def remove(self, *names: str) -> Update:
        for name in names:
            self.sets.pop(name, None)
            if name not in self.removes:
                self.removes.append(name)
        return self

    def condition(self, expression: str, **values: Any) -> Update:
        self.conditions.append(expression)
        self.values.update({f":{k}": v for k, v in values.items()})
        return self

    def build(self) -> dict[str, Any]:
        names = dict(self.names)
        values = dict(self.values)
        parts = ["version = version + :one_version"]
        values[":one_version"] = 1
        for idx, (name, value) in enumerate(self.sets.items()):
            names[f"#set_{idx}"] = name
            values[f":set_{idx}"] = dynamo(value)
            parts.append(f"#set_{idx} = :set_{idx}")
        expression = "SET " + ", ".join(parts)
        if self.removes:
            for idx, name in enumerate(self.removes):
                names[f"#rm_{idx}"] = name
            expression += " REMOVE " + ", ".join(f"#rm_{idx}" for idx in range(len(self.removes)))
        return {
            "Key": self.key,
            "UpdateExpression": expression,
            "ConditionExpression": " AND ".join(self.conditions),
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": values,
        }

    def transact(self) -> dict[str, Any]:
        spec = self.build()
        return {
            "Update": {
                "TableName": get_settings().platform_table,
                "Key": serialize(spec["Key"]),
                "UpdateExpression": spec["UpdateExpression"],
                "ConditionExpression": spec["ConditionExpression"],
                "ExpressionAttributeNames": spec["ExpressionAttributeNames"],
                "ExpressionAttributeValues": serialize(spec["ExpressionAttributeValues"]),
            }
        }

    def apply(self, *, code: str = "job_changed", message: str | None = None) -> dict[str, Any]:
        spec = self.build()
        try:
            resp = db.platform_table().update_item(**spec, ReturnValues="ALL_NEW")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise conflict(
                    message or "The job changed while this request ran. Reload and try again.", code
                ) from exc
            raise
        return resp["Attributes"]


def slot_add(account_id: str, prefix: str, owner_id: str, job_id: str, maximum: int) -> dict[str, Any]:
    return {
        "Update": {
            "TableName": get_settings().platform_table,
            "Key": serialize({"pk": job_pk(account_id), "sk": f"{prefix}{owner_id}"}),
            "UpdateExpression": "ADD jobs :j SET account_id = :a",
            "ConditionExpression": "attribute_not_exists(jobs) OR size(jobs) < :max OR contains(jobs, :jid)",
            "ExpressionAttributeValues": serialize(
                {":j": {job_id}, ":a": account_id, ":max": int(maximum), ":jid": job_id}
            ),
        }
    }


def slot_remove(account_id: str, prefix: str, owner_id: str, job_id: str) -> dict[str, Any]:
    return {
        "Update": {
            "TableName": get_settings().platform_table,
            "Key": serialize({"pk": job_pk(account_id), "sk": f"{prefix}{owner_id}"}),
            "UpdateExpression": "DELETE jobs :j",
            "ExpressionAttributeValues": serialize({":j": {job_id}}),
        }
    }


def release_slots(account_id: str, job: dict[str, Any]) -> list[dict[str, Any]]:
    """Transaction items that free the job's host and agent slots."""
    items = []
    if job.get("host_id"):
        items.append(slot_remove(account_id, SLOT_HOST, job["host_id"], job["job_id"]))
    if job.get("agent_profile_id"):
        items.append(slot_remove(account_id, SLOT_AGENT, job["agent_profile_id"], job["job_id"]))
    return items


def put_item(item: dict[str, Any], *, conditional: bool = True) -> dict[str, Any]:
    spec: dict[str, Any] = {"TableName": get_settings().platform_table, "Item": serialize(item)}
    if conditional:
        spec["ConditionExpression"] = "attribute_not_exists(sk)"
    return {"Put": spec}


def transact(items: list[dict[str, Any]], *, code: str = "job_changed", message: str | None = None) -> None:
    try:
        db.dynamodb_client().transact_write_items(TransactItems=items)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            raise conflict(message or "The job changed while this request ran. Reload and try again.", code) from exc
        raise


def cancellation_codes(exc: ClientError) -> list[str]:
    reasons = exc.response.get("CancellationReasons") or []
    if not reasons:
        message = exc.response.get("Error", {}).get("Message", "")
        if "[" in message:
            inner = message[message.index("[") + 1 : message.rindex("]")]
            return [part.strip() for part in inner.split(",")]
    return [str(r.get("Code", "None")) for r in reasons]


def history_item(
    account_id: str,
    job_id: str,
    *,
    from_status: str | None,
    to_status: str,
    actor: str,
    reason: str | None = None,
    attempt: int | None = None,
) -> dict[str, Any]:
    item = {
        "pk": job_pk(account_id),
        "sk": f"{keys.JOBHIST}{job_id}#{ulid()}",
        "account_id": account_id,
        "job_id": job_id,
        "at": now_iso(),
        "from": from_status,
        "to": to_status,
        "actor": str(actor)[:200],
        "reason": (reason or None) and str(reason)[:1000],
        "attempt": attempt,
    }
    return {k: v for k, v in item.items() if v is not None}


def put_history(account_id: str, job_id: str, **kwargs: Any) -> None:
    db.platform_table().put_item(Item=history_item(account_id, job_id, **kwargs))


def put_deadline(account_id: str, job_id: str, deadline: str) -> None:
    """Marker for the maintenance evaluator (idempotent)."""
    db.platform_table().put_item(
        Item={
            "pk": deadline_pk(job_id),
            "sk": f"{deadline}#{account_id}#{job_id}",
            "account_id": account_id,
            "job_id": job_id,
            "deadline": deadline,
            "expires_at": int(now().timestamp()) + WAIT_DEADLINE_SECONDS * 2,
        }
    )


def is_leased(job: dict[str, Any]) -> bool:
    return job.get("status") in LEASED_STATUSES
