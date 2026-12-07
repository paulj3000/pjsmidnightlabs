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

Usage:  python scripts/local_api.py [--port 8787]
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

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
ROUTES = [
    ("GET", r"/v1/account", "GET /v1/account"),
    ("PATCH", r"/v1/account", "PATCH /v1/account"),
    ("GET", r"/v1/dashboard", "GET /v1/dashboard"),
    ("GET", r"/v1/agents", "GET /v1/agents"),
    ("GET", r"/v1/agents/(?P<agentId>[^/]+)", "GET /v1/agents/{agentId}"),
    ("GET", r"/v1/agents/(?P<agentId>[^/]+)/messages", "GET /v1/agents/{agentId}/messages"),
    ("GET", r"/v1/messages", "GET /v1/messages"),
    ("GET", r"/v1/messages/(?P<messageId>[^/]+)", "GET /v1/messages/{messageId}"),
    ("GET", r"/v1/api-keys", "GET /v1/api-keys"),
    ("POST", r"/v1/api-keys", "POST /v1/api-keys"),
    ("POST", r"/v1/api-keys/(?P<keyId>[^/]+)/rotate", "POST /v1/api-keys/{keyId}/rotate"),
    ("DELETE", r"/v1/api-keys/(?P<keyId>[^/]+)", "DELETE /v1/api-keys/{keyId}"),
]
DEV_TOKEN = re.compile(r"^dev:([A-Za-z0-9_.@+-]{1,128}):([^\s:]{1,254})$")


def build_app():
    import boto3

    from dashboard import handler as dashboard
    from ingestion import handler as ingestion
    from processor import handler as processor
    from shared import db
    from shared.config import get_settings
    from shared.schema import create_tables

    db.reset_clients()
    sqs = boto3.client("sqs")
    os.environ["DLQ_URL"] = sqs.create_queue(QueueName="pjsmidnightlabs-agent-events-dlq")["QueueUrl"]
    os.environ["QUEUE_URL"] = sqs.create_queue(QueueName="pjsmidnightlabs-agent-events")["QueueUrl"]
    create_tables(boto3.client("dynamodb"), get_settings())

    def drain() -> None:
        while True:
            msgs = sqs.receive_message(QueueUrl=os.environ["QUEUE_URL"], MaxNumberOfMessages=10).get("Messages", [])
            if not msgs:
                return
            records = [{"messageId": m["MessageId"], "body": m["Body"]} for m in msgs]
            result = processor.handler({"Records": records}, None)
            failed = {f["itemIdentifier"] for f in result["batchItemFailures"]}
            for m in msgs:
                if m["MessageId"] not in failed:
                    sqs.delete_message(QueueUrl=os.environ["QUEUE_URL"], ReceiptHandle=m["ReceiptHandle"])
            if failed:
                return

    return dashboard, ingestion, drain


class Handler(BaseHTTPRequestHandler):
    app = None
    server_version = "pml-local"

    def log_message(self, fmt, *args):  # quieter, and never logs headers
        sys.stderr.write("{} {}\n".format(self.command, self.path.split("?")[0]))

    def _cors(self) -> dict[str, str]:
        origin = self.headers.get("Origin", "")
        if origin in ALLOWED_ORIGINS:
            return {
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Headers": "authorization, content-type",
                "Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE, OPTIONS",
                "Vary": "Origin",
            }
        return {}

    def _send(self, status: int, body: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        for k, v in {**(headers or {}), **self._cors()}.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())

    def do_OPTIONS(self):
        self._send(204, "")

    def _handle(self):
        dashboard, ingestion, drain = self.app
        parts = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(min(length, 1_048_576)).decode("utf-8", "replace") if length else None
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
        if self.command == "POST" and parts.path == "/v1/report":
            event["routeKey"] = "POST /v1/report"
            resp = ingestion.handler(event, None)
            if resp["statusCode"] == 202:
                drain()
            return self._send(resp["statusCode"], resp["body"], resp["headers"])

        for method, pattern, route_key in ROUTES:
            match = re.fullmatch(pattern, parts.path)
            if method == self.command and match:
                auth = headers.get("authorization", "")
                token = auth[7:] if auth.lower().startswith("bearer ") else ""
                tm = DEV_TOKEN.match(token)
                if not tm:
                    return self._send(
                        401, json.dumps({"message": "Unauthorized"}), {"Content-Type": "application/json"}
                    )
                event["routeKey"] = route_key
                event["pathParameters"] = match.groupdict() or None
                event["requestContext"]["authorizer"] = {
                    "jwt": {
                        "claims": {
                            "sub": tm.group(1),
                            "email": tm.group(2),
                            "token_use": "access",
                            "client_id": "local-dev",
                            "iss": "local-dev",
                            "exp": "4102444800",
                        }
                    }
                }
                resp = dashboard.handler(event, None)
                return self._send(resp["statusCode"], resp["body"], resp["headers"])
        self._send(404, json.dumps({"message": "Not Found"}), {"Content-Type": "application/json"})

    do_GET = do_POST = do_PATCH = do_DELETE = _handle


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    from moto import mock_aws

    with mock_aws():
        Handler.app = build_app()
        server = HTTPServer(("127.0.0.1", args.port), Handler)
        print(f"Pjs Midnight Labs local API on http://127.0.0.1:{args.port} (in-memory AWS; data is not persisted)")
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()


if __name__ == "__main__":
    main()
