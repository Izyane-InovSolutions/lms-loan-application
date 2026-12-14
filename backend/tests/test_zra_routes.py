"""ZRA HTTP routes (applications/zra_routes.py) for what the parity harness cannot reach.

The parity files cover the closed and open UAT gate against stubs/zra.py. Waiting out a real ZRA
timeout or a held token lock there would take 15-30 s per case, so these drive the real routes
and the real ZraClient with an injected transport, clock and stores:

* a ZRA timeout is a 504 `zra_timeout`, on authenticate, the UAT look-up and the applicant look-up;
* a token lock held by another process ends in 503 `zra_auth_busy` without calling ZRA;
* every ZraError code maps to Node's status;
* no API key, password or token appears in a response body or in the audit log;
* the gate stays shut for a non-loopback peer (even one claiming loopback in X-Forwarded-For)
  and outside development/test.
"""
import functools
import json

import httpx
import pytest
from django.test import Client, override_settings

from applications import zra, zra_routes
from db.models import AuditLog

API_KEY, USERNAME, PASSWORD = "unit-zra-api-key", "unit-zra-user", "unit-zra-password-123"
ACCESS, REFRESH = "unit-access-token-abc", "unit-refresh-token-xyz"
AUTH = {"baseUrl": "https://zra.unit.test", "apiKey": API_KEY, "username": USERNAME, "password": PASSWORD}
TOKEN = {"header": {"status": "SUCCESS"}, "data": {"accessToken": ACCESS, "refreshToken": REFRESH, "tokenType": "Bearer", "expiresIn": 3600, "refreshExpiresIn": 7200}}
FOUND = {"header": {"status": "SUCCESS"}, "data": {"tpin": "1001234567", "name": "Unit Taxpayer", "idType": "NRC", "idNumber": "123456/10/1"}}
SECRETS = (API_KEY, USERNAME, PASSWORD, ACCESS, REFRESH)
UAT = dict(ZRA_UAT_MODE=True, ZRA_UAT_SMOKE_ENABLED=True, ZRA_NODE_ENV="test", ZRA_VERCEL_ENV="", ZRA_VERCEL="")


class Transport:
    """ZRA itself: `answers` maps 'login' / 'refresh' / 'lookup' to a response or an exception."""

    def __init__(self, **answers):
        self.answers, self.calls = answers, []

    def __call__(self, url, **kwargs):
        name = "login" if url.endswith("/auth/login") else "refresh" if url.endswith("/refresh-token") else "lookup"
        self.calls.append(name)
        answer = self.answers.get(name, (200, TOKEN if name != "lookup" else FOUND))
        if isinstance(answer, Exception):
            raise answer
        status, payload = answer
        return httpx.Response(status, json=payload) if not isinstance(payload, str) else httpx.Response(status, text=payload)


class Locks:
    def __init__(self, held=False):
        self.held, self.values = held, {}

    def set(self, key, value, **_):
        if self.held:
            return None
        self.values[key] = value
        return "OK"

    def get(self, key):
        return self.values.get(key)

    def delete(self, key):
        self.values.pop(key, None)


class Store:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value


@pytest.fixture
def zws(monkeypatch):
    """Installs a fake ZRA behind the routes; returns a function to configure it."""
    monkeypatch.setenv("LOS_SECRETS_KEY", "unit-only-secrets-key")
    monkeypatch.setitem(zra_routes._uat, "client", None)
    clock = [1_000_000]
    state = {}

    def install(transport=None, *, held=False):
        state["transport"] = transport or Transport()
        state["store"] = Store()
        factory = functools.partial(zra.ZraClient, kv_store=Locks(held), token_store=state["store"], now=lambda: clock[0], sleep=lambda ms: clock.__setitem__(0, clock[0] + ms), fetch_impl=state["transport"], request_gate=lambda: None)
        monkeypatch.setattr(zra_routes, "ZraClient", factory)
        monkeypatch.setattr(zra_routes, "get_config", lambda: {"source": "environment", "config": {**AUTH, "timeoutSeconds": 5}})
        return state

    # The routes' 2-second look-up gate and per-address counter live in Redis: keep them local.
    gate = {}
    monkeypatch.setattr(zra_routes.kv, "set", lambda key, value, nx=False, ex=None: None if nx and key in gate else gate.setdefault(key, value) and "OK")
    monkeypatch.setattr(zra_routes, "under_limit", lambda *a, **k: True)
    yield install


def post(path, payload, **extra):
    return Client(REMOTE_ADDR=extra.pop("remote", "127.0.0.1")).post(path, data=json.dumps(payload), content_type="application/json", **extra)


def assert_no_secrets(*texts):
    for text in texts:
        for secret in SECRETS:
            assert secret not in text


