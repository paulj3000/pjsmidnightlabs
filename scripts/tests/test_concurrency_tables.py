"""Safety rules of the isolated concurrency-test tables (no AWS or DynamoDB Local needed)."""

import concurrency_tables as ct
import pytest


def test_names_are_unique_per_run_and_cover_every_table():
    names = ct.table_names("abc123")
    assert set(names) == set(ct.TABLE_KINDS)
    assert names["platform"] == "pml-concurrency-test-abc123-platform"
    assert ct.table_names("def456")["platform"] != names["platform"]


@pytest.mark.parametrize(
    "name",
    [
        "pml-platform",
        "pml-accounts",
        "pml-platform-concurrency-test-x",
        "prod-concurrency-test-platform",
        "pml-concurrency-test-PROD-platform",
        "amplify-concurrency-test-platform",
        "my-scratch-table",
        "bad name",
    ],
)
def test_dangerous_or_foreign_table_names_are_refused(name):
    with pytest.raises(ValueError):
        ct.check_table_name(name)


@pytest.mark.parametrize("run_id", ["", "AB", "x" * 40, "../x", "abc-123"])
def test_run_ids_are_validated(run_id):
    with pytest.raises(ValueError):
        ct.table_names(run_id)


def test_cli_refuses_prod_prefix_without_calling_aws(capsys):
    assert ct.main(["create", "--run-id", "abc123", "--prefix", "team-prod-concurrency-test"]) == 2
    assert "refused" in capsys.readouterr().err


def test_definitions_match_the_canonical_schema():
    from shared.config import get_settings
    from shared.schema import table_definitions

    definitions = ct._definitions()
    assert definitions == table_definitions(get_settings())
    platform = definitions[ct.TABLE_KINDS.index("platform")]
    assert platform["GlobalSecondaryIndexes"][0]["IndexName"] == "gsi1"
