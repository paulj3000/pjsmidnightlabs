"""Opt-in harness for GENUINE concurrency tests against a real DynamoDB engine (not moto).

moto serialises requests and is not thread-safe, so ``test_execution_claim.py`` can only interleave stale
snapshots sequentially. These helpers point the real handlers at an engine that runs requests concurrently and
evaluates conditional writes and transactions itself:

* **DynamoDB Local** (default, opt-in): ``PML_DDB_LOCAL_URL=http://127.0.0.1:8000``.
  ``scripts/run_concurrency_tests.sh`` starts DynamoDB Local and sets it.
* **Isolated non-production AWS tables** (opt-in, never run by CI): ``PML_AWS_CONCURRENCY_TEST=1`` plus an explicit
  ``AWS_REGION``/``AWS_DEFAULT_REGION``. ``scripts/run_concurrency_tests_aws.sh`` is the documented entry point.
  Tables are created with a unique prefix and deleted at the end of the session; names containing ``prod`` or equal
  to a platform table name are refused.

When neither is configured every test using the ``ddb`` fixture is skipped, so the default ``pytest`` run stays
green without DynamoDB Local.

Each worker thread gets its own boto3 session/client (a Lambda instance owns its clients; boto3 resources are not
thread-safe). Threads are released together by a ``threading.Barrier`` so requests really overlap on the server.
"""

from __future__ import annotations

import os
import random
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import boto3
import pytest
from botocore.config import Config
from concurrency_tables import TABLE_ENV, create_tables, delete_tables, table_names

LOCAL_URL_ENV = "PML_DDB_LOCAL_URL"
AWS_OPT_IN_ENV = "PML_AWS_CONCURRENCY_TEST"
REPEAT_ENV = "PML_CONCURRENCY_REPEAT"
DEFAULT_REPEAT = 20
_CLIENT_CONFIG = Config(retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=5, read_timeout=30)


def repeat() -> int:
    """Iterations per race (``PML_CONCURRENCY_REPEAT``, default 20)."""
    try:
        return max(1, int(os.environ.get(REPEAT_ENV, DEFAULT_REPEAT)))
    except ValueError:
        return DEFAULT_REPEAT


def backend_mode() -> str | None:
    if os.environ.get(LOCAL_URL_ENV):
        return "local"
    if os.environ.get(AWS_OPT_IN_ENV) == "1":
        return "aws"
    return None


def region() -> str | None:
    return os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")


def _session_client(endpoint: str | None):
    session = boto3.session.Session()
    return session.client("dynamodb", endpoint_url=endpoint, config=_CLIENT_CONFIG, region_name=region())


def _session_resource(endpoint: str | None):
    session = boto3.session.Session()
    return session.resource("dynamodb", endpoint_url=endpoint, config=_CLIENT_CONFIG, region_name=region())


class ThreadLocalClients:
    """Replacement for ``shared.db.dynamodb``/``dynamodb_client``: one boto3 session per thread."""

    def __init__(self, endpoint: str | None) -> None:
        self.endpoint = endpoint
        self.local = threading.local()

    def resource(self):
        if getattr(self.local, "resource", None) is None:
            self.local.resource = _session_resource(self.endpoint)
        return self.local.resource

    def client(self):
        if getattr(self.local, "client", None) is None:
            self.local.client = _session_client(self.endpoint)
        return self.local.client

    def clear(self) -> None:
        self.local = threading.local()


@pytest.fixture(scope="session", name="ddb_tables")
def ddb_tables_fixture() -> Iterator[dict[str, Any]]:
    mode = backend_mode()
    if mode is None:
        pytest.skip(f"set {LOCAL_URL_ENV} (DynamoDB Local) or {AWS_OPT_IN_ENV}=1 to run real concurrency tests")
    endpoint = os.environ.get(LOCAL_URL_ENV) if mode == "local" else None
    if mode == "aws":
        if not region():
            pytest.fail("PML_AWS_CONCURRENCY_TEST=1 requires an explicit AWS_REGION or AWS_DEFAULT_REGION")
        if os.environ.get("AWS_ENDPOINT_URL_DYNAMODB") or os.environ.get("AWS_ENDPOINT_URL"):
            pytest.fail("unset AWS_ENDPOINT_URL* for the AWS procedure")
    prefix = os.environ.get("PML_CONCURRENCY_TABLE_PREFIX", "pml-concurrency-test")
    # The run scripts create the tables themselves (PML_CONCURRENCY_RUN_ID) and delete them on exit.
    owned_by_script = bool(os.environ.get("PML_CONCURRENCY_RUN_ID"))
    run_id = os.environ.get("PML_CONCURRENCY_RUN_ID") or uuid.uuid4().hex[:10]
    names = table_names(run_id, prefix)
    if not owned_by_script:
        create_tables(names, endpoint, region())
    try:
        yield {"mode": mode, "endpoint": endpoint, "names": names}
    finally:
        if not owned_by_script:
            delete_tables(names, endpoint, region())