def audit_text():
    return json.dumps([[row.action, row.detail, row.actor_label] for row in AuditLog.objects.filter(action__startswith="zra.")])


# --- status mapping ----------------------------------------------------------------------------


@pytest.mark.parametrize("code, status, lookup_status", [
    ("zra_not_configured", 503, 503), ("zra_token_store_failed", 503, 503), ("zra_rate_gate_failed", 503, 503),
    ("zra_auth_busy", 503, 503), ("zra_timeout", 504, 504), ("zra_rate_limited", 429, 429),
    ("zra_invalid_lookup", 502, 400), ("zra_unreachable", 502, 502), ("zra_auth_failed", 502, 502),
    ("zra_unauthorized", 502, 502), ("zra_upstream_error", 502, 502), ("zra_malformed_response", 502, 502),
    ("zra_lookup_failed", 502, 502), ("zra_request_failed", 502, 502), ("zra_invalid_endpoint", 502, 502),
])
def test_every_zra_error_maps_to_nodes_status(code, status, lookup_status):
    error = zra.ZraError("x", code)
    assert zra_routes.zra_status(error, lookup=False) == status
    assert zra_routes.zra_status(error, lookup=True) == lookup_status


# --- timeouts and the busy token lock ------------------------------------------------------------


@pytest.mark.django_db
@override_settings(**UAT)
def test_authenticate_timeout_is_504(zws):
    zws(Transport(login=httpx.ReadTimeout("slow")))
    r = post("/api/v1/zra/authenticate", AUTH)
    assert r.status_code == 504 and r.json() == {"code": "zra_timeout", "message": "ZRA did not respond before the request timed out."}
    assert r["Cache-Control"] == "no-store" and zra_routes._uat["client"] is None
    assert not AuditLog.objects.filter(action="zra.uat_authenticated").exists()


@pytest.mark.django_db
@override_settings(**UAT)
def test_uat_lookup_timeout_is_504(zws):
    zws(Transport(lookup=httpx.ConnectTimeout("slow")))
    assert post("/api/v1/zra/authenticate", AUTH).status_code == 200
    r = post("/api/v1/zra/lookup", {"lookupType": "NRC", "lookupValue": "123456/10/1"})
    assert r.status_code == 504 and r.json()["code"] == "zra_timeout"
    assert not AuditLog.objects.filter(action="zra.uat_lookup").exists()


@pytest.mark.django_db
@override_settings(ZRA_APPLICATION_LOOKUP_ENABLED=True)
def test_applicant_lookup_timeout_is_504(zws):
    state = zws(Transport(login=TimeoutError("slow")))
    r = post("/api/v1/zra/application-lookup", {"lookupType": "TPIN", "lookupValue": "1001234567", "consent": True})
    assert r.status_code == 504 and r.json()["code"] == "zra_timeout"
    assert state["transport"].calls == ["login"]


@pytest.mark.django_db
@override_settings(ZRA_APPLICATION_LOOKUP_ENABLED=True)
def test_a_held_token_lock_is_503_auth_busy_without_calling_zra(zws):
    state = zws(held=True)
    r = post("/api/v1/zra/application-lookup", {"lookupType": "NRC", "lookupValue": "123456/10/1", "consent": True})
    assert r.status_code == 503 and r.json() == {"code": "zra_auth_busy", "message": "Another request is refreshing ZRA credentials; retry shortly."}
    assert state["transport"].calls == []


@pytest.mark.django_db
@override_settings(**UAT)
def test_authenticate_auth_busy_is_503(zws):
    zws(held=True)
    r = post("/api/v1/zra/authenticate", AUTH)
    assert r.status_code == 503 and r.json()["code"] == "zra_auth_busy"


# --- provider answers -----------------------------------------------------------------------------


@pytest.mark.django_db
@override_settings(ZRA_APPLICATION_LOOKUP_ENABLED=True)
@pytest.mark.parametrize("answers, status, code", [
    ({"login": (500, "down")}, 502, "zra_upstream_error"),
    ({"login": (429, {})}, 429, "zra_rate_limited"),
    ({"login": (403, {})}, 502, "zra_auth_failed"),
    ({"login": httpx.ConnectError("refused")}, 502, "zra_unreachable"),
    ({"lookup": (200, "not JSON")}, 502, "zra_malformed_response"),
    ({"lookup": (200, {"header": {"status": "FAILED", "errorCode": "9001"}})}, 502, "zra_lookup_failed"),
    ({"lookup": (404, {})}, 200, None),
])
def test_applicant_lookup_provider_answers(zws, answers, status, code):
    zws(Transport(**answers))
    r = post("/api/v1/zra/application-lookup", {"lookupType": "NRC", "lookupValue": "123456/10/1", "consent": True})
    assert r.status_code == status
    if code:
        assert r.json()["code"] == code
        assert not AuditLog.objects.filter(action="zra.applicant_lookup").exists()
    else:
        assert r.json() == {"found": False}
    assert_no_secrets(r.content.decode())


