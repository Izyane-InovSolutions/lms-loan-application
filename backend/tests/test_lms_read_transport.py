"""Compare the actual Node and Python LMS readers against a local HTTP stand-in."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import threading
from urllib.parse import parse_qs, urlsplit

import pytest

from applications.lms import Frappe
from tests import golden
from .node_env import offline_env

MODULE = "test_lms_read_transport"


@pytest.mark.parametrize("auth,path", [("token", "/lookup"), ("password", "/lookup"), ("password", "/expired"), ("token", "/missing"), ("token", "/denied"), ("token", "/busy"), ("token", "/redirect"), ("token", "escape")])
def test_lms_read_transport_matches_node(auth, path):
    state = {"calls": [], "logins": 0, "busy": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            self.answer()
        def do_GET(self):
            self.answer()
        def answer(self):
            target = urlsplit(self.path)
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            body = json.loads(raw) if raw else None
            state["calls"].append({"method": self.command, "path": target.path, "query": parse_qs(target.query), "body": body,
                                   "authorization": self.headers.get("Authorization"), "cookie": self.headers.get("Cookie")})
            status = 200
            payload = {"message": {"data": [{"name": "earlier-1", "amount": 1000}]}}
            if target.path == "/login":
                state["logins"] += 1
                payload = {"message": {"sid": f"sid-{state['logins']}"}}
            elif target.path == "/expired" and self.headers.get("Cookie") == "sid=sid-1":
                status, payload = 401, {"message": "Expired"}
            elif target.path == "/missing":
                status, payload = 404, {}
            elif target.path == "/denied":
                status, payload = 403, {"_server_messages": json.dumps([json.dumps({"message": "Invalid API key or secret."})])}
            elif target.path == "/busy":
                state["busy"] += 1
                if state["busy"] < 3:
                    status, payload = 503, {"message": "Busy"}
            elif target.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{self.server.server_port}/lookup")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            encoded = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    config = {"baseUrl": f"http://127.0.0.1:{server.server_port}", "authMethod": auth, "apiKey": "test-key", "apiSecret": "test-secret",
              "username": "test-user", "password": "test-password", "timeoutSeconds": 5,
              "methods": {"login": "/login", "byEmail": f"//localhost:{server.server_port}/lookup" if path == "escape" else path}}
    script = """
import {createFrappeLms} from './api/_lib/lms/frappe.js';
let s='';for await(const c of process.stdin)s+=c;
try { console.log(JSON.stringify({value:await createFrappeLms(JSON.parse(s)).listByEmail('earlier+test@parity.test')})); }
catch(e) { console.log(JSON.stringify({error:e.message,status:e.status??null,uncertain:Boolean(e.uncertain)})); }
"""
    def run_node():
        # Node's answer plus every request the stand-in saw Node send.
        result = subprocess.run([golden.node_executable(), "--input-type=module", "-e", script], cwd=Path(__file__).resolve().parents[2], input=json.dumps(config), capture_output=True, text=True, encoding="utf-8", timeout=30, env=offline_env())
        assert result.returncode == 0, result.stderr
        output = {"result": json.loads(result.stdout), "calls": state["calls"][:]}
        state.update(calls=[], logins=0, busy=0)
        return output

    try:
        # The stand-in's port changes per run; fixtures hold it as a placeholder.
        port = server.server_port
        found = golden.expectations(MODULE, f"{auth}:{path}", config, run_node,
                                    substitutions={"127.0.0.1:<port>": f"127.0.0.1:{port}", "localhost:<port>": f"localhost:{port}"})
        try:
            actual = {"value": Frappe(config).list_by_email("earlier+test@parity.test")}
        except Exception as error:
            actual = {"error": str(error), "status": getattr(error, "status", None), "uncertain": bool(getattr(error, "uncertain", False))}
        for source, _, recorded in found:
            expected, calls = recorded["result"], recorded["calls"]
            assert actual == expected, source
            assert state["calls"] == calls, source
            if path == "/redirect":
                assert calls[-1]["authorization"] is None, source
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
