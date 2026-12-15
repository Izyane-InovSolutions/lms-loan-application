"""ZRA with the local UAT gate open: Swagger UI, authenticate, look-ups, and the token store.

These need a backend started with the gate open, which the parity stack doesn't do by default
(stack.env has NODE_ENV=production). On top of stack.sh's environment, the backend needs
(stack.sh sets these with PARITY_ZRA_UAT=1):

    NODE_ENV=test  ZRA_UAT_MODE=true  ZRA_UAT_SMOKE_ENABLED=true  ZRA_ALLOW_HTTP_UAT=true
    ZRA_BASE_URL=<STUB_URL>          (the origin: the client refuses a base URL with a path)
    ZRA_API_KEY / ZRA_USERNAME / ZRA_PASSWORD = stubs/zra.py API_KEY / USERNAME / PASSWORD

Run with PARITY_ZRA_UAT=1 against such a backend; otherwise every test here is skipped (test_zra.py
covers the closed gate, and is skipped when PARITY_ZRA_UAT=1). ZRA itself is
stubs/zra.py. What matters most for the port (api/_lib/zra/client.js):
  - a token is reused while it has more than 60 s left, refreshed with the refresh token when
    it hasn't, and replaced by a new login when the refresh token is also near its end;
  - tokens are kept encrypted in the settings table, so a new client (each /zra/authenticate)
    reuses them without calling ZRA;
  - a 401 on a look-up leads to one forced login and one retry;
  - every outbound call waits for the shared 2-second request gate (Redis), and /zra/lookup
    has its own 2-second limit, so look-ups in one test are spaced out.
"""

import hashlib
import re
import time

import pytest

from harness import config, db, stubs
from harness.client import Api
from stubs import zra
from tests import _partners_helpers as h

pytestmark = pytest.mark.skipif(not h.zra_uat_mode(), reason="needs PARITY_ZRA_UAT=1 and a backend started with the ZRA UAT gate open (see this file's docstring)")

AUTH = {"baseUrl": config.STUB_URL, "apiKey": zra.API_KEY, "username": zra.USERNAME, "password": zra.PASSWORD}
NRC = {"lookupType": "NRC", "lookupValue": "123456/10/1"}
TPIN = {"lookupType": "TPIN", "lookupValue": "2002345678"}
SPACING = 2.2  # seconds between look-ups (the 2-second gates)


@pytest.fixture(autouse=True)
def fresh_zra(anon):
    """Resets the stub, and Node's in-memory UAT client: an authenticate that fails before any
    call (a base URL with a path) leaves it empty."""
    zra.reset()
    anon.post("/api/v1/zra/authenticate", json={**AUTH, "baseUrl": "http://127.0.0.1:1/reset"}, record=False, expect=503)
    yield
    zra.reset()


def authenticate(api: Api, body=None, **kwargs):
    r = api.post("/api/v1/zra/authenticate", json=AUTH if body is None else body, **kwargs)
    if kwargs.get("record", True):
        h.scrub(api, config.STUB_URL, "<stub>")
    return r


def zws_calls() -> list:
    return [(call.path, call.json(), call.headers.get("authorization")) for call in stubs.calls("/zws")]


def recorded_size_only(api: Api, response) -> None:
    api.recorder.add(api.actor, response)
    api.recorder.exchanges[-1]["body"] = f"<{len(response.content)} bytes>"


# --- Swagger UI ------------------------------------------------------------------------------


def test_swagger_ui(anon):
    first = anon.get("/api/v1/zra/docs", record=False, expect=200)
    nonce = re.search(r"'nonce-([^']+)'", first.headers["content-security-policy"]).group(1)
    assert first.text.count(f'nonce="{nonce}"') == 2
    assert first.headers["cache-control"] == "no-store" and first.headers["content-type"] == "text/html; charset=utf-8"
    anon.recorder.add(anon.actor, first)
    anon.recorder.exchanges[-1]["body"] = first.text.replace(nonce, "<nonce>")
    anon.recorder.exchanges[-1]["headers"]["content-security-policy"] = first.headers["content-security-policy"].replace(nonce, "<nonce>")
    second = anon.get("/api/v1/zra/docs", record=False, expect=200)
    assert nonce not in second.text


@pytest.mark.parametrize(
    "asset, content_type",
    [
        ("swagger-ui.css", "text/css; charset=utf-8"),
        ("swagger-ui-bundle.js", "application/javascript; charset=utf-8"),
        ("swagger-ui-standalone-preset.js", "application/javascript; charset=utf-8"),
        ("favicon-16x16.png", "image/png"),
        ("favicon-32x32.png", "image/png"),
    ],
)
def test_swagger_assets(anon, asset, content_type):
    r = anon.get(f"/api/v1/zra/assets/{asset}", record=False, expect=200)
    assert r.headers["content-type"] == content_type and r.headers["cache-control"] == "no-store" and r.content
    recorded_size_only(anon, r)