# --- secrets stay out of responses and the audit log ---------------------------------------------


@pytest.mark.django_db
@override_settings(**UAT)
def test_no_credential_or_token_in_responses_or_audit(zws):
    state = zws()
    authenticated = post("/api/v1/zra/authenticate", AUTH)
    assert authenticated.json() == {"authenticated": True, "message": "Authenticated with ZRA."}
    found = post("/api/v1/zra/lookup", {"lookupType": "nrc", "lookupValue": " 123456/10/1 "})
    assert found.json() == {"found": True, "taxpayer": {"tpin": "1001234567", "name": "Unit Taxpayer", "idType": "NRC", "idNumber": "123456/10/1", "brn": None}}
    applicant = post("/api/v1/zra/application-lookup", {"lookupType": "NRC", "lookupValue": "123456/10/1", "consent": True})
    assert applicant.status_code == 200
    # The UAT client was reused: one login only.
    assert state["transport"].calls == ["login", "lookup", "lookup"]
    details = {row.action: row.detail for row in AuditLog.objects.filter(action__startswith="zra.")}
    assert details == {"zra.uat_authenticated": {"authenticated": True}, "zra.uat_lookup": {"lookupType": "NRC", "found": True}, "zra.applicant_lookup": {"lookupType": "NRC", "found": True, "consented": True}}
    assert all(row.actor_label == "System" and row.actor_id is None for row in AuditLog.objects.filter(action__startswith="zra."))
    # The token store holds the tokens encrypted only.
    [stored] = state["store"].values.values()
    assert stored.startswith("enc:v1:")
    assert_no_secrets(authenticated.content.decode(), found.content.decode(), applicant.content.decode(), audit_text(), stored)


@pytest.mark.django_db
@override_settings(**UAT)
def test_refusals_echo_no_credentials(zws):
    zws(Transport(login=(403, {"message": f"bad {PASSWORD}"})))
    r = post("/api/v1/zra/authenticate", AUTH)
    assert r.status_code == 502 and r.json() == {"code": "zra_auth_failed", "message": "ZRA rejected the credentials or access token."}
    bad_url = post("/api/v1/zra/authenticate", {**AUTH, "baseUrl": f"https://{USERNAME}:{PASSWORD}@zra.unit.test"})
    assert bad_url.status_code == 503 and bad_url.json()["code"] == "zra_not_configured"
    assert_no_secrets(r.content.decode(), bad_url.content.decode(), audit_text())


# --- the gate -----------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("overrides, remote, headers", [
    ({}, "10.1.2.3", {}),
    ({}, "10.1.2.3", {"HTTP_X_FORWARDED_FOR": "127.0.0.1"}),
    ({"ZRA_NODE_ENV": "production"}, "127.0.0.1", {}),
    ({"ZRA_UAT_SMOKE_ENABLED": False}, "127.0.0.1", {}),
    ({"ZRA_VERCEL": "1"}, "127.0.0.1", {}),
    ({"ZRA_VERCEL_ENV": "production"}, "127.0.0.1", {}),
])
def test_the_uat_gate_stays_shut(zws, overrides, remote, headers):
    state = zws()
    with override_settings(**{**UAT, **overrides}):
        for method, path in (("get", "/api/v1/zra/docs"), ("get", "/api/v1/zra/openapi.json"), ("get", "/api/v1/zra/assets/swagger-ui.css")):
            r = getattr(Client(REMOTE_ADDR=remote), method)(path, **headers)
            assert r.status_code == 404 and r.json() == {"code": "not_found", "message": "Not found."}
        r = post("/api/v1/zra/authenticate", AUTH, remote=remote, **headers)
        assert r.status_code == 404
        r = post("/api/v1/zra/application-lookup", {"lookupType": "NRC", "lookupValue": "1", "consent": True}, remote=remote, **headers)
        assert r.status_code == 404 and r.json() == {"code": "not_found", "message": "ZRA application lookup is not enabled."}
    assert state["transport"].calls == []


@pytest.mark.django_db
@override_settings(**UAT)
def test_docs_page_has_a_fresh_nonce_and_strict_policy(zws):
    first, second = Client().get("/api/v1/zra/docs"), Client().get("/api/v1/zra/docs")
    policy = first["Content-Security-Policy"]
    nonce = policy.split("'nonce-")[1].split("'")[0]
    assert len(nonce) == 24 and first.content.decode().count(f'nonce="{nonce}"') == 2
    assert nonce not in second.content.decode()
    assert first["Content-Type"] == "text/html; charset=utf-8" and first["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in policy and "default-src 'none'" in policy
