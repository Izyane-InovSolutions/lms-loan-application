"""ZRA taxpayer look-ups (applications/zra.py, zra_routes.py, zra_verification.py) against a
local ZWS stand-in.

Unlike tests/test_zra_client.py and tests/test_zra_routes.py (injected transport, clock, stores
and request gate), everything here is the production wiring: real httpx transport, the real
settings-table token store (encrypted), the real Redis request gate (one ZRA request per 2 s
across processes) and Redis rate limits. ZRA's origin is a local http.server, allowed by the
code's own explicit local-UAT switches (ZRA_ALLOW_HTTP_UAT, ZRA_UAT_MODE, ZRA_UAT_SMOKE_ENABLED,
NODE_ENV=test). Timeouts are shrunk through timeoutSeconds / ZRA_REQUEST_TIMEOUT_SECONDS.

The real gate makes every login-then-lookup take about 2 s, so a few tests are slow on purpose.
"""
import time
import uuid

import pytest
from django.db import connection
from django.test import Client, override_settings

from applications import zra_routes
from applications.zra import ZraClient, ZraError
from core.kv import kv
from core.security.ratelimit import rate_key
from db.models import AuditLog

from ._integration_servers import HttpStub, Reply, TcpStub, closed_port

API_KEY, USERNAME, PASSWORD = "it-zra-api-key", "it-zra-user", "it-zra-password"
TOKEN = {"header": {"status": "SUCCESS"}, "data": {"accessToken": "it-access-1", "refreshToken": "it-refresh-1", "tokenType": "Bearer", "expiresIn": 3600, "refreshExpiresIn": 7200}}
FOUND = {"header": {"status": "SUCCESS"}, "data": {"tpin": "1001234567", "name": "Ada Banda", "idType": "NRC", "idNumber": "123456/10/1"}}
GATE_KEY = "los:zra:request-gate"
UAT = dict(ZRA_UAT_MODE=True, ZRA_UAT_SMOKE_ENABLED=True, ZRA_NODE_ENV="test", ZRA_VERCEL_ENV="", ZRA_VERCEL="")


def zws(**answers):
    """A ZWS stand-in: `answers` maps login / refresh / lookup to a Reply or a list of Replies."""
    queues = {name: list(value) if isinstance(value, list) else [value] for name, value in answers.items()}
    defaults = {"login": Reply(200, json_body=TOKEN), "refresh": Reply(200, json_body=TOKEN), "lookup": Reply(200, json_body=FOUND)}

    def answer(request):
        name = "login" if request["path"] == "/zws/auth/login" else "refresh" if request["path"] == "/zws/auth/refresh-token" else "lookup" if request["path"] == "/zws/v1/taxpayer-lookup" else "other"
        queue = queues.get(name)
        if queue:
            return queue.pop(0) if len(queue) > 1 else queue[0]
        return defaults.get(name, Reply(404, "no such resource"))

    return HttpStub(answer).start()


def names(stub):
    return [{"/zws/auth/login": "login", "/zws/auth/refresh-token": "refresh", "/zws/v1/taxpayer-lookup": "lookup"}.get(path, path) for path in stub.paths()]


def token_rows():
    with connection.cursor() as cursor:
        cursor.execute("select key, value::text from settings where key like 'los:zra:tokens:%%'")
        return cursor.fetchall()