@pytest.mark.parametrize("asset", ["index.html", "package.json", "swagger-ui.CSS", "oauth2-redirect.html"])
def test_other_assets_are_404(anon, asset):
    assert anon.get(f"/api/v1/zra/assets/{asset}", expect=404).json()["code"] == "not_found"


def test_openapi_document(anon):
    r = anon.get("/api/v1/zra/openapi.json", expect=200)
    assert r.json()["openapi"].startswith("3.")


# --- POST /zra/authenticate -------------------------------------------------------------------


def test_authenticate_logs_in_and_stores_the_tokens(anon, signed_in):
    r = authenticate(anon, expect=200)
    assert r.json() == {"authenticated": True, "message": "Authenticated with ZRA."}
    [login] = stubs.calls("/zws")
    assert login.path == "/zws/auth/login" and login.json() == {"username": zra.USERNAME, "password": zra.PASSWORD}
    assert login.headers["x-api-key"] == zra.API_KEY and login.headers["content-type"] == "application/json"
    assert login.headers["accept"] == "application/json" and "authorization" not in login.headers
    # The tokens are kept encrypted in the settings table, keyed by origin, API key and username.
    scope = f'["{config.STUB_URL}","{zra.API_KEY}","{zra.USERNAME}"]'
    key = "los:zra:tokens:" + hashlib.sha256(scope.encode()).hexdigest()[:24]
    conn = db.connect()
    try:
        [value] = conn.execute("SELECT value FROM settings WHERE key = %s", (key,)).fetchone()
    finally:
        conn.close()
    assert list(value) == ["encrypted"] and value["encrypted"].startswith("enc:v1:") and "access-1" not in value["encrypted"]
    signed_in("admin").get("/api/v1/audit?action=zra.uat_authenticated", expect=200)


def test_authenticate_again_reuses_the_stored_tokens(anon):
    authenticate(anon, expect=200)
    authenticate(anon, expect=200)
    assert [path for path, _, _ in zws_calls()] == ["/zws/auth/login"]


def test_authenticate_with_an_expiring_token_refreshes_it(anon):
    zra.configure(access_seconds=30)
    authenticate(anon, expect=200)
    authenticate(anon, expect=200)
    calls = zws_calls()
    assert [path for path, _, _ in calls] == ["/zws/auth/login", "/zws/auth/refresh-token"]
    assert calls[1][1] == {"refreshToken": "refresh-1"}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {**AUTH, "baseUrl": ""},
        {**AUTH, "apiKey": "   "},
        {**AUTH, "username": " "},
        {**AUTH, "password": ""},
        {**AUTH, "password": 12345},
    ],
)
def test_authenticate_needs_every_field(anon, body):
    r = authenticate(anon, body, expect=400)
    assert r.json()["code"] == "invalid_input"
    assert stubs.calls("/zws") == []


@pytest.mark.parametrize(
    "change, status, code",
    [
        ({"password": "wrong-password"}, 502, "zra_auth_failed"),
        ({"apiKey": "wrong-key"}, 502, "zra_auth_failed"),
        ({"baseUrl": "http://127.0.0.1:1"}, 502, "zra_unreachable"),
        ({"baseUrl": "not a url"}, 503, "zra_not_configured"),
        ({"baseUrl": "STUB/zra"}, 503, "zra_not_configured"),
        ({"baseUrl": "STUB/?x=1"}, 503, "zra_not_configured"),
        ({"baseUrl": "http://user:pw@127.0.0.1:1"}, 503, "zra_not_configured"),
        ({"baseUrl": "ftp://127.0.0.1"}, 503, "zra_not_configured"),
    ],
)
def test_authenticate_refusals(anon, signed_in, change, status, code):
    body = {**AUTH, **{k: v.replace("STUB", config.STUB_URL) if isinstance(v, str) else v for k, v in change.items()}}
    r = authenticate(anon, body, expect=status)
    assert r.json()["code"] == code
    signed_in("admin").get("/api/v1/audit?action=zra.", expect=200)


