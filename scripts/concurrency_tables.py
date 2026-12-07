"""Create / delete the isolated DynamoDB tables used by the opt-in concurrency suite.

The tables have exactly the key schema and ``gsi1`` of the CDK tables (``backend/shared/schema.py``, which
``backend/tests`` asserts is in sync with ``amplify/pml/resources.ts``), under unique names::

    <prefix>-<run_id>-{accounts,api_keys,agents,messages,platform}      prefix default: pml-concurrency-test

Safety: every name must contain ``concurrency-test``; names containing ``prod``, ``amplify`` or equal to / starting
with a platform table name (``pml-platform`` …) are refused, for create AND delete. Only tables this tool names are
ever deleted.

Usage::

    python scripts/concurrency_tables.py create --run-id abc123 [--endpoint http://127.0.0.1:8000]
    python scripts/concurrency_tables.py delete --run-id abc123 [--endpoint ...]
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import sys
from pathlib import Path

TABLE_KINDS = ("accounts", "api_keys", "agents", "messages", "platform")
TABLE_ENV = {
    "accounts": "ACCOUNTS_TABLE",
    "api_keys": "API_KEYS_TABLE",
    "agents": "AGENTS_TABLE",
    "messages": "MESSAGES_TABLE",
    "platform": "PLATFORM_TABLE",
}
DEFAULT_PREFIX = "pml-concurrency-test"
PROTECTED_NAMES = frozenset({"pml-platform", "pml-accounts", "pml-api-keys", "pml-agents", "pml-messages"})
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,255}$")
_RUN_ID_RE = re.compile(r"^[a-z0-9]{4,32}$")


def check_table_name(name: str) -> str:
    """Refuse anything that could be a shared or production table."""
    lowered = name.lower()
    if not _NAME_RE.match(name):
        raise ValueError(f"invalid table name {name!r}")
    if "prod" in lowered:
        raise ValueError(f"refusing table name containing 'prod': {name!r}")
    if lowered in PROTECTED_NAMES or lowered.startswith("pml-platform") or "amplify" in lowered:
        raise ValueError(f"refusing platform table name {name!r}")
    if "concurrency-test" not in lowered:
        raise ValueError(f"test tables must contain 'concurrency-test': {name!r}")
    return name


def table_names(run_id: str, prefix: str = DEFAULT_PREFIX) -> dict[str, str]:
    if not _RUN_ID_RE.match(run_id):
        raise ValueError("run id must be 4-32 lowercase letters/digits")
    return {kind: check_table_name(f"{prefix}-{run_id}-{kind}") for kind in TABLE_KINDS}


def _client(endpoint: str | None, region: str | None = None):
    import boto3
    from botocore.config import Config

    config = Config(retries={"max_attempts": 5, "mode": "standard"}, connect_timeout=5, read_timeout=30)
    return boto3.session.Session().client("dynamodb", endpoint_url=endpoint, config=config, region_name=region)


def _definitions():
    backend = str(Path(__file__).resolve().parent.parent / "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)
    from shared.config import get_settings
    from shared.schema import table_definitions

    definitions = table_definitions(get_settings())  # accounts, api_keys, agents, messages, platform
    if len(definitions) != len(TABLE_KINDS):
        raise RuntimeError("shared.schema.table_definitions changed: update TABLE_KINDS")
    return definitions


def create_tables(names: dict[str, str], endpoint: str | None, region: str | None = None) -> None:
    client = _client(endpoint, region)
    for kind, definition in zip(TABLE_KINDS, _definitions(), strict=True):
        client.create_table(**{**definition, "TableName": check_table_name(names[kind])})
    for name in names.values():
        client.get_waiter("table_exists").wait(TableName=name, WaiterConfig={"Delay": 2, "MaxAttempts": 90})


def delete_tables(names: dict[str, str], endpoint: str | None, region: str | None = None) -> None:
    client = _client(endpoint, region)
    for name in names.values():
        check_table_name(name)
        with contextlib.suppress(client.exceptions.ResourceNotFoundException):
            client.delete_table(TableName=name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("action", choices=("create", "delete", "names"))
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--prefix", default=os.environ.get("PML_CONCURRENCY_TABLE_PREFIX", DEFAULT_PREFIX))
    parser.add_argument("--endpoint", default=os.environ.get("PML_DDB_LOCAL_URL") or None)
    parser.add_argument("--region", default=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION"))
    args = parser.parse_args(argv)
    try:
        names = table_names(args.run_id, args.prefix)
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    if args.action == "create":
        create_tables(names, args.endpoint, args.region)
    elif args.action == "delete":
        delete_tables(names, args.endpoint, args.region)
    for kind, name in names.items():
        print(f"{TABLE_ENV[kind]}={name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
