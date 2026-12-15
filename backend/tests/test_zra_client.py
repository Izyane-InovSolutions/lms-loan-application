"""ZRA transport, cross-process token reuse and refusal messages against Node."""
import json

import httpx
import pytest

from applications import zra
from tests import golden

MODULE = "test_zra_client"

CONFIG = {"baseUrl": "https://zra.parity.test", "apiKey": "fixture-key", "username": "fixture-user", "password": "fixture-password", "timeoutSeconds": 5}
TOKEN = {"header": {"status": "SUCCESS"}, "data": {"accessToken": "access", "refreshToken": "refresh", "tokenType": "Bearer", "expiresIn": 120, "refreshExpiresIn": 3600}}




@pytest.mark.parametrize("mode,status,token,answer", [
    ("reuse", 200, TOKEN, {"header": {"status": "SUCCESS"}, "data": {"tpin": " 123 ", "name": " Fixture Applicant ", "idNumber": "123456/10/1"}}),
    ("lookup", 200, TOKEN, {"header": {"errorCode": 5000}}),
    ("lookup", 200, TOKEN, {"header": {"status": "SUCCESS"}, "data": {"tpin": "123"}}),
    ("auth", 403, TOKEN, None), ("auth", 429, TOKEN, None), ("auth", 503, TOKEN, None),
    ("auth", 200, {"header": {"status": "FAILED"}}, None),
    ("auth", 200, {**TOKEN, "data": {**TOKEN["data"], "tokenType": "Basic"}}, None),
    ("auth", 200, {**TOKEN, "data": {**TOKEN["data"], "expiresIn": 0}}, None),
    ("auth", 200, {**TOKEN, "data": {**TOKEN["data"], "refreshToken": "bad\ntoken"}}, None),
    ("busy", 200, TOKEN, None),
])
def test_client_messages_requests_and_shared_tokens_match_node(request, monkeypatch, mode, status, token, answer):
    payload = {"mode": mode, "status": status, "token": token, "answer": answer, "config": CONFIG}
    # The case is the parametrize id; the recorded input is checked against the payload too.
    found = golden.expectations(MODULE, request.node.callspec.id, payload, None)
    monkeypatch.setenv("LOS_SECRETS_KEY", "fixture-only")
    clock, calls, stored, locks = [1000000], [], {}, {}
    class Store:
        def get(self, key):
            return stored.get(key)
        def set(self, key, value):
            stored[key] = value
    class Kv:
        def set(self, key, value, **kwargs):
            assert kwargs == {"nx": True, "ex": 60}
            if mode == "busy":
                return None
            locks[key] = value
            return "OK"
        def get(self, key):
            return locks.get(key)
        def delete(self, key):
            locks.pop(key, None)
    def fetch(url, **kwargs):
        assert kwargs["follow_redirects"] is False and kwargs["timeout_ms"] == 5000
        calls.append({"url": url, "method": kwargs["method"], "headers": kwargs["headers"], **({"body": json.loads(kwargs["data"])} if kwargs.get("data") else {})})
        auth = "/auth/" in url
        return httpx.Response(status if auth else 200, json=token if auth else answer)
    def sleep(ms):
        clock[0] += ms
    def create():
        return zra.ZraClient(CONFIG, kv_store=Kv(), token_store=Store(), now=lambda: clock[0], sleep=sleep, fetch_impl=fetch, encrypt=lambda v: "encrypted:" + v, decrypt=lambda v: v[10:], request_gate=lambda: None)
    try:
        client = create()
        client.authenticate()
        if mode == "reuse":
            create().authenticate()
            clock[0] += 61000
            create().authenticate()
            result = create().lookup("NRC", " 123456/10/1 ")
        elif mode == "lookup":
            result = client.lookup("NRC", "123456/10/1")
        else:
            result = {"authenticated": True}
    except zra.ZraError as error:
        result = {"message": str(error), "code": error.code}
    actual = {"result": result, "calls": calls, "stored": [{"key": key, "value": json.loads(value[10:])} for key, value in stored.items()]}
    for source, _, expected in found:
        assert actual == expected, source


def test_gate_timeout_and_failed_store_prevent_network_calls(monkeypatch):
    monkeypatch.setenv("LOS_SECRETS_KEY", "fixture-only")
    clock, calls = [0], []
    class Unavailable:
        def set(self, *args, **kwargs):
            raise OSError("unavailable")
    client = zra.ZraClient(CONFIG, kv_store=Unavailable(), now=lambda: clock[0], fetch_impl=lambda *a, **k: calls.append(a))
    with pytest.raises(zra.ZraError) as failure:
        client.acquire_slot()
    assert failure.value.code == "zra_rate_gate_failed" and calls == []
    class Busy:
        def set(self, *args, **kwargs):
            return None
    client.kv = Busy()
    client.sleep = lambda ms: clock.__setitem__(0, clock[0] + ms)
    with pytest.raises(zra.ZraError) as failure:
        client.acquire_slot()
    assert failure.value.code == "zra_rate_limited" and calls == []