@pytest.mark.parametrize(
    "answer, status, code",
    [
        ((401, {"header": {"status": "FAILED"}}), 502, "zra_unauthorized"),
        ((403, {"header": {"status": "FAILED"}}), 502, "zra_auth_failed"),
        ((429, {"header": {"status": "FAILED"}}), 429, "zra_rate_limited"),
        ((500, "upstream broke"), 502, "zra_upstream_error"),
        ((302, b"", {"Location": "https://elsewhere.example/"}), 502, "zra_unreachable"),
        ((200, "this is not JSON"), 502, "zra_malformed_response"),
        ((200, {"header": {"status": "SUCCESS"}}), 502, "zra_auth_failed"),
        ((200, {"header": {"status": "SUCCESS"}, "data": {"accessToken": "a", "refreshToken": "r", "tokenType": "MAC", "expiresIn": 60, "refreshExpiresIn": 60}}), 502, "zra_malformed_response"),
        ((200, {"header": {"status": "SUCCESS"}, "data": {"accessToken": "a", "refreshToken": "r", "tokenType": "bearer", "expiresIn": 0, "refreshExpiresIn": 60}}), 502, "zra_malformed_response"),
        ((200, {"header": {"status": "SUCCESS"}, "data": {"accessToken": "a\nb", "refreshToken": "r", "tokenType": "Bearer", "expiresIn": 60, "refreshExpiresIn": 60}}), 502, "zra_malformed_response"),
    ],
    ids=["401", "403", "429", "500", "redirect", "not-json", "no-data", "token-type", "no-expiry", "newline-in-token"],
)
def test_authenticate_upstream_answers(anon, answer, status, code):
    zra.configure(fail={"login": answer})
    r = authenticate(anon, expect=status)
    assert r.json()["code"] == code


# --- POST /zra/lookup ---------------------------------------------------------------------------


def test_lookup_reuses_the_token(anon, signed_in):
    authenticate(anon, record=False, expect=200)
    time.sleep(SPACING)
    r = anon.post("/api/v1/zra/lookup", json=NRC, expect=200)
    assert r.json()["taxpayer"]["tpin"] == "1001234567"
    time.sleep(SPACING)
    anon.post("/api/v1/zra/lookup", json={"lookupType": " tpin ", "lookupValue": " 2002345678 "}, expect=200)
    calls = zws_calls()
    assert [path for path, _, _ in calls] == ["/zws/auth/login", "/zws/v1/taxpayer-lookup", "/zws/v1/taxpayer-lookup"]
    assert calls[1][1] == NRC and calls[1][2] == "Bearer access-1"
    assert calls[2][1] == TPIN
    signed_in("admin").get("/api/v1/audit?action=zra.uat_lookup", expect=200)


def test_lookup_not_found(anon):
    authenticate(anon, record=False, expect=200)
    time.sleep(SPACING)
    assert anon.post("/api/v1/zra/lookup", json={"lookupType": "NRC", "lookupValue": "999999/99/9"}, expect=200).json() == {"found": False}
    time.sleep(SPACING)
    assert anon.post("/api/v1/zra/lookup", json={"lookupType": "BRN", "lookupValue": "000000000000"}, expect=200).json() == {"found": False}


def test_lookup_refreshes_an_expiring_token(anon):
    zra.configure(access_seconds=30)
    authenticate(anon, record=False, expect=200)
    time.sleep(SPACING)
    anon.post("/api/v1/zra/lookup", json=NRC, expect=200)
    calls = zws_calls()
    assert [path for path, _, _ in calls] == ["/zws/auth/login", "/zws/auth/refresh-token", "/zws/v1/taxpayer-lookup"]
    assert calls[1][1] == {"refreshToken": "refresh-1"} and calls[2][2] == "Bearer access-2"


def test_lookup_logs_in_again_when_the_refresh_token_is_also_expiring(anon):
    zra.configure(access_seconds=30, refresh_seconds=30)
    authenticate(anon, record=False, expect=200)
    time.sleep(SPACING)
    anon.post("/api/v1/zra/lookup", json=NRC, expect=200)
    assert [path for path, _, _ in zws_calls()] == ["/zws/auth/login", "/zws/auth/login", "/zws/v1/taxpayer-lookup"]


def test_lookup_forces_one_login_after_a_401(anon):
    authenticate(anon, record=False, expect=200)
    zra.reject_current_token()
    time.sleep(SPACING)
    anon.post("/api/v1/zra/lookup", json=NRC, expect=200)
    calls = zws_calls()
    assert [path for path, _, _ in calls] == ["/zws/auth/login", "/zws/v1/taxpayer-lookup", "/zws/auth/login", "/zws/v1/taxpayer-lookup"]
    assert calls[1][2] == "Bearer access-1" and calls[3][2] == "Bearer access-2"


