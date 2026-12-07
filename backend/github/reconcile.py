"""Scheduled reconciliation (EventBridge, every few hours).

Webhooks are the incremental sync; this job repairs anything a missed or
failed delivery left behind by queueing a sync for every tracked repository
of every connected installation. Jobs are spread over up to 15 minutes with
SQS delays so a large account does not exhaust its GitHub rate limit at once.
"""

from __future__ import annotations

import logging
from typing import Any

from boto3.dynamodb.conditions import Key

from github.service import _repo_items, enqueue
from shared import db
from shared.logs import get_logger, log
from shared.platform_keys import INSTALLATIONS_GSI, INSTALLATIONS_GSI_PK

logger = get_logger("github-reconcile")


def owned_installations() -> list[dict[str, Any]]:
    table = db.platform_table()
    kwargs: dict[str, Any] = {
        "IndexName": INSTALLATIONS_GSI,
        "KeyConditionExpression": Key("gsi1pk").eq(INSTALLATIONS_GSI_PK),
    }
    items: list[dict[str, Any]] = []
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return items


def handler(event, context):
    accounts = sorted({i["account_id"] for i in owned_installations() if i.get("account_id")})
    queued = 0
    for account_id in accounts:
        for repo in _repo_items(account_id):
            if not repo.get("tracked") or repo.get("access") == "revoked":
                continue
            enqueue(
                {"kind": "sync", "account_id": account_id, "repo_id": int(repo["repo_id"]), "reason": "reconcile"},
                delay_seconds=(queued * 7) % 900,
            )
            queued += 1
    log(logger, logging.INFO, "reconciliation queued", accounts=len(accounts), repositories=queued)
    return {"accounts": len(accounts), "repositories": queued}
