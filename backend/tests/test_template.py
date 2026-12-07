"""Static checks on template.yaml: schema parity, security settings and naming."""

from pathlib import Path

import pytest
import yaml

from shared.config import get_settings
from shared.schema import table_definitions

TEMPLATE = Path(__file__).resolve().parents[2] / "template.yaml"


class _Loader(yaml.SafeLoader):
    pass


def _tag(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return {suffix: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {suffix: loader.construct_sequence(node, deep=True)}
    return {suffix: loader.construct_mapping(node, deep=True)}


_Loader.add_multi_constructor("!", _tag)


@pytest.fixture(scope="module")
def template():
    return yaml.load(TEMPLATE.read_text(), Loader=_Loader)  # noqa: S506 - SafeLoader subclass


def resources(template, rtype):
    return {k: v for k, v in template["Resources"].items() if v["Type"] == rtype}


def test_tables_match_canonical_schema(template):
    tables = resources(template, "AWS::DynamoDB::Table")
    by_logical = {
        "pml-accounts": "AccountsTable",
        "pml-api-keys": "ApiKeysTable",
        "pml-agents": "AgentsTable",
        "pml-messages": "MessagesTable",
    }
    for definition in table_definitions(get_settings()):
        props = tables[by_logical[definition["TableName"]]]["Properties"]
        assert props["KeySchema"] == definition["KeySchema"]
        assert sorted(props["AttributeDefinitions"], key=str) == sorted(definition["AttributeDefinitions"], key=str)
        assert props.get("GlobalSecondaryIndexes", []) == definition.get("GlobalSecondaryIndexes", [])
        assert props["BillingMode"] == "PAY_PER_REQUEST"


def test_tables_are_protected_and_encrypted(template):
    for name, table in resources(template, "AWS::DynamoDB::Table").items():
        assert table["DeletionPolicy"] == "Retain", name
        assert table["UpdateReplacePolicy"] == "Retain", name
        assert table["Properties"]["SSESpecification"]["SSEEnabled"] is True
        assert "DeletionProtectionEnabled" in table["Properties"]


def test_api_key_hash_not_projected(template):
    gsi = template["Resources"]["ApiKeysTable"]["Properties"]["GlobalSecondaryIndexes"][0]
    assert "key_hash" not in gsi["Projection"]["NonKeyAttributes"]


def test_queues(template):
    queue = template["Resources"]["EventsQueue"]["Properties"]
    dlq = template["Resources"]["EventsDeadLetterQueue"]["Properties"]
    assert "pjsmidnightlabs-agent-events" in str(queue["QueueName"])
    assert "pjsmidnightlabs-agent-events-dlq" in str(dlq["QueueName"])
    assert queue["SqsManagedSseEnabled"] and dlq["SqsManagedSseEnabled"]
    assert queue["RedrivePolicy"]["maxReceiveCount"] >= 3
    processor = template["Resources"]["ProcessorFunction"]["Properties"]
    assert queue["VisibilityTimeout"] >= 6 * processor["Timeout"]
    assert processor["Events"]["Queue"]["Properties"]["FunctionResponseTypes"] == ["ReportBatchItemFailures"]


def test_report_route_is_public_and_dashboard_routes_use_jwt(template):
    api = template["Resources"]["HttpApi"]["Properties"]
    assert api["Auth"]["DefaultAuthorizer"] == "CognitoAuthorizer"
    ingestion = template["Resources"]["IngestionFunction"]["Properties"]["Events"]["Report"]["Properties"]
    assert ingestion["Path"] == "/v1/report" and ingestion["Auth"]["Authorizer"] == "NONE"
    dashboard_events = template["Resources"]["DashboardFunction"]["Properties"]["Events"]
    for event in dashboard_events.values():
        assert "Auth" not in event["Properties"], "dashboard routes must inherit the JWT authorizer"
    routes = {(e["Properties"]["Method"], e["Properties"]["Path"]) for e in dashboard_events.values()}
    from dashboard.handler import ROUTES

    assert {tuple(k.split(" ", 1)) for k in ROUTES} == routes


def test_cors_not_wildcard(template):
    cors = template["Resources"]["HttpApi"]["Properties"]["CorsConfiguration"]
    assert cors["AllowOrigins"] != ["*"]
    assert "*" not in str(template["Parameters"]["AllowedOrigins"]["Default"])


def test_no_wildcard_iam_resources(template):
    for name, fn in resources(template, "AWS::Serverless::Function").items():
        for policy in fn["Properties"].get("Policies", []):
            for statement in policy["Statement"]:
                assert statement["Resource"] != "*", name
                actions = statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]]
                assert not any(a.endswith(":*") for a in actions), name
                assert "dynamodb:Scan" not in actions, name


def test_every_function_has_log_group_with_retention(template):
    log_groups = resources(template, "AWS::Logs::LogGroup")
    for name, fn in resources(template, "AWS::Serverless::Function").items():
        ref = fn["Properties"]["LoggingConfig"]["LogGroup"]["Ref"]
        assert "RetentionInDays" in log_groups[ref]["Properties"], name


def test_access_log_format_has_no_headers(template):
    fmt = template["Resources"]["HttpApi"]["Properties"]["AccessLogSettings"]["Format"]
    assert "header" not in fmt.lower() and "authorization" not in fmt.lower()
