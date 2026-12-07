#!/usr/bin/env bash
# Runs the genuine concurrency suite (backend/tests/test_concurrency_ddb_local.py, marker dynamodb_local)
# against DynamoDB Local. Nothing here touches AWS.
#
# DynamoDB Local is found or started in this order:
#   1. PML_DDB_LOCAL_URL already set (e.g. a CI service container): used as is.
#   2. DYNAMODB_LOCAL_DIR=<dir with DynamoDBLocal.jar> + java: started from that directory.
#   3. A working docker daemon: the amazon/dynamodb-local image.
#   4. java: the official archive is downloaded from AWS's S3 bucket (checksum verified) into
#      ${XDG_CACHE_HOME:-~/.cache}/pml/dynamodb-local and started.
# The tables (same key schema and gsi1 as the CDK tables) are created under a unique name before pytest
# and deleted on exit; DynamoDB Local is stopped on exit if this script started it.
#
# Env: PML_CONCURRENCY_REPEAT (iterations per race, default 20), PML_DDB_LOCAL_PORT (default 8000).
# Extra arguments are passed to pytest, e.g. scripts/run_concurrency_tests.sh -k claim
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PML_DDB_LOCAL_PORT:-8000}"
PYTHON="${PYTHON:-python}"
ARCHIVE_URL="https://s3.us-west-2.amazonaws.com/dynamodb-local/dynamodb_local_latest.tar.gz"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/pml/dynamodb-local"
STARTED_PID=""
STARTED_CONTAINER=""
RUN_ID=""

export AWS_ACCESS_KEY_ID="${AWS_ACCESS_KEY_ID_DDB_LOCAL:-local}"
export AWS_SECRET_ACCESS_KEY="${AWS_SECRET_ACCESS_KEY_DDB_LOCAL:-local}"
export AWS_DEFAULT_REGION="us-west-1"
export AWS_REGION="us-west-1"
unset AWS_PROFILE AWS_SESSION_TOKEN PML_AWS_CONCURRENCY_TEST || true

cleanup() {
  local code=$?
  if [[ -n "$RUN_ID" && -n "${PML_DDB_LOCAL_URL:-}" ]]; then
    "$PYTHON" "$ROOT/scripts/concurrency_tables.py" delete --run-id "$RUN_ID" --endpoint "$PML_DDB_LOCAL_URL" \
      >/dev/null 2>&1 || true
  fi
  if [[ -n "$STARTED_PID" ]]; then kill "$STARTED_PID" 2>/dev/null || true; fi
  if [[ -n "$STARTED_CONTAINER" ]]; then docker rm -f "$STARTED_CONTAINER" >/dev/null 2>&1 || true; fi
  exit "$code"
}
trap cleanup EXIT INT TERM

wait_ready() {
  local url="$1"
  for _ in $(seq 1 60); do
    if curl -s --noproxy '*' -o /dev/null "$url"; then return 0; fi
    sleep 1
  done
  echo "DynamoDB Local did not become ready at $url" >&2
  return 1
}

start_jar() {
  local dir="$1"
  command -v java >/dev/null || { echo "java is required to run DynamoDBLocal.jar" >&2; return 1; }
  (cd "$dir" && exec java -Djava.library.path=./DynamoDBLocal_lib -jar DynamoDBLocal.jar \
    -inMemory -sharedDb -disableTelemetry -port "$PORT") >"${TMPDIR:-/tmp}/pml-dynamodb-local.log" 2>&1 &
  STARTED_PID=$!
}

download_jar() {
  mkdir -p "$CACHE"
  if [[ ! -f "$CACHE/DynamoDBLocal.jar" ]]; then
    local tmp
    tmp="$(mktemp -d)"
    echo "Downloading DynamoDB Local from $ARCHIVE_URL" >&2
    if ! curl -fsSL -o "$tmp/ddb.tgz" "$ARCHIVE_URL" || ! curl -fsSL -o "$tmp/ddb.sha256" "$ARCHIVE_URL.sha256"; then
      echo "Download blocked or failed (host: s3.us-west-2.amazonaws.com)." >&2
      echo "Set DYNAMODB_LOCAL_DIR to an extracted DynamoDB Local, start docker, or set PML_DDB_LOCAL_URL." >&2
      return 1
    fi
    local expected actual
    expected="$(cut -d' ' -f1 "$tmp/ddb.sha256")"
    actual="$(sha256sum "$tmp/ddb.tgz" | cut -d' ' -f1)"
    if [[ "$expected" != "$actual" ]]; then
      echo "Checksum mismatch for DynamoDB Local archive" >&2
      return 1
    fi
    tar xzf "$tmp/ddb.tgz" -C "$CACHE"
    rm -rf "$tmp"
  fi
}

if [[ -z "${PML_DDB_LOCAL_URL:-}" ]]; then
  export PML_DDB_LOCAL_URL="http://127.0.0.1:$PORT"
  if curl -s --noproxy '*' -o /dev/null "$PML_DDB_LOCAL_URL"; then
    echo "Port $PORT is already in use; set PML_DDB_LOCAL_URL to reuse a running DynamoDB Local." >&2
    exit 1
  fi
  if [[ -n "${DYNAMODB_LOCAL_DIR:-}" ]]; then
    start_jar "$DYNAMODB_LOCAL_DIR"
  elif command -v docker >/dev/null && docker info >/dev/null 2>&1; then
    STARTED_CONTAINER="pml-ddb-local-$$"
    docker run -d --rm --name "$STARTED_CONTAINER" -p "127.0.0.1:$PORT:8000" amazon/dynamodb-local:latest \
      -jar DynamoDBLocal.jar -inMemory -sharedDb -disableTelemetry >/dev/null
  else
    download_jar
    start_jar "$CACHE"
  fi
fi
wait_ready "$PML_DDB_LOCAL_URL"
echo "DynamoDB Local: $PML_DDB_LOCAL_URL" >&2

RUN_ID="$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n' | cut -c1-12)"
"$PYTHON" "$ROOT/scripts/concurrency_tables.py" create --run-id "$RUN_ID" --endpoint "$PML_DDB_LOCAL_URL"
export PML_CONCURRENCY_RUN_ID="$RUN_ID"
export PML_CONCURRENCY_REPEAT="${PML_CONCURRENCY_REPEAT:-20}"

cd "$ROOT"
set +e
"$PYTHON" -m pytest -p no:cacheprovider -m dynamodb_local -s -q backend/tests/test_concurrency_ddb_local.py "$@" \
  2>&1 | grep -v '"logger": "pml.'
status=${PIPESTATUS[0]}
set -e
exit "$status"
