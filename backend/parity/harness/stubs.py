"""Stand-ins for the outside services the backend calls (ZRA, KYC, LMS, AI providers, …).

One HTTP server per test session, on config.STUB_PORT. Handlers live in backend/parity/stubs/
(one module per area, so they never collide) and register with @route:

    from harness.stubs import route

    @route("POST", "/zra/oauth/token")
    def zra_token(request):
        return 200, {"access_token": "stub-token", "expires_in": 3600}

A handler gets a StubRequest and returns (status, body) or (status, body, headers); a dict
or list body is sent as JSON, bytes or str as they are. The longest matching prefix wins.
Every call is recorded, so a test can assert what the backend sent: stubs.calls("/zra").
"""

import importlib
import json
import pkgutil
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

_routes = []  # (method, prefix, handler)
_calls = []
_lock = threading.Lock()


@dataclass
class StubRequest:
    method: str
    path: str
    query: dict
    headers: dict
    body: bytes

    def json(self):
        return json.loads(self.body or b"null")


def route(method: str, prefix: str):
    def register(handler):
        _routes.append((method.upper(), prefix, handler))
        return handler

    return register


def calls(prefix: str = "") -> list:
    with _lock:
        return [call for call in _calls if call.path.startswith(prefix)]


def reset() -> None:
    with _lock:
        _calls.clear()


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # quiet
        pass

    def _dispatch(self):
        url = urlsplit(self.path)
        length = int(self.headers.get("content-length") or 0)
        request = StubRequest(
            method=self.command,
            path=url.path,
            query={k: v[0] if len(v) == 1 else v for k, v in parse_qs(url.query).items()},
            headers={k.lower(): v for k, v in self.headers.items()},
            body=self.rfile.read(length) if length else b"",
        )
        with _lock:
            _calls.append(request)
        matches = [r for r in _routes if r[0] == request.method and request.path.startswith(r[1])]
        if not matches:
            return self._send(404, {"error": f"no stub for {request.method} {request.path}"}, {})
        handler = max(matches, key=lambda r: len(r[1]))[2]
        result = handler(request)
        status, body, headers = (result + ({},))[:3] if len(result) == 2 else result
        self._send(status, body, headers)

    def _send(self, status, body, headers):
        if isinstance(body, (dict, list)):
            payload, content_type = json.dumps(body).encode(), "application/json"
        elif isinstance(body, str):
            payload, content_type = body.encode(), "text/plain; charset=utf-8"
        else:
            payload, content_type = body or b"", "application/octet-stream"
        self.send_response(status)
        self.send_header("Content-Type", headers.pop("Content-Type", content_type))
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _dispatch


def start(port: int) -> ThreadingHTTPServer:
    import stubs  # backend/parity/stubs: importing each module registers its routes

    for module in pkgutil.iter_modules(stubs.__path__):
        importlib.import_module(f"stubs.{module.name}")
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