@pytest.fixture
def env(db, monkeypatch):
    """The local-UAT switches that let ZRA's origin be plain http on loopback, a secrets key for
    the token store, and a clear request gate (it outlives a test by up to 2 s)."""
    monkeypatch.setenv("LOS_SECRETS_KEY", "it-only-secrets-key")
    for name in ("ZRA_ALLOW_HTTP_UAT", "ZRA_UAT_MODE", "ZRA_UAT_SMOKE_ENABLED"):
        monkeypatch.setenv(name, "true")
    monkeypatch.setenv("NODE_ENV", "test")
    for name in ("VERCEL", "VERCEL_ENV", "ZRA_REQUEST_TIMEOUT_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    kv.delete(GATE_KEY)
    stubs = []

    def use(stub, *, timeout=5, environment=False):
        stubs.append(stub)
        base = stub if isinstance(stub, str) else stub.url
        config = {"baseUrl": base, "apiKey": API_KEY, "username": USERNAME, "password": PASSWORD, "timeoutSeconds": timeout}
        if environment:  # the routes and verify_application read ZRA_* from the environment
            monkeypatch.setenv("ZRA_BASE_URL", base)
            monkeypatch.setenv("ZRA_API_KEY", API_KEY)
            monkeypatch.setenv("ZRA_USERNAME", USERNAME)
            monkeypatch.setenv("ZRA_PASSWORD", PASSWORD)
            monkeypatch.setenv("ZRA_REQUEST_TIMEOUT_SECONDS", str(timeout))
        return config

    yield use
    for stub in stubs:
        if not isinstance(stub, str):
            stub.stop()
    kv.delete(GATE_KEY)


def no_gate():
    return None


# --- the client over real HTTP -------------------------------------------------------------------


def test_lookup_wire_shape_and_encrypted_token_storage(env):
    stub = zws()
    result = ZraClient(env(stub), request_gate=no_gate).lookup("NRC", " 123456/10/1 ")
    assert result == {"found": True, "taxpayer": {"tpin": "1001234567", "name": "Ada Banda", "idType": "NRC", "idNumber": "123456/10/1", "brn": None}}
    login, lookup = stub.requests
    assert names(stub) == ["login", "lookup"]
    assert login["headers"]["x-api-key"] == API_KEY and "authorization" not in login["headers"]
    assert lookup["headers"]["authorization"] == "Bearer it-access-1" and lookup["body"] == b'{"lookupType":"NRC","lookupValue":"123456/10/1"}'
    [(key, value)] = token_rows()
    assert "it-access-1" not in value and "it-refresh-1" not in value  # encrypted at rest


def test_stored_token_is_reused_by_a_new_client_without_logging_in_again(env):
    stub = zws()
    config = env(stub)
    ZraClient(config, request_gate=no_gate).lookup("TPIN", "1001234567")
    ZraClient(config, request_gate=no_gate).lookup("TPIN", "1001234567")
    assert names(stub) == ["login", "lookup", "lookup"]


def test_response_timeout_on_login_is_zra_timeout_and_stores_no_token(env):
    stub = zws(login=Reply(200, json_body=TOKEN, delay=3))
    started = time.monotonic()
    with pytest.raises(ZraError) as caught:
        ZraClient(env(stub, timeout=0.5)).lookup("NRC", "123456/10/1")
    assert caught.value.code == "zra_timeout" and time.monotonic() - started < 2
    assert names(stub) == ["login"] and token_rows() == []


def test_response_timeout_on_lookup_is_not_retried(env):
    stub = zws(lookup=Reply(200, json_body=FOUND, delay=3))
    with pytest.raises(ZraError) as caught:
        ZraClient(env(stub, timeout=0.5), request_gate=no_gate).lookup("NRC", "123456/10/1")
    assert caught.value.code == "zra_timeout"
    assert names(stub) == ["login", "lookup"]


def test_connect_timeout_when_the_tls_handshake_never_completes(env):
    with TcpStub("silent") as silent:
        started = time.monotonic()
        with pytest.raises(ZraError) as caught:
            ZraClient(env(f"https://127.0.0.1:{silent.port}", timeout=0.5)).authenticate()
        assert caught.value.code == "zra_timeout" and time.monotonic() - started < 2
        assert len(silent.sessions) == 1
    assert token_rows() == []


def test_refused_connection_is_zra_unreachable(env):
    with pytest.raises(ZraError) as caught:
        ZraClient(env(f"http://127.0.0.1:{closed_port()}")).authenticate()
    assert caught.value.code == "zra_unreachable" and token_rows() == []


@pytest.mark.parametrize("phase", ["login", "lookup"])
@pytest.mark.parametrize("reply, code", [
    (Reply(503, "Service Unavailable"), "zra_upstream_error"),
    (Reply(500, json_body={"header": {"status": "FAILED"}}), "zra_upstream_error"),
    (Reply(200, "<html>proxy error</html>", content_type="text/html"), "zra_malformed_response"),
    (Reply(429, "slow down"), "zra_rate_limited"),
])
def test_provider_failure_is_raised_once_without_retry(env, phase, reply, code):
    stub = zws(**{phase: reply})
    with pytest.raises(ZraError) as caught:
        ZraClient(env(stub), request_gate=no_gate).lookup("NRC", "123456/10/1")
    assert caught.value.code == code
    assert names(stub) == (["login"] if phase == "login" else ["login", "lookup"])
    assert (token_rows() == []) is (phase == "login")  # a token is stored only after a good login


def test_redirect_is_refused_and_never_followed(env):
    target = HttpStub([Reply(200, json_body=TOKEN)]).start()
    stub = zws(login=Reply(302, "", headers={"Location": target.url + "/zws/auth/login"}))
    try:
        with pytest.raises(ZraError) as caught:
            ZraClient(env(stub)).authenticate()
    finally:
        target.stop()
    assert caught.value.code == "zra_unreachable" and target.requests == []


def test_only_retry_is_one_fresh_login_after_a_401(env):
    stub = zws(lookup=[Reply(401, "expired"), Reply(200, json_body=FOUND)])
    assert ZraClient(env(stub), request_gate=no_gate).lookup("NRC", "123456/10/1")["found"] is True
    assert names(stub) == ["login", "lookup", "login", "lookup"]


def test_a_second_401_gives_up_as_zra_unauthorized(env):
    stub = zws(lookup=Reply(401, "expired"))
    with pytest.raises(ZraError) as caught:
        ZraClient(env(stub), request_gate=no_gate).lookup("NRC", "123456/10/1")
    assert caught.value.code == "zra_unauthorized"
    assert names(stub) == ["login", "lookup", "login", "lookup"]


def test_lookup_404_is_not_found(env):
    stub = zws(lookup=Reply(404, ""))
    assert ZraClient(env(stub), request_gate=no_gate).lookup("TPIN", "1001234567") == {"found": False}


# --- the shared Redis request gate (one ZRA request per 2 s) --------------------------------------


def test_real_gate_spaces_consecutive_requests_two_seconds_apart(env):
    stub = zws()
    ZraClient(env(stub)).lookup("NRC", "123456/10/1")
    login, lookup = stub.requests
    assert lookup["at"] - login["at"] >= 1.8


def test_real_gate_with_a_timeout_under_2_s_refuses_the_lookup_after_a_login(env):
    """ZRA_REQUEST_TIMEOUT_SECONDS < 2 makes every cold look-up fail: the gate wait is bounded by
    the request timeout, and the login just took the 2-second slot."""
    stub = zws()
    with pytest.raises(ZraError) as caught:
        ZraClient(env(stub, timeout=1)).lookup("NRC", "123456/10/1")
    assert caught.value.code == "zra_rate_limited"
    assert names(stub) == ["login"]


# --- the HTTP API --------------------------------------------------------------------------------


@pytest.fixture
def address():
    ip = f"10.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}"
    yield ip
    kv.delete(rate_key("zra-applicant", ip))


def applicant_lookup(ip):
    return Client(REMOTE_ADDR=ip).post("/api/v1/zra/application-lookup", {"lookupType": "NRC", "lookupValue": "123456/10/1", "consent": True}, content_type="application/json")


@pytest.mark.parametrize("login, timeout, expected", [
    (Reply(200, json_body=TOKEN, delay=3), 0.5, (504, "zra_timeout", "ZRA did not respond before the request timed out.")),
    (Reply(503, "down"), 5, (502, "zra_upstream_error", "ZRA returned an unsuccessful response.")),
    (Reply(200, "not json"), 5, (502, "zra_malformed_response", "ZRA returned a response that was not valid JSON.")),
    (Reply(403, "forbidden"), 5, (502, "zra_auth_failed", "ZRA rejected the credentials or access token.")),
    ("refused", 5, (502, "zra_unreachable", "ZRA could not be reached. Check the server network and VPN access.")),
])
@override_settings(ZRA_APPLICATION_LOOKUP_ENABLED=True)
def test_api_failure_status_and_code_and_nothing_recorded(env, address, login, timeout, expected):
    env(f"http://127.0.0.1:{closed_port()}" if login == "refused" else zws(login=login), timeout=timeout, environment=True)
    response = applicant_lookup(address)
    assert (response.status_code, response.json()["code"], response.json()["message"]) == expected
    assert API_KEY not in response.content.decode() and PASSWORD not in response.content.decode()
    assert not AuditLog.objects.filter(action="zra.applicant_lookup").exists()
    assert token_rows() == []


@override_settings(ZRA_APPLICATION_LOOKUP_ENABLED=True)
def test_api_success_is_audited(env, address):
    stub = zws()
    env(stub, environment=True)
    response = applicant_lookup(address)
    assert response.status_code == 200 and response.json()["found"] is True
    assert AuditLog.objects.filter(action="zra.applicant_lookup").count() == 1
    assert names(stub) == ["login", "lookup"]


@override_settings(ZRA_APPLICATION_LOOKUP_ENABLED=True)
def test_api_applicant_lookups_are_capped_at_five_per_address_before_zra_is_called(env, address):
    stub = zws(login=Reply(503, "down"))
    env(stub, environment=True)
    statuses = [applicant_lookup(address).status_code for _ in range(6)]
    assert statuses == [502] * 5 + [429]
    assert len(stub.requests) == 5


@override_settings(**UAT)
def test_api_uat_lookup_refuses_a_second_lookup_within_two_seconds(env):
    kv.delete(zra_routes.RATE_KEY)
    zra_routes._uat["client"] = None
    stub = zws()
    config = env(stub)
    loopback = Client(REMOTE_ADDR="127.0.0.1")
    try:
        assert loopback.post("/api/v1/zra/authenticate", {k: config[k] for k in ("baseUrl", "apiKey", "username", "password")}, content_type="application/json").status_code == 200
        # The 2-second window starts when a lookup starts; let the login's gate slot lapse first so
        # the first lookup is not itself still waiting at the gate when the window ends.
        deadline = time.monotonic() + 3
        while kv.get(GATE_KEY) is not None and time.monotonic() < deadline:
            time.sleep(0.05)
        first =loopback.post("/api/v1/zra/lookup", {"lookupType": "NRC", "lookupValue": "123456/10/1"}, content_type="application/json")
        second = loopback.post("/api/v1/zra/lookup", {"lookupType": "NRC", "lookupValue": "123456/10/1"}, content_type="application/json")
    finally:
        zra_routes._uat["client"] = None
        kv.delete(zra_routes.RATE_KEY)
    assert first.status_code == 200 and first.json()["found"] is True
    assert second.status_code == 429 and second.json() == {"code": "zra_rate_limited", "message": "Wait two seconds before making another ZRA lookup."}
    assert names(stub) == ["login", "lookup"]


# --- background verification: what is written when ZRA fails --------------------------------------


def make_application():
    from applications import records
    from db.models import Application
    row = Application.objects.create(reference=f"LOS-2026-{uuid.uuid4().int % 10**6:06d}", submission_key=f"it-{uuid.uuid4().hex}", loan_type="personal", applicant_email="zra@integration.test", applicant_name="Ada Banda", amount=5000, tenure=6, total_repayable=5600, monthly_instalment=933.33,
        state="start", data={"personalInfo": {"firstName": "Ada", "surname": "Banda", "nrc": "123456/10/1"}}, checks={"officerTick": True})
    return records.find_application(str(row.pk))


def test_verification_records_unavailable_and_leaves_the_case_alone_when_zra_fails(env):
    from applications import records, zra_verification
    from db.models import ApplicationEvent
    stub = zws(login=Reply(503, "down"))
    env(stub, environment=True)
    case = make_application()
    stored = zra_verification.verify_application(case["id"])
    assert stored["status"] == "unavailable" and stored["reason"] == "zra_upstream_error"
    after = records.find_application(case["id"])
    assert after["checks"]["officerTick"] is True and after["checks"]["zra"]["status"] == "unavailable"
    assert (after["status"], after["version"]) == (case["status"], case["version"])
    assert list(ApplicationEvent.objects.filter(application_id=case["id"]).values_list("type", flat=True)) == ["zra"]
    assert token_rows() == [] and names(stub) == ["login"]


def test_verification_against_a_live_stub_verifies_the_taxpayer(env):
    from applications import zra_verification
    env(zws(), environment=True)
    case = make_application()
    assert zra_verification.verify_application(case["id"])["status"] == "verified"
