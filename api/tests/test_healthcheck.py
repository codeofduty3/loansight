"""The image's health check (api/scripts/healthcheck.py) against a local server."""

from __future__ import annotations

import importlib.util
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "healthcheck.py"
spec = importlib.util.spec_from_file_location("healthcheck", SCRIPT)
healthcheck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(healthcheck)


@pytest.fixture
def server():
    """A server whose /health answers with the status code the test sets."""
    state = {"code": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(state["code"])
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield state, f"http://127.0.0.1:{httpd.server_port}/health"
    httpd.shutdown()


@pytest.mark.parametrize(("code", "exit_code"), [(200, 0), (503, 0), (500, 1), (401, 1)])
def test_answers(server, code, exit_code):
    state, url = server
    state["code"] = code
    assert healthcheck.check(url) == exit_code


def test_no_answer_fails():
    # Port 9 (discard) on localhost: nothing listens, so the connection is refused.
    assert healthcheck.check("http://127.0.0.1:9/health", timeout=0.5) == 1
