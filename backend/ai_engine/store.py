"""Low-level DynamoDB helpers for the AI Engine (platform table only)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from shared import db
from shared.config import get_settings

_ser = TypeSerializer()
_de = TypeDeserializer()


def dynamo(value: Any) -> Any:
    """Floats -> Decimal recursively (DynamoDB rejects floats); drops None inside dicts."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: dynamo(v) for k, v in value.items() if v is not None}
    if isinstance(value, list | tuple):
        return [dynamo(v) for v in value]
    return value


def serialize(values: dict[str, Any]) -> dict[str, Any]:
    return {k: _ser.serialize(dynamo(v)) for k, v in values.items()}


def deserialize(values: dict[str, Any]) -> dict[str, Any]:
    return {k: _de.deserialize(v) for k, v in values.items()}


def table_name() -> str:
    return get_settings().platform_table


def put(item: dict[str, Any], *, condition: str | None = "attribute_not_exists(sk)") -> dict[str, Any]:
    spec: dict[str, Any] = {
        "TableName": table_name(),
        "Item": serialize({k: v for k, v in item.items() if v is not None}),
    }
    if condition:
        spec["ConditionExpression"] = condition
    return {"Put": spec}


def update(
    key: dict[str, str],
    expression: str,
    *,
    names: dict[str, str] | None = None,
    values: dict[str, Any] | None = None,
    condition: str | None = None,
) -> dict[str, Any]:
    spec: dict[str, Any] = {"TableName": table_name(), "Key": serialize(key), "UpdateExpression": expression}
    if names:
        spec["ExpressionAttributeNames"] = names
    if values:
        spec["ExpressionAttributeValues"] = serialize(values)
    if condition:
        spec["ConditionExpression"] = condition
    return {"Update": spec}


def transact(items: list[dict[str, Any]]) -> None:
    db.dynamodb_client().transact_write_items(TransactItems=items)


def cancellation_codes(exc: ClientError) -> list[str]:
    reasons = exc.response.get("CancellationReasons") or []
    if reasons:
        return [str(r.get("Code", "None")) for r in reasons]
    message = exc.response.get("Error", {}).get("Message", "")
    if "[" in message and "]" in message:
        inner = message[message.index("[") + 1 : message.rindex("]")]
        return [part.strip() for part in inner.split(",")]
    return []


def is_cancelled(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") == "TransactionCanceledException"


def get(pk: str, sk: str, *, consistent: bool = True) -> dict[str, Any] | None:
    return db.platform_table().get_item(Key={"pk": pk, "sk": sk}, ConsistentRead=consistent).get("Item")
