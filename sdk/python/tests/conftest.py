import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FakeServer:
    """Programmable HTTP endpoint that records requests."""

    def __init__(self):
        self.responses = []  # list of (status, body, headers)
        self.default = (202, {"success": True, "message_id": "01TESTMESSAGEID00000000000", "status": "accepted"}, {})
        self.requests = []
        self.lock = threading.Lock()

    def next_response(self):
        with self.lock:
            return self.responses.pop(0) if self.responses else self.default


@pytest.fixture
def server():
    fake = FakeServer()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length)
            with fake.lock:
                fake.requests.append(
                    {"headers": {k.lower(): v for k, v in self.headers.items()}, "body": json.loads(body)}
                )
            status, payload, headers = fake.next_response()
            raw = json.dumps(payload).encode()
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    fake.url = f"http://127.0.0.1:{httpd.server_address[1]}/v1/report"
    yield fake
    httpd.shutdown()
