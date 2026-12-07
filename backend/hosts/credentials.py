"""Host credentials and enrollment tokens: generation, parsing, hashing, lookup, rotation, revocation.

Formats (same rules as reporting API keys, see ``api_keys/keys.py``)::

    host credential   pmlh_<key_id>_<secret>        key_id: 20 base36, secret: 43 base62 (~256 bits)
    enrollment token  pmle_<token_id>_<secret>      token_id: enr_<ulid>, secret: 43 base62

Only a hash of the complete value is stored (``HOSTKEY#<key_id>`` / ``ENROLLKEY#<token_id>`` global
lookups, ``sk = LOOKUP``). The plaintext exists only in the one-time creation/rotation response.
``HOSTCRED#<host_id>#<key_id>`` in the account partition holds non-secret metadata for the dashboard.

Lookup status: ``active`` | ``grace`` (superseded by a rotation, valid until ``grace_until``) |
``revoked``. Revocation is immediate (strongly consistent reads on every request).
"""

from __future__ import annotations

import re
import secrets
import string
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from api_keys.keys import hash_key, verify_key
from execution.common import CREDENTIAL_ROTATION_GRACE_SECONDS
from execution.keys import HOSTCRED, LOOKUP_SK, host_key_lookup, orch_partition
from qa import common as qc
from shared import db
from shared.errors import conflict, unauthorized
from shared.timeutil import iso, now, parse_iso

HOST_KEY_PREFIX = "pmlh_"
ENROLL_PREFIX = "pmle_"
_ID_ALPHABET = string.digits + string.ascii_lowercase
_SECRET_ALPHABET = string.digits + string.ascii_letters
KEY_ID_LENGTH = 20
SECRET_LENGTH = 43
HOST_KEY_RE = re.compile(r"^pmlh_([0-9a-z]{20})_([0-9A-Za-z]{43})$")
ENROLL_RE = re.compile(r"^pmle_(enr_[0-9a-z]{26})_([0-9A-Za-z]{43})$")
MAX_HOST_KEYS = 50  # per host (bounded revocation)
GRACE_LOOKUP_RETENTION = 86400  # lookup items of superseded/revoked keys expire a day later


@dataclass(frozen=True)
class GeneratedSecret:
    key_id: str
    plaintext: str
    key_hash: str
    display_prefix: str


def _random(alphabet: str, length: int) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(length))


# ---------------------------------------------------------------- host keys


def generate_host_key() -> GeneratedSecret:
    key_id = _random(_ID_ALPHABET, KEY_ID_LENGTH)
    plaintext = f"{HOST_KEY_PREFIX}{key_id}_{_random(_SECRET_ALPHABET, SECRET_LENGTH)}"
    return GeneratedSecret(key_id, plaintext, hash_key(plaintext), f"{HOST_KEY_PREFIX}{key_id}_…")


def parse_host_key(raw: str | None) -> str | None:
    """The key id of a syntactically valid host credential, else ``None``."""
    if not isinstance(raw, str) or len(raw) > 128:
        return None
    match = HOST_KEY_RE.match(raw.strip())
    return match.group(1) if match else None


# ---------------------------------------------------------------- enrollment tokens


def generate_enrollment_token(token_id: str) -> GeneratedSecret:
    plaintext = f"{ENROLL_PREFIX}{token_id}_{_random(_SECRET_ALPHABET, SECRET_LENGTH)}"
    return GeneratedSecret(token_id, plaintext, hash_key(plaintext), f"{ENROLL_PREFIX}{token_id}_…")


def parse_enrollment_token(raw: str | None) -> str | None:
    if not isinstance(raw, str) or len(raw) > 128:
        return None
    match = ENROLL_RE.match(raw.strip())
    return match.group(1) if match else None


def verify(raw: str, stored_hash: Any) -> bool:
    return verify_key(raw, stored_hash if isinstance(stored_hash, str) else "")


# ---------------------------------------------------------------- storage


def credential_items(
    account_id: str, host_id: str, key: GeneratedSecret, created_by: str, *, at: str | None = None
) -> list[dict[str, Any]]:
    """The two items of a new credential (global lookup + account metadata) for a transaction."""
    at = at or iso(now())
    lookup = {
        "pk": host_key_lookup(key.key_id),
        "sk": LOOKUP_SK,
        "account_id": account_id,
        "host_id": host_id,
        "key_id": key.key_id,
        "key_hash": key.key_hash,
        "status": "active",
        "created_at": at,
    }
    meta = {
        "pk": orch_partition(account_id),
        "sk": f"{HOSTCRED}{host_id}#{key.key_id}",
        "account_id": account_id,
        "host_id": host_id,
        "key_id": key.key_id,
        "display_prefix": key.display_prefix,
        "status": "active",
        "created_at": at,
        "created_by": created_by[:200],
    }
    return [lookup, meta]


def put_ops(items: list[dict[str, Any]], *, new: bool = True) -> list[dict[str, Any]]:
    ops = []
    for item in items:
        op: dict[str, Any] = {"TableName": qc.table_name(), "Item": qc.attr(item)}
        if new:
            op["ConditionExpression"] = "attribute_not_exists(pk)"
        ops.append({"Put": op})
    return ops


def get_lookup(key_id: str) -> dict[str, Any] | None:
    return qc.get_item(host_key_lookup(key_id), LOOKUP_SK, consistent=True)


