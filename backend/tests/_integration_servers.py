"""Local stand-ins for the external services exercised by the test_integration_* files.

Nothing here talks to a real provider: every server binds 127.0.0.1 on a free port and runs in a
daemon thread for the length of one test.

* :class:`HttpStub`: ``http.server`` answering from a script of :class:`Reply` objects (or a
  function of the request), recording every request it receives.
* :class:`TcpStub`: a raw TCP peer for socket protocols (clamd ``zINSTREAM``) and for "accepts
  but never answers" (a TLS handshake that never completes, a scanner that hangs).
* :func:`closed_port`: a port nothing listens on, for "connection refused".
"""
from __future__ import annotations

import json
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Reply:
    """One scripted HTTP answer. ``delay`` sleeps before the status line; ``drip`` sends the
    body one byte at a time with that pause between bytes."""

    def __init__(self, status=200, body=b"", *, json_body=None, content_type=None, headers=None, delay=0.0, drip=0.0):
        if json_body is not None:
            body = json.dumps(json_body).encode()
            content_type = content_type or "application/json"
        self.status = status
        self.body = body.encode() if isinstance(body, str) else body
        self.content_type = content_type or "text/plain; charset=utf-8"
        self.headers = headers or {}
        self.delay, self.drip = delay, drip


class HttpStub:
    def __init__(self, replies=None):
        self.requests: list[dict] = []
        self.lock = threading.Lock()
        self._script = replies if callable(replies) else list(replies or [Reply()])
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                request = {"method": self.command, "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body, "at": time.monotonic()}
                with stub.lock:
                    stub.requests.append(request)
                    reply = stub._next(request)
                try:
                    if reply.delay:
                        time.sleep(reply.delay)
                    self.send_response(reply.status)
                    for name, value in {"Content-Type": reply.content_type, "Content-Length": str(len(reply.body)), "Connection": "close", **reply.headers}.items():
                        self.send_header(name, value)
                    self.end_headers()
                    if reply.drip:
                        self.wfile.flush()
                        for byte in reply.body:
                            self.wfile.write(bytes([byte]))
                            self.wfile.flush()
                            time.sleep(reply.drip)
                    else:
                        self.wfile.write(reply.body)
                    self.close_connection = True
                except OSError:
                    pass  # the client gave up (timeout) before the answer was written

            do_GET = do_POST = do_PUT = do_DELETE = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def _next(self, request):
        if callable(self._script):
            return self._script(request)
        return self._script.pop(0) if len(self._script) > 1 else self._script[0]

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def paths(self) -> list[str]:
        return [request["path"] for request in self.requests]

    def start(self) -> "HttpStub":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *args):
        self.stop()


class TcpStub:
    """A raw TCP peer.

    mode ``silent``: accept, read whatever arrives, never answer (clients must time out).
    mode ``clamd``: read one ``zINSTREAM`` request to its zero-length terminator, send ``reply``,
    then close (``close_after_reply=False`` keeps the connection open instead).
    Every connection's received command and streamed bytes are kept in ``sessions``.
    """

    def __init__(self, mode="silent", reply=b"stream: OK\0", *, close_after_reply=True):
        self.mode, self.reply, self.close_after_reply = mode, reply, close_after_reply
        self.sessions: list[dict] = []
        self._connections: list[socket.socket] = []
        self._stop = threading.Event()
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(16)
        self.listener.settimeout(0.05)
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)

    @property
    def port(self) -> int:
        return self.listener.getsockname()[1]

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn, _ = self.listener.accept()
            except (socket.timeout, OSError):
                continue
            self._connections.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _read_exact(self, conn, size):
        data = b""
        while len(data) < size:
            part = conn.recv(size - len(data))
            if not part:
                raise ConnectionError("peer closed")
            data += part
        return data

    def _serve(self, conn):
        session = {"command": b"", "data": b"", "chunks": 0}
        self.sessions.append(session)
        try:
            if self.mode == "silent":
                while not self._stop.is_set():
                    conn.settimeout(0.1)
                    try:
                        if not conn.recv(65536):
                            return
                    except socket.timeout:
                        continue
                return
            conn.settimeout(10)
            command = b""
            while not command.endswith(b"\0"):
                command += self._read_exact(conn, 1)
            session["command"] = command
            while True:
                (size,) = struct.unpack(">I", self._read_exact(conn, 4))
                if size == 0:
                    break
                session["data"] += self._read_exact(conn, size)
                session["chunks"] += 1
            conn.sendall(self.reply)
            if self.close_after_reply:
                conn.shutdown(socket.SHUT_RDWR)
                conn.close()
            else:
                self._stop.wait()
        except OSError:
            pass

    def start(self) -> "TcpStub":
        self.thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        for conn in self._connections:
            try:
                conn.close()
            except OSError:
                pass
        self.listener.close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *args):
        self.stop()


def closed_port() -> int:
    """A loopback port that was free a moment ago and has no listener: connecting is refused."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port
