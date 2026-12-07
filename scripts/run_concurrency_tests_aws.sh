#!/usr/bin/env bash
# OPT-IN: runs the same concurrency suite against isolated, NON-PRODUCTION DynamoDB tables in a real AWS account.
# Never run by CI. It creates its own uniquely named tables (same key schema/gsi1 as the CDK tables) and deletes
# them on exit (also on failure / Ctrl-C). It never reads or writes any existing table.
#
# Required:
#   PML_AWS_CONCURRENCY_TEST=1                explicit opt-in
#   AWS_REGION (or AWS_DEFAULT_REGION)        explicit region, e.g. us-west-2
#   PML_AWS_CONCURRENCY_ACCOUNT=<12 digits>   must equal the account of the current credentials (sts)
#   credentials of a SANDBOX account allowed to dynamodb:CreateTable/DeleteTable/DescribeTable and item/transaction
#   calls on arn:aws:dynamodb:<region>:<account>:table/pml-concurrency-test-*
# Optional:
#   PML_CONCURRENCY_TABLE_PREFIX (default pml-concurrency-test; must contain "concurrency-test", never "prod")
#   PML_CONCURRENCY_REPEAT (default 10; every iteration is several real requests and costs a few cents at most)
# Refused: any AWS_ENDPOINT_URL*, a table name containing "prod"/"amplify" or equal to a platform table name.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-python}"
RUN_ID=""

die() { echo "refused: $*" >&2; exit 2; }

[[ "${PML_AWS_CONCURRENCY_TEST:-}" == "1" ]] || die "set PML_AWS_CONCURRENCY_TEST=1 to opt in"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-}}"
[[ -n "$REGION" ]] || die "set AWS_REGION explicitly"
[[ -z "${AWS_ENDPOINT_URL:-}${AWS_ENDPOINT_URL_DYNAMODB:-}${PML_DDB_LOCAL_URL:-}" ]] || \
  die "unset AWS_ENDPOINT_URL, AWS_ENDPOINT_URL_DYNAMODB and PML_DDB_LOCAL_URL"
PREFIX="${PML_CONCURRENCY_TABLE_PREFIX:-pml-concurrency-test}"
shopt -s nocasematch
[[ "$PREFIX" != *prod* ]] || die "table prefix contains 'prod'"
shopt -u nocasematch
[[ "${PML_AWS_CONCURRENCY_ACCOUNT:-}" =~ ^[0-9]{12}$ ]] || die "set PML_AWS_CONCURRENCY_ACCOUNT to the sandbox account id"
command -v aws >/dev/null || die "the aws CLI is required"

ACCOUNT="$(aws sts get-caller-identity --query Account --output text --region "$REGION")"
[[ "$ACCOUNT" == "$PML_AWS_CONCURRENCY_ACCOUNT" ]] || \
  die "current credentials belong to $ACCOUNT, not PML_AWS_CONCURRENCY_ACCOUNT"

# The backend test conftest defaults AWS_ACCESS_KEY_ID to a dummy value when unset: export the real (temporary)
# credentials so pytest uses exactly the account checked above.
eval "$(aws configure export-credentials --format env)"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
export PML_ENVIRONMENT=test

cleanup() {
  local code=$?
  if [[ -n "$RUN_ID" ]]; then
    "$PYTHON" "$ROOT/scripts/concurrency_tables.py" delete --run-id "$RUN_ID" --prefix "$PREFIX" --region "$REGION" \
      || echo "WARNING: delete the tables $PREFIX-$RUN_ID-* manually" >&2
  fi
  exit "$code"
}
trap cleanup EXIT INT TERM

RUN_ID="$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n' | cut -c1-12)"
echo "Creating isolated tables $PREFIX-$RUN_ID-* in account $ACCOUNT ($REGION)" >&2
"$PYTHON" "$ROOT/scripts/concurrency_tables.py" create --run-id "$RUN_ID" --prefix "$PREFIX" --region "$REGION"
export PML_CONCURRENCY_RUN_ID="$RUN_ID"
export PML_CONCURRENCY_TABLE_PREFIX="$PREFIX"
export PML_CONCURRENCY_REPEAT="${PML_CONCURRENCY_REPEAT:-10}"

cd "$ROOT"
set +e
"$PYTHON" -m pytest -p no:cacheprovider -m dynamodb_local -s -q backend/tests/test_concurrency_ddb_local.py "$@" \
  2>&1 | grep -v '"logger": "pml.'
status=${PIPESTATUS[0]}
set -e
exit "$status"