def lookup_is_valid(item: dict[str, Any], at=None) -> str | None:
    """``None`` when the lookup allows authentication, else an error code."""
    at = at or now()
    status = item.get("status")
    if status == "active":
        return None
    if status == "grace":
        try:
            if parse_iso(str(item.get("grace_until"))) > at:
                return None
        except ValueError:
            pass
        return "host_credential_expired"
    return "host_credential_revoked"


def list_credentials(account_id: str, host_id: str) -> list[dict[str, Any]]:
    items = qc.load_all(orch_partition(account_id), f"{HOSTCRED}{host_id}#", maximum=MAX_HOST_KEYS)
    return [i for i in items if i.get("account_id") == account_id]


def public_credential(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "key_id": item.get("key_id"),
        "display_prefix": item.get("display_prefix"),
        "status": item.get("status"),
        "created_at": item.get("created_at"),
        "grace_until": item.get("grace_until"),
        "revoked_at": item.get("revoked_at"),
    }


def rotate(account_id: str, host_id: str, key_id: str) -> dict[str, Any]:
    """Issue a new credential; the presenting key stays valid for the grace period."""
    current = now()
    _prune(account_id, host_id, current)
    grace_until = iso(current + timedelta(seconds=CREDENTIAL_ROTATION_GRACE_SECONDS))
    ttl = int(current.timestamp()) + CREDENTIAL_ROTATION_GRACE_SECONDS + GRACE_LOOKUP_RETENTION
    key = generate_host_key()
    ops = put_ops(credential_items(account_id, host_id, key, f"host:{host_id}", at=iso(current)))
    ops.append(
        {
            "Update": {
                "TableName": qc.table_name(),
                "Key": qc.values({"pk": host_key_lookup(key_id), "sk": LOOKUP_SK}),
                "UpdateExpression": "SET #s = :grace, grace_until = :g, expires_at = :ttl",
                "ConditionExpression": "#s = :active AND account_id = :a AND host_id = :h",
                "ExpressionAttributeNames": {"#s": "status"},
                "ExpressionAttributeValues": qc.values(
                    {
                        ":grace": "grace",
                        ":g": grace_until,
                        ":ttl": ttl,
                        ":active": "active",
                        ":a": account_id,
                        ":h": host_id,
                    }
                ),
            }
        }
    )
    ops.append(
        {
            "Update": {
                "TableName": qc.table_name(),
                "Key": qc.values({"pk": orch_partition(account_id), "sk": f"{HOSTCRED}{host_id}#{key_id}"}),
                "UpdateExpression": "SET #s = :rotated, grace_until = :g",
                "ExpressionAttributeNames": {"#s": "status"},
                "ExpressionAttributeValues": qc.values({":rotated": "rotated", ":g": grace_until}),
            }
        }
    )
    try:
        qc.transact(ops)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            raise conflict(
                "This credential was already rotated or revoked. Use the newest credential.", "credential_superseded"
            ) from exc
        raise
    return {"credential": key.plaintext, "key_id": key.key_id, "expires_previous_at": grace_until}


def _prune(account_id: str, host_id: str, at) -> None:
    """Drop metadata of superseded keys whose grace period is over (keeps the list bounded)."""
    metas = list_credentials(account_id, host_id)
    table = db.platform_table()
    for meta in metas:
        if meta.get("status") != "rotated":
            continue
        try:
            expired = parse_iso(str(meta.get("grace_until"))) <= at
        except ValueError:
            expired = True
        if expired:
            table.delete_item(Key={"pk": meta["pk"], "sk": meta["sk"]})
    if host_key_count(account_id, host_id) >= MAX_HOST_KEYS:
        raise conflict("Too many credentials are in their grace period. Retry later.", "too_many_credentials")


def revoke_all(account_id: str, host_id: str) -> int:
    """Revoke every credential of a host immediately. Returns the number of keys revoked."""
    at = iso(now())
    ttl = int(now().timestamp()) + GRACE_LOOKUP_RETENTION
    table = db.platform_table()
    count = 0
    for meta in list_credentials(account_id, host_id):
        key_id = meta.get("key_id")
        if not key_id:
            continue
        try:
            table.update_item(
                Key={"pk": host_key_lookup(key_id), "sk": LOOKUP_SK},
                UpdateExpression="SET #s = :revoked, revoked_at = :at, expires_at = :ttl",
                ConditionExpression="account_id = :a AND host_id = :h",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":revoked": "revoked",
                    ":at": at,
                    ":ttl": ttl,
                    ":a": account_id,
                    ":h": host_id,
                },
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
        if meta.get("status") != "revoked":
            count += 1
            table.update_item(
                Key={"pk": meta["pk"], "sk": meta["sk"]},
                UpdateExpression="SET #s = :revoked, revoked_at = :at",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":revoked": "revoked", ":at": at},
            )
    return count


def host_key_count(account_id: str, host_id: str) -> int:
    resp = db.platform_table().query(
        KeyConditionExpression=Key("pk").eq(orch_partition(account_id))
        & Key("sk").begins_with(f"{HOSTCRED}{host_id}#"),
        Select="COUNT",
        Limit=MAX_HOST_KEYS + 1,
    )
    return int(resp.get("Count", 0))


def reject_unknown_credential() -> Exception:
    return unauthorized("Invalid host credential.", "invalid_host_credential")