def test_lookup_gives_up_after_a_second_401(anon):
    authenticate(anon, record=False, expect=200)
    zra.configure(reject_all=True)
    time.sleep(SPACING)
    r = anon.post("/api/v1/zra/lookup", json=NRC, expect=502)
    assert r.json()["code"] == "zra_unauthorized"
    assert [path for path, _, _ in zws_calls()] == ["/zws/auth/login", "/zws/v1/taxpayer-lookup", "/zws/auth/login", "/zws/v1/taxpayer-lookup"]


def test_lookup_without_authenticate_uses_the_configured_connection(anon):
    """No UAT client yet: one is built from the ZRA settings, else ZRA_* from the environment."""
    anon.post("/api/v1/zra/lookup", json=NRC, expect=200)
    assert [path for path, _, _ in zws_calls()] == ["/zws/auth/login", "/zws/v1/taxpayer-lookup"]


def test_a_second_lookup_within_two_seconds_is_refused(anon):
    authenticate(anon, record=False, expect=200)
    time.sleep(SPACING)
    anon.post("/api/v1/zra/lookup", json=NRC, expect=200)
    r = anon.post("/api/v1/zra/lookup", json=NRC, expect=429)
    assert r.json()["code"] == "zra_rate_limited"


@pytest.mark.parametrize(
    "body",
    [{}, {"lookupType": "EMAIL", "lookupValue": "x"}, {"lookupType": "NRC", "lookupValue": "   "},
     {"lookupType": "NRC", "lookupValue": "x" * 101}, {"lookupType": "NRC", "lookupValue": 123456}],
)
def test_lookup_needs_a_type_and_value(anon, body):
    assert anon.post("/api/v1/zra/lookup", json=body, expect=400).json()["code"] == "invalid_input"


@pytest.mark.parametrize(
    "answer, status, code",
    [
        ((200, {"header": {"status": "FAILED", "errorCode": "9001"}}), 502, "zra_lookup_failed"),
        ((200, {"header": {"status": "SUCCESS"}, "data": {"tpin": "1001234567", "name": "  "}}), 502, "zra_malformed_response"),
        ((200, "not JSON"), 502, "zra_malformed_response"),
        ((403, {}), 502, "zra_auth_failed"),
        ((429, {}), 429, "zra_rate_limited"),
        ((503, {}), 502, "zra_upstream_error"),
    ],
    ids=["failed", "incomplete", "not-json", "403", "429", "503"],
)
def test_lookup_upstream_answers(anon, answer, status, code):
    authenticate(anon, record=False, expect=200)
    zra.configure(fail={"lookup": answer})
    time.sleep(SPACING)
    assert anon.post("/api/v1/zra/lookup", json=NRC, expect=status).json()["code"] == code


# --- POST /zra/application-lookup --------------------------------------------------------------


def test_application_lookup(anon, signed_in):
    authenticate(anon, record=False, expect=200)
    time.sleep(SPACING)
    r = anon.post("/api/v1/zra/application-lookup", json={**NRC, "consent": True}, expect=200)
    assert r.json()["found"] is True
    # The UAT client was reused: one login only.
    assert [path for path, _, _ in zws_calls()] == ["/zws/auth/login", "/zws/v1/taxpayer-lookup"]
    signed_in("admin").get("/api/v1/audit?action=zra.applicant_lookup", expect=200)


@pytest.mark.parametrize(
    "body, code",
    [
        ({**NRC}, "zra_consent_required"),
        ({**NRC, "consent": "true"}, "zra_consent_required"),
        ({"consent": False}, "zra_consent_required"),
        ({"consent": True}, "invalid_input"),
        ({"lookupType": "EMAIL", "lookupValue": "x", "consent": True}, "invalid_input"),
    ],
)
def test_application_lookup_refusals(anon, body, code):
    assert anon.post("/api/v1/zra/application-lookup", json=body, expect=400).json()["code"] == code


def test_application_lookup_counts_attempts_per_address(anon):
    """Five per 15 minutes per address (key los:zra-applicant:<sha256(ip)>), counted before ZRA
    is called, so a failed call counts too."""
    key = "los:zra-applicant:" + hashlib.sha256(b"127.0.0.1").hexdigest()
    redis = db.redis_client()
    zra.configure(fail={"login": (500, "down")})
    r = anon.post("/api/v1/zra/application-lookup", json={**NRC, "consent": True}, expect=502)
    assert r.json()["code"] == "zra_upstream_error"
    assert redis.get(key) == b"1" and 0 < redis.ttl(key) <= 900
    redis.set(key, 5, keepttl=True)
    r = anon.post("/api/v1/zra/application-lookup", json={**NRC, "consent": True}, expect=429)
    assert r.json()["code"] == "zra_rate_limited"
    assert len(stubs.calls("/zws")) == 1
