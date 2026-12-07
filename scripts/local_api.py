#!/usr/bin/env python3
"""Local development API for Pjs Midnight Labs.

Runs the *real* Lambda handlers (ingestion, processor, dashboard) against an
in-memory AWS emulation (moto), so the React app can be developed and tested
end-to-end without an AWS account.

* ``POST /v1/report`` runs the ingestion handler, then immediately drains the
  in-memory SQS queue through the processor handler (simulating the SQS event
  source mapping).
* Dashboard routes accept ``Authorization: Bearer dev:<user-id>:<email>``
  tokens issued by the frontend's mock auth mode. This is a development-only
  convenience: the server binds to 127.0.0.1 and refuses other hosts.
* GitHub: an in-process fake GitHub (``backend/tests/fake_github.py``) stands in
  for github.com and api.github.com, so the whole connect → track → sync →
  webhook flow works offline. "Install the GitHub App" redirects straight back
  to the app's callback with a demo installation (``demo-org``). Webhooks can
  be sent to ``POST /v1/github/webhook`` signed with ``LOCAL_WEBHOOK_SECRET``.
  Use ``--no-fake-github`` to see the "not configured" state instead.

* QA automated reports: ``POST /v1/qa/reports`` and ``POST /v1/qa/reports/uploads``
  run the QA ingestion handler; accepted reports are drained through the QA
  processor right away. Pre-signed upload URLs are rewritten to a local
  ``/__local_s3/<bucket>`` endpoint that stores the object in the in-memory S3.

* Integrations (v0.4): integration secrets are stored in the in-memory Secrets
  Manager, and sync jobs queued on the in-memory ``integration-sync`` queue are
  drained through ``integrations.processor`` right after each dashboard write.
  The public Trello webhook (``HEAD|POST /v1/integrations/trello/webhooks/<id>``)
  runs ``integrations.webhook`` without dashboard auth, as in AWS.
* SIMULATED Trello: an in-process fake of the Trello API (``backend/tests/fake_trello.py``)
  with demo boards, so "Connect Trello" works offline with the simulated credentials
  printed at start-up (``SIMULATED_TRELLO``). Nothing is sent to trello.com. The
  redirect only works locally: ``TRELLO_API_URL`` is ignored outside the ``local``
  and ``test`` environments (``shared.config``). Use ``--no-fake-trello`` to disable.

* Remote Orchestrator (v0.5): ``/v1/orchestrator/*`` runs ``orchestrator_api.handler`` WITHOUT dev auth,
  exactly as in AWS (no Cognito authorizer): the handler itself authenticates the host credential, or the
  enrollment token for ``register``, and rejects dev/Cognito tokens and reporting API keys. A background
  thread runs the scheduled jobs every ``--maintenance-interval`` seconds (default 5; 0 disables):
  ``execution.maintenance.run`` (lease/deadline expiry, opted-in automatic dispatch) and
  ``hosts.health.evaluate_hosts`` (offline detection). Requests and maintenance never run concurrently.
  Job log downloads are served from the in-memory S3 through a local ``/__local_s3_get/`` URL.
  Execution stays off until you enable it on the website (account, project and host), as in production.
  To demo the whole lifecycle with a SIMULATED host (no AI, no real repository), create an enrollment token
  under Hosts -> Add host, save it to a file, and run ``scripts/simulate_host.py`` (see its docstring):

      umask 077; echo "<token>" > /tmp/pml-token
      python scripts/simulate_host.py --token-file /tmp/pml-token --repository demo-org/web

* AI API (v0.5.2): ``GET /v1/ai/health`` (public) and ``GET /v1/ai/status`` (dev session) run ``ai_api.handler``
  on this same origin; set ``VITE_AI_API_URL=http://127.0.0.1:8787`` to point the app at it (optional: without
  it the app shows AI as "not configured"). No AI provider is ever called. ``--operator`` makes dev users members
  of the ``platform-operators`` group so the readiness page shows the infrastructure section.
  v0.6: every AI API route (settings, providers, usage, runs, knowledge, recommendations, policy, Command Center,
  conversations) is served the same way, path parameters included. ``--ai`` turns the platform AI flag on so an
  account can enable AI with the SIMULATED provider (AI settings page) and run features inline; without it AI stays
  disabled, as in production by default.

Usage:  python scripts/local_api.py [--port 8787] [--no-fake-github] [--no-fake-trello] [--maintenance-interval 5]
        [--operator] [--ai]
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(1, str(ROOT / "backend" / "tests"))  # fake_github, fake_trello (development only)

os.environ.update(
    {
        "AWS_DEFAULT_REGION": "us-west-1",
        "AWS_ACCESS_KEY_ID": "local",
        "AWS_SECRET_ACCESS_KEY": "local",
        "PML_ENVIRONMENT": "local",
        "COGNITO_CLIENT_ID": "local-dev",
        "COGNITO_ISSUER": "local-dev",
    }
)
os.environ.pop("AWS_PROFILE", None)

ALLOWED_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:4173", "http://127.0.0.1:4173"}
DEV_TOKEN = re.compile(r"^dev:([A-Za-z0-9_.@+-]{1,128}):([^\s:]{1,254})$")
FAKE_PREFIX = "/__fake_github"
LOCAL_S3_PREFIX = "/__local_s3/"
QA_BUCKET = "pml-local-qa-evidence"
LOCAL_WEBHOOK_SECRET = "local-webhook-secret-0123456789"
DEMO_INSTALLATION = 1001
DEMO_CODE = "local-dev-code"
LOCAL_S3_GET_PREFIX = "/__local_s3_get/"
JOB_LOG_KEY = re.compile(r"^acct/[\w-]+/jobs/[\w-]+/export/log-[0-9a-z]{26}\.txt$")
ORCHESTRATOR_PREFIX = "/v1/orchestrator/"
ORCHESTRATOR_MAX_BODY = 3 * 1024 * 1024  # above the largest route limit, so the handler answers 413 itself
# One request or one maintenance run at a time (moto's in-memory backends are not thread-safe).
LOCK = threading.Lock()
INTEGRATION_WEBHOOK_PATH = re.compile(r"^/v1/integrations/trello/webhooks/(?P<connectionId>[^/]+)$")
# Credentials accepted by the SIMULATED Trello only (local development; never valid anywhere else).
SIMULATED_TRELLO = {
    "api_key": "simulated-trello-api-key-local-only",
    "token": "simulated-trello-token-local-only",
    "app_secret": "simulated-trello-app-secret-local-only",
}
SIMULATED_TRELLO_API = "https://api.trello.simulated.local/1"


def dashboard_routes() -> list[tuple[str, str, str]]:
    """(method, path regex, route key) for every dashboard route, derived from the handler's table."""
    from dashboard.handler import ROUTES

    routes = []
    for route_key in ROUTES:
        method, path = route_key.split(" ", 1)
        pattern = re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", path)
        routes.append((method, pattern, route_key))
    # Like API Gateway HTTP APIs, a literal segment wins over a path variable at the same position
    # (e.g. GET /v1/integrations/conflicts before GET /v1/integrations/{connectionId}).
    return sorted(routes, key=lambda r: [seg.startswith("{") for seg in r[2].split(" ", 1)[1].split("/")])