@pytest.fixture(name="ddb")
def ddb_fixture(ddb_tables, monkeypatch) -> Iterator[dict[str, Any]]:
    """Real handlers against the opt-in engine; a fresh signed-in user (= fresh account) per test."""
    from backend_helpers import CLIENT_ID, ISSUER
    from shared import db

    for kind, name in ddb_tables["names"].items():
        monkeypatch.setenv(TABLE_ENV[kind], name)
    monkeypatch.setenv("COGNITO_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("COGNITO_ISSUER", ISSUER)
    monkeypatch.setenv("PML_ENVIRONMENT", "test")
    monkeypatch.delenv("API_KEY_PEPPER", raising=False)
    monkeypatch.delenv("GITHUB_APP_CONFIG", raising=False)
    clients = ThreadLocalClients(ddb_tables["endpoint"])
    db.reset_clients()
    monkeypatch.setattr(db, "dynamodb", clients.resource)
    monkeypatch.setattr(db, "dynamodb_client", clients.client)
    yield {**ddb_tables, "sub": f"race-{uuid.uuid4().hex[:12]}"}
    clients.clear()  # monkeypatch restores the cached accessors afterwards


# ---------------------------------------------------------------- racing


class Outcome:
    __slots__ = ("error", "seconds", "value")

    def __init__(self, value: Any = None, error: BaseException | None = None, seconds: float = 0.0) -> None:
        self.value = value
        self.error = error
        self.seconds = seconds

    @property
    def status(self) -> int | None:
        """HTTP status when the call returned ``(status, body)``."""
        if isinstance(self.value, tuple) and self.value and isinstance(self.value[0], int):
            return self.value[0]
        return None

    @property
    def body(self) -> Any:
        return self.value[1] if isinstance(self.value, tuple) and len(self.value) > 1 else None

    @property
    def code(self) -> str | None:
        body = self.body
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            return body["error"].get("code")
        return getattr(self.error, "code", None)

    def __repr__(self) -> str:
        if self.error is not None:
            return f"Outcome(error={self.error!r})"
        return f"Outcome(status={self.status}, code={self.code})"


def race(*calls: Callable[[], Any], timeout: float = 60.0, jitter: float = 0.0) -> list[Outcome]:
    """Run every call on its own thread, released at the same instant by a barrier. Results keep call order.

    ``jitter`` (seconds) delays each call by a random amount after the barrier so that, over many repetitions,
    every interleaving is exercised and not only the one favoured by the faster code path."""
    barrier = threading.Barrier(len(calls))
    results: list[Outcome | None] = [None] * len(calls)

    def runner(index: int, fn: Callable[[], Any]) -> None:
        try:
            barrier.wait(timeout)
        except threading.BrokenBarrierError as exc:
            results[index] = Outcome(error=exc)
            return
        if jitter:
            time.sleep(random.uniform(0, jitter))
        started = time.monotonic()
        try:
            results[index] = Outcome(value=fn(), seconds=time.monotonic() - started)
        except BaseException as exc:  # recorded, asserted by the test
            results[index] = Outcome(error=exc, seconds=time.monotonic() - started)

    threads = [threading.Thread(target=runner, args=(i, fn), daemon=True) for i, fn in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout)
        if thread.is_alive():
            raise AssertionError("a racing call did not finish in time")
    return [r if r is not None else Outcome(error=RuntimeError("no result")) for r in results]


def no_server_errors(outcomes: list[Outcome]) -> None:
    """No call may crash or return a 5xx: every loser must get a clean 4xx."""
    for outcome in outcomes:
        assert outcome.error is None, outcome
        if outcome.status is not None:
            assert outcome.status < 500, (outcome.status, outcome.body)


class Stats:
    """Counts of observed race outcomes, printed by the run script for the documentation."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.counts: dict[str, int] = {}
        self.runs = 0
        self.requests = 0

    def add(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n

    def report(self) -> str:
        parts = ", ".join(f"{k}={v}" for k, v in sorted(self.counts.items()))
        line = f"[concurrency] {self.name}: runs={self.runs} requests={self.requests} {parts}"
        print(line)
        return line
