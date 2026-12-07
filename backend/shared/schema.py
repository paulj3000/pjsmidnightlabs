"""Canonical DynamoDB table definitions.

Used by tests and the local development server to create tables. A test
asserts these match the CDK definitions in ``amplify/pml/resources.ts`` so the definitions cannot drift.
"""

from __future__ import annotations

from typing import Any

from .config import Settings


def table_definitions(settings: Settings) -> list[dict[str, Any]]:
    return [
        {
            "TableName": settings.accounts_table,
            "KeySchema": [{"AttributeName": "pk", "KeyType": "HASH"}],
            "AttributeDefinitions": [{"AttributeName": "pk", "AttributeType": "S"}],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": settings.api_keys_table,
            "KeySchema": [{"AttributeName": "key_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "key_id", "AttributeType": "S"},
                {"AttributeName": "account_id", "AttributeType": "S"},
                {"AttributeName": "created_at", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "account-index",
                    "KeySchema": [
                        {"AttributeName": "account_id", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {
                        "ProjectionType": "INCLUDE",
                        "NonKeyAttributes": [
                            "name",
                            "prefix",
                            "status",
                            "last_used_at",
                            "expires_at",
                            "revoked_at",
                            "rotated_from",
                            "rotated_to",
                        ],
                    },
                }
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": settings.agents_table,
            "KeySchema": [
                {"AttributeName": "account_id", "KeyType": "HASH"},
                {"AttributeName": "agent_id", "KeyType": "RANGE"},
            ],
            "AttributeDefinitions": [
                {"AttributeName": "account_id", "AttributeType": "S"},
                {"AttributeName": "agent_id", "AttributeType": "S"},
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": settings.messages_table,
            "KeySchema": [
                {"AttributeName": "account_id", "KeyType": "HASH"},
                {"AttributeName": "message_id", "KeyType": "RANGE"},
            ],
            "AttributeDefinitions": [
                {"AttributeName": "account_id", "AttributeType": "S"},
                {"AttributeName": "message_id", "AttributeType": "S"},
                {"AttributeName": "agent_key", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "agent-index",
                    "KeySchema": [
                        {"AttributeName": "agent_key", "KeyType": "HASH"},
                        {"AttributeName": "message_id", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            # v0.2 single-table store for projects, GitHub data, activity and audit (see docs/architecture/database.md).
            "TableName": settings.platform_table,
            "KeySchema": [
                {"AttributeName": "pk", "KeyType": "HASH"},
                {"AttributeName": "sk", "KeyType": "RANGE"},
            ],
            "AttributeDefinitions": [
                {"AttributeName": "pk", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
                {"AttributeName": "gsi1pk", "AttributeType": "S"},
                {"AttributeName": "gsi1sk", "AttributeType": "S"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "gsi1",
                    "KeySchema": [
                        {"AttributeName": "gsi1pk", "KeyType": "HASH"},
                        {"AttributeName": "gsi1sk", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
    ]


def create_tables(client, settings: Settings) -> None:
    for definition in table_definitions(settings):
        client.create_table(**definition)