def orchestrator_routes() -> list[tuple[str, str, str]]:
    """(method, path regex, route key) for every host-facing Orchestrator API route."""
    from orchestrator_api.handler import ROUTES

    routes = []
    for route_key in ROUTES:
        method, path = route_key.split(" ", 1)
        routes.append((method, re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", path), route_key))
    return sorted(routes, key=lambda r: [seg.startswith("{") for seg in r[2].split(" ", 1)[1].split("/")])


def ai_routes() -> list[tuple[str, str, str]]:
    """(method, path regex, route key) for the AI API (its own API in AWS; same origin locally)."""
    from ai_api.handler import ROUTES

    routes = []
    for route_key in ROUTES:
        method, path = route_key.split(" ", 1)
        routes.append((method, re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", path), route_key))
    return sorted(routes, key=lambda r: [seg.startswith("{") for seg in r[2].split(" ", 1)[1].split("/")])


def run_maintenance() -> dict:
    """One run of the scheduled jobs (EventBridge every minute in AWS)."""
    from execution import maintenance
    from hosts import health

    with LOCK:
        result = {"maintenance": maintenance.run(), "health": health.evaluate_hosts()}
    return result


def start_maintenance_thread(interval: float) -> threading.Thread | None:
    if interval <= 0:
        return None

    def loop() -> None:
        while True:
            time.sleep(interval)
            try:
                run_maintenance()
            except Exception as exc:  # keep the dev server alive; never log data
                sys.stderr.write(f"maintenance run failed: {type(exc).__name__}\n")

    thread = threading.Thread(target=loop, name="pml-local-maintenance", daemon=True)
    thread.start()
    return thread


def install_fake_github(port: int):
    """Configure the GitHub App from a throwaway key and route all GitHub calls to the in-memory fake."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from fake_github import APP_ID, APP_SLUG, FakeGitHub
    from github import client as gh

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()
    ).decode()
    os.environ["GITHUB_APP_CONFIG"] = json.dumps(
        {
            "app_id": APP_ID,
            "app_slug": APP_SLUG,
            "client_id": "Iv1.localdev",
            "client_secret": "local-client-secret",
            "private_key": pem,
            "webhook_secret": LOCAL_WEBHOOK_SECRET,
        }
    )
    os.environ["GITHUB_WEB_URL"] = f"http://127.0.0.1:{port}{FAKE_PREFIX}"
    os.environ["GITHUB_API_URL"] = "https://api.github.local"
    fake = FakeGitHub()
    fake.add_installation(DEMO_INSTALLATION, "demo-org", codes=(DEMO_CODE,))
    fake.add_repo(DEMO_INSTALLATION, 900001, "demo-org/web")
    fake.add_repo(DEMO_INSTALLATION, 900002, "demo-org/api")
    fake.add_repo(DEMO_INSTALLATION, 900003, "demo-org/docs", sample=False)

    def transport(method, url, headers, body):
        parts = urlsplit(url)
        if parts.path.startswith(FAKE_PREFIX):
            url = url.replace(FAKE_PREFIX, "", 1)
        return fake(method, url, headers, body)

    gh.set_transport(transport)
    return fake


def install_fake_trello():
    """Route all Trello API calls to an in-memory SIMULATED Trello with demo boards (local development only)."""
    from fake_trello import FakeTrello

    from integrations.providers import trello as trello_provider

    os.environ["TRELLO_API_URL"] = SIMULATED_TRELLO_API
    fake = FakeTrello()
    fake.me.update(username="simulated-user", fullName="Simulated Trello User")
    fake.keys.add(SIMULATED_TRELLO["api_key"])
    fake.add_token(SIMULATED_TRELLO["token"], fake.me["id"], write=True)
    teammate = fake.add_member("simulated-dev", "Simulated Developer")
    board = fake.add_board("Simulated Product Board", members=[teammate])
    lists = {name: fake.add_list(board, name) for name in ("Backlog", "Doing", "Review", "Done")}
    labels = {name: fake.add_label(board, name, color) for name, color in (("Bug", "red"), ("Feature", "green"))}
    fake.add_custom_field(board, "Estimate", "number")
    login = fake.add_card(
        lists["Backlog"],
        "Login page (simulated card)",
        desc="Simulated Trello card for local development.",
        labels=[labels["Feature"]],
        members=[teammate],
        due="2027-01-15T12:00:00.000Z",
    )
    fake.add_card(lists["Doing"], "Crash on save (simulated card)", labels=[labels["Bug"]])
    fake.add_card(lists["Review"], "Update onboarding copy (simulated card)")
    fake.add_card(lists["Done"], "Archived card (simulated)", closed=True)
    fake.add_comment(login, "Simulated comment: please add SSO later", teammate)
    other = fake.add_board("Simulated Ops Board")
    for name in ("To do", "Done"):
        fake.add_list(other, name)
    trello_provider.set_transport(fake)
    return fake


def build_app():
    import boto3

    from dashboard import handler as dashboard
    from github import processor as github_processor
    from github import webhook
    from ingestion import handler as ingestion
    from processor import handler as processor
    from shared import db
    from shared.config import get_settings
    from shared.schema import create_tables

    db.reset_clients()
    sqs = boto3.client("sqs")
    os.environ["DLQ_URL"] = sqs.create_queue(QueueName="pjsmidnightlabs-agent-events-dlq")["QueueUrl"]
    os.environ["QUEUE_URL"] = sqs.create_queue(QueueName="pjsmidnightlabs-agent-events")["QueueUrl"]
    os.environ["GITHUB_DLQ_URL"] = sqs.create_queue(QueueName="pjsmidnightlabs-github-events-dlq")["QueueUrl"]
    os.environ["GITHUB_QUEUE_URL"] = sqs.create_queue(QueueName="pjsmidnightlabs-github-events")["QueueUrl"]
    os.environ["QA_DLQ_URL"] = sqs.create_queue(QueueName="pjsmidnightlabs-qa-reports-dlq")["QueueUrl"]
    os.environ["QA_QUEUE_URL"] = sqs.create_queue(QueueName="pjsmidnightlabs-qa-reports")["QueueUrl"]
    os.environ["INTEGRATION_DLQ_URL"] = sqs.create_queue(QueueName="pjsmidnightlabs-integration-sync-dlq")["QueueUrl"]
    os.environ["INTEGRATION_QUEUE_URL"] = sqs.create_queue(QueueName="pjsmidnightlabs-integration-sync")["QueueUrl"]
    # Integration credentials live in the in-memory Secrets Manager (moto), as in AWS.
    os.environ["INTEGRATION_SECRET_PREFIX"] = "pml-local"
    region = os.environ["AWS_DEFAULT_REGION"]
    boto3.client("s3").create_bucket(Bucket=QA_BUCKET, CreateBucketConfiguration={"LocationConstraint": region})
    os.environ["QA_EVIDENCE_BUCKET"] = QA_BUCKET
    os.environ["JOB_LOGS_BUCKET"] = QA_BUCKET  # as in AWS: job log exports live in the QA evidence bucket
    create_tables(boto3.client("dynamodb"), get_settings())
    from ai_api import handler as ai_api
    from integrations import processor as integration_processor
    from integrations import webhook as integration_webhook
    from orchestrator_api import handler as orchestrator_api
    from qa import ingest as qa_ingest
    from qa import processor as qa_processor

    def drain_queue(url: str, consumer) -> None:
        for _ in range(50):
            msgs = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages", [])
            if not msgs:
                return
            records = [{"messageId": m["MessageId"], "body": m["Body"]} for m in msgs]
            result = consumer({"Records": records}, None)
            failed = {f["itemIdentifier"] for f in result["batchItemFailures"]}
            for m in msgs:
                if m["MessageId"] not in failed:
                    sqs.delete_message(QueueUrl=url, ReceiptHandle=m["ReceiptHandle"])
            if failed:
                return

    def drain() -> None:
        drain_queue(os.environ["QUEUE_URL"], processor.handler)
        drain_queue(os.environ["GITHUB_QUEUE_URL"], github_processor.handler)
        drain_queue(os.environ["QA_QUEUE_URL"], qa_processor.handler)
        # Sync jobs can queue follow-up jobs (reconcile -> sync); a few rounds empty the queue.
        drain_queue(os.environ["INTEGRATION_QUEUE_URL"], integration_processor.handler)

    return {
        "dashboard": dashboard,
        "ingestion": ingestion,
        "qa_ingest": qa_ingest,
        "webhook": webhook,
        "integration_webhook": integration_webhook,
        "orchestrator_api": orchestrator_api,
        "ai_api": ai_api,
        "drain": drain,
    }


def local_webhook_event(method: str, path: str, connection_id: str, headers=None, body=None) -> dict:
    return {
        "version": "2.0",
        "routeKey": f"{method} /v1/integrations/trello/webhooks/{{connectionId}}",
        "rawPath": path,
        "headers": headers or {},
        "pathParameters": {"connectionId": connection_id},
        "body": body,
        "isBase64Encoded": False,
        "requestContext": {"requestId": "local", "http": {"method": method, "path": path}},
    }


def store_local_upload(content_type: str, raw: bytes) -> tuple[int, str]:
    """Accept a pre-signed-POST style multipart upload and store it in the in-memory S3 (development only)."""
    from email.parser import BytesParser
    from email.policy import HTTP

    import boto3

    if not content_type.lower().startswith("multipart/form-data"):
        return 400, "expected multipart/form-data"
    message = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + raw)
    fields: dict[str, str] = {}
    data: bytes | None = None
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if name == "file":
            data = part.get_payload(decode=True) or b""
        elif name:
            fields[name] = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
    key = fields.get("key", "")
    if data is None or not re.fullmatch(r"acct/[\w-]+/projects/prj_[0-9a-z]{26}/qa-reports/upl_[0-9a-z]{26}", key):
        return 400, "missing file or invalid key"
    boto3.client("s3").put_object(Bucket=QA_BUCKET, Key=key, Body=data, ServerSideEncryption="AES256")
    return 204, ""


class Handler(BaseHTTPRequestHandler):
    app: dict = {}
    routes: list[tuple[str, str, str]] = []
    orchestrator_routes: list[tuple[str, str, str]] = []
    ai_routes: list[tuple[str, str, str]] = []
    # --operator: dev users are members of the Cognito group platform-operators (readiness infrastructure view).
    operator = False
    fake_github = None
    server_version = "pml-local"

    def log_message(self, fmt, *args):  # quieter, and never logs headers
        sys.stderr.write("{} {}\n".format(self.command, self.path.split("?")[0]))

    def _cors(self) -> dict[str, str]:
        origin = self.headers.get("Origin", "")
        if origin in ALLOWED_ORIGINS:
            return {
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Headers": "authorization, content-type",
                "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
                "Vary": "Origin",
            }
        return {}

    def _send(self, status: int, body: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        for k, v in {**(headers or {}), **self._cors()}.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body.encode())

    def do_OPTIONS(self):
        self._send(204, "")

    def _fake_github_page(self, parts) -> None:
        """The fake "install the GitHub App" page: approve immediately and return to the app's callback."""
        query = dict(parse_qsl(parts.query))
        if self.fake_github is None or not re.fullmatch(rf"{FAKE_PREFIX}/apps/[\w-]+/installations/new", parts.path):
            return self._send(404, json.dumps({"message": "Not Found"}), {"Content-Type": "application/json"})
        origin = self.headers.get("Referer", "http://localhost:5173/").split("/github")[0].rstrip("/")
        if not any(origin.startswith(o) for o in ALLOWED_ORIGINS):
            origin = "http://localhost:5173"
        target = f"{origin}/github/callback?" + urlencode(
            {
                "code": DEMO_CODE,
                "installation_id": DEMO_INSTALLATION,
                "setup_action": "install",
                "state": query.get("state", ""),
            }
        )
        self.send_response(302)
        self.send_header("Location", target)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle(self):
        with LOCK:
            self._handle_locked()

    def _local_log_download(self, parts) -> None:
        """Serve a job log export from the in-memory S3 (stands in for the pre-signed S3 GET)."""
        import boto3
        from botocore.exceptions import ClientError

        key = parts.path[len(LOCAL_S3_GET_PREFIX) :]
        if not JOB_LOG_KEY.fullmatch(key):
            return self._send(404, "")
        try:
            obj = boto3.client("s3").get_object(Bucket=QA_BUCKET, Key=key)
        except ClientError:
            return self._send(404, "")
        body = obj["Body"].read().decode("utf-8", "replace")
        name = key.rsplit("/", 3)[1]
        headers = {
            "Content-Type": "text/plain; charset=utf-8",
            "Content-Disposition": f'attachment; filename="{name}-log.txt"',
        }
        return self._send(200, body, headers)

    def _dev_claims(self, headers: dict) -> dict | None:
        """Access-token claims for a ``dev:<user-id>:<email>`` token (what the JWT authorizer passes in AWS)."""
        auth = headers.get("authorization", "")
        token = auth[7:] if auth.lower().startswith("bearer ") else ""
        tm = DEV_TOKEN.match(token)
        if not tm:
            return None
        claims = {
            "sub": tm.group(1),
            "email": tm.group(2),
            "token_use": "access",
            "client_id": "local-dev",
            "iss": "local-dev",
            "exp": "4102444800",
        }
        if self.operator:
            claims["cognito:groups"] = "[platform-operators]"  # the string form the HTTP API authorizer passes
        return claims

    def _orchestrator(self, parts, event: dict) -> None:
        """Host-facing API: no dev auth (the handler authenticates host credentials / enrollment tokens)."""
        for method, pattern, route_key in self.orchestrator_routes:
            match = re.fullmatch(pattern, parts.path)
            if method == self.command and match:
                event["routeKey"] = route_key
                event["pathParameters"] = match.groupdict() or None
                resp = self.app["orchestrator_api"].handler(event, None)
                return self._send(resp["statusCode"], resp["body"], resp.get("headers"))
        return self._send(404, json.dumps({"message": "Not Found"}), {"Content-Type": "application/json"})

    def _handle_locked(self):
        dashboard, ingestion, drain = self.app["dashboard"], self.app["ingestion"], self.app["drain"]
        parts = urlsplit(self.path)
        if self.command == "GET" and parts.path.startswith(FAKE_PREFIX):
            return self._fake_github_page(parts)
        if self.command == "GET" and parts.path.startswith(LOCAL_S3_GET_PREFIX):
            return self._local_log_download(parts)
        length = int(self.headers.get("Content-Length") or 0)
        if self.command == "POST" and parts.path == f"{LOCAL_S3_PREFIX}{QA_BUCKET}":
            if length > 50 * 1024 * 1024:
                return self._send(413, "")
            status, message = store_local_upload(self.headers.get("Content-Type", ""), self.rfile.read(length))
            return self._send(status, message)
        orchestrator = parts.path.startswith(ORCHESTRATOR_PREFIX)
        if orchestrator and length > ORCHESTRATOR_MAX_BODY:
            return self._send(413, json.dumps({"message": "Request Entity Too Large"}))
        cap = ORCHESTRATOR_MAX_BODY if orchestrator else 1_048_576
        body = self.rfile.read(min(length, cap)).decode("utf-8", "replace") if length else None
        headers = {k.lower(): v for k, v in self.headers.items()}
        query = dict(parse_qsl(parts.query)) or None
        event = {
            "version": "2.0",
            "rawPath": parts.path,
            "headers": headers,
            "queryStringParameters": query,
            "body": body,
            "isBase64Encoded": False,
            "requestContext": {"requestId": "local", "http": {"method": self.command, "path": parts.path}},
        }
        if orchestrator:
            return self._orchestrator(parts, event)
        if self.command == "POST" and parts.path == "/v1/report":
            event["routeKey"] = "POST /v1/report"
            resp = ingestion.handler(event, None)
            if resp["statusCode"] == 202:
                drain()
            return self._send(resp["statusCode"], resp["body"], resp["headers"])
        if self.command == "POST" and parts.path in ("/v1/qa/reports", "/v1/qa/reports/uploads"):
            event["routeKey"] = f"POST {parts.path}"
            resp = self.app["qa_ingest"].handler(event, None)
            if resp["statusCode"] == 202:
                drain()
            elif resp["statusCode"] == 201:
                payload = json.loads(resp["body"])
                host = self.headers.get("Host", "127.0.0.1")
                payload["upload"]["url"] = f"http://{host}{LOCAL_S3_PREFIX}{QA_BUCKET}"
                resp["body"] = json.dumps(payload)
            return self._send(resp["statusCode"], resp["body"], resp["headers"])
        webhook_match = INTEGRATION_WEBHOOK_PATH.match(parts.path)
        if webhook_match and self.command in ("HEAD", "POST"):
            # Public provider webhook: no dashboard auth (authenticated by the Trello signature).
            event["routeKey"] = f"{self.command} /v1/integrations/trello/webhooks/{{connectionId}}"
            event["pathParameters"] = webhook_match.groupdict()
            resp = self.app["integration_webhook"].handler(event, None)
            if self.command == "POST":
                drain()
            return self._send(resp["statusCode"], resp.get("body") or "", resp.get("headers"))
        if self.command == "POST" and parts.path == "/v1/github/webhook":
            event["routeKey"] = "POST /v1/github/webhook"
            resp = self.app["webhook"].handler(event, None)
            drain()
            return self._send(resp["statusCode"], resp["body"], resp["headers"])

        unauthorized = (401, json.dumps({"message": "Unauthorized"}), {"Content-Type": "application/json"})
        for method, pattern, route_key in self.ai_routes:
            ai_match = re.fullmatch(pattern, parts.path)
            if method == self.command and ai_match:
                # AI API (v0.5.2): health is public, everything else needs the same (dev) session as the dashboard.
                event["routeKey"] = route_key
                event["pathParameters"] = ai_match.groupdict() or None
                if self.app["ai_api"].ROUTES[route_key].authenticated:
                    claims = self._dev_claims(headers)
                    if claims is None:
                        return self._send(*unauthorized)
                    event["requestContext"]["authorizer"] = {"jwt": {"claims": claims}}
                resp = self.app["ai_api"].handler(event, None)
                if self.command != "GET":
                    drain()  # an applied recommendation can emit task events / integration syncs
                return self._send(resp["statusCode"], resp["body"], resp["headers"])
        for method, pattern, route_key in self.routes:
            match = re.fullmatch(pattern, parts.path)
            if method == self.command and match:
                claims = self._dev_claims(headers)
                if claims is None:
                    return self._send(*unauthorized)
                event["routeKey"] = route_key
                event["pathParameters"] = match.groupdict() or None
                event["requestContext"]["authorizer"] = {"jwt": {"claims": claims}}
                resp = dashboard.handler(event, None)
                if route_key == "GET /v1/jobs/{jobId}/log-download" and resp["statusCode"] == 200:
                    payload = json.loads(resp["body"])
                    key = urlsplit(payload["data"]["url"]).path.lstrip("/")
                    key = key[len(QA_BUCKET) + 1 :] if key.startswith(f"{QA_BUCKET}/") else key
                    host = self.headers.get("Host", "127.0.0.1")
                    payload["data"]["url"] = f"http://{host}{LOCAL_S3_GET_PREFIX}{key}"
                    resp["body"] = json.dumps(payload)
                if self.command != "GET":
                    drain()  # simulate the queue consumers (GitHub syncs/purges, integration syncs)
                return self._send(resp["statusCode"], resp["body"], resp["headers"])
        self._send(404, json.dumps({"message": "Not Found"}), {"Content-Type": "application/json"})

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = _handle


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--no-fake-github", action="store_true", help="leave the GitHub App unconfigured")
    parser.add_argument("--no-fake-trello", action="store_true", help="do not simulate the Trello API")
    parser.add_argument(
        "--maintenance-interval",
        type=float,
        default=5.0,
        help="seconds between runs of job maintenance and host health (0 disables; AWS runs them every minute)",
    )
    parser.add_argument(
        "--operator",
        action="store_true",
        help="treat dev users as members of the platform-operators group (readiness infrastructure section)",
    )
    parser.add_argument(
        "--ai",
        action="store_true",
        help="turn the platform AI flag on (PML_AI_ENABLED=true): accounts can then enable AI with the SIMULATED "
        "provider on the AI settings page. Runs execute inline; no AI provider is ever called.",
    )
    args = parser.parse_args()
    if args.ai:
        os.environ["PML_AI_ENABLED"] = "true"
        os.environ.pop("PML_AI_QUEUE_URL", None)
    # Trello webhook callback URLs point at this server (served by integrations.webhook, as in AWS).
    os.environ["INTEGRATION_WEBHOOK_BASE_URL"] = f"http://127.0.0.1:{args.port}"
    from moto import mock_aws

    with mock_aws():
        if not args.no_fake_github:
            Handler.fake_github = install_fake_github(args.port)
        Handler.app = build_app()
        Handler.routes = dashboard_routes()
        Handler.orchestrator_routes = orchestrator_routes()
        Handler.ai_routes = ai_routes()
        Handler.operator = args.operator
        if not args.no_fake_trello:
            fake_trello = install_fake_trello()
            webhook_handler = Handler.app["integration_webhook"].handler

            def head_check(callback_url: str) -> int:
                # Like Trello, check the callback URL answers HEAD with 200 before creating a webhook.
                path = urlsplit(callback_url or "").path
                match = INTEGRATION_WEBHOOK_PATH.match(path)
                if not match:
                    return 404
                event = local_webhook_event("HEAD", path, match.group("connectionId"))
                return webhook_handler(event, None)["statusCode"]

            fake_trello.head_check = head_check
            print("SIMULATED Trello enabled (local development only; nothing is sent to trello.com).")
            print("  Connect Trello with these simulated credentials:")
            for field, value in SIMULATED_TRELLO.items():
                print(f"    {field}: {value}")
        if start_maintenance_thread(args.maintenance_interval):
            print(f"Job maintenance and host health run every {args.maintenance_interval:g}s.")
        server = HTTPServer(("127.0.0.1", args.port), Handler)
        print(f"Pjs Midnight Labs local API on http://127.0.0.1:{args.port} (in-memory AWS; data is not persisted)")
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()


if __name__ == "__main__":
    main()
