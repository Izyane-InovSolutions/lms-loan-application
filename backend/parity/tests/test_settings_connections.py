"""The connection tests in Settings: POST /settings/{lms,zra,crb,sms,kyc,ai}/test.

A remote failure is a 200 {ok: false, message}; only setup and validation problems are 4xx
(gotcha 10). The stand-ins are in stubs/settings_admin.py, under /s4/. Timings in the
messages ("… in 12 ms") are masked and checked by pattern instead.

Not reachable from here: a ZRA success (the stack runs with NODE_ENV=production, where ZRA
must be HTTPS and the stand-in is plain HTTP), and an SMS actually sent (Africa's Talking's
address is fixed, and no test talks to a real service).
"""

import re

import pytest

from harness import stubs
from _settings_helpers import API, SETTINGS, keep_settings, scrub_stub_urls, stub  # noqa: F401


def audit_actions(api, prefix="settings."):
    entries = api.get(f"{API}/audit", record=False, expect=200).json()["entries"]
    return [(entry["action"], entry.get("detail")) for entry in entries if entry["action"].startswith(prefix)]


@pytest.mark.parametrize("service", ["lms", "zra", "crb", "sms", "kyc", "ai"])
def test_refusals(anon, signed_in, service):
    path = f"{SETTINGS}/{service}/test"
    assert anon.post(path, json={}, expect=401).json()["code"] == "unauthenticated"
    assert signed_in("loan_officer").post(path, json={}, expect=403).json()["code"] == "forbidden"
    r = signed_in("admin").post(path, json={}, headers={"Origin": "http://evil.example"}, expect=403)
    assert r.json()["code"] == "cross_origin"


# ---------------------------------------------------------------------------
# LMS
# ---------------------------------------------------------------------------

LMS = {
    "authMethod": "token",
    "apiKey": "key-1",
    "methods": {"login": "/s4/lms/ok/login", "upload": "/s4/lms/ok/upload", "create": "/s4/lms/ok/create", "byEmail": "/s4/lms/ok/by-email"},
    "timeoutSeconds": 5,
}
DENIED = {"login": "/s4/lms/denied/login", "upload": "/s4/lms/denied/upload", "create": "/s4/lms/denied/create", "byEmail": "/s4/lms/denied/by-email"}
CONNECTED = re.compile(r"^Connected in \d+ ms\.$")


def test_lms_nothing_configured(signed_in):
    r = signed_in("admin").post(f"{SETTINGS}/lms/test", expect=400)
    assert r.json()["code"] == "lms_not_configured"


def test_lms_form_invalid(signed_in):
    r = signed_in("admin").post(f"{SETTINGS}/lms/test", json={**LMS, "baseUrl": "http://lms.example.test", "apiSecret": "s"}, expect=400)
    assert r.json()["code"] == "invalid_input"


def test_lms_new_address_needs_its_secret(signed_in):
    admin = signed_in("admin")
    r = admin.post(f"{SETTINGS}/lms/test", json={**LMS, "baseUrl": stub()}, expect=400)
    assert r.json()["code"] == "secret_required"
    r = admin.post(f"{SETTINGS}/lms/test", json={**LMS, "baseUrl": stub(), "authMethod": "password", "username": "bot"}, expect=400)
    assert r.json()["code"] == "secret_required"


def test_lms_form_token_succeeds(signed_in):
    admin = signed_in("admin")
    r = admin.post(f"{SETTINGS}/lms/test", json={**LMS, "baseUrl": stub(), "apiSecret": "secret-1"}, expect=200, mask=("message",))
    assert r.json()["ok"] is True and CONNECTED.match(r.json()["message"])
    [call] = stubs.calls("/s4/lms")
    assert call.headers["authorization"] == "token key-1:secret-1"
    assert call.query == {"email": "connection-test@example.invalid"}
    assert audit_actions(admin) == [("settings.lms_tested", {"ok": True})]


def test_lms_form_password_succeeds(signed_in):
    admin = signed_in("admin")
    body = {**LMS, "baseUrl": stub(), "authMethod": "password", "username": "bot", "password": "pw-1"}
    r = admin.post(f"{SETTINGS}/lms/test", json=body, expect=200, mask=("message",))
    assert r.json()["ok"] is True
    login, lookup = stubs.calls("/s4/lms")
    assert login.json() == {"usr": "bot", "pwd": "pw-1"}
    assert lookup.headers["cookie"] == "sid=stub-session"


def test_lms_refused_by_the_lms(signed_in):
    admin = signed_in("admin")
    r = admin.post(f"{SETTINGS}/lms/test", json={**LMS, "methods": DENIED, "baseUrl": stub(), "apiSecret": "wrong"}, expect=200)
    assert r.json() == {"ok": False, "message": "Invalid API key or secret."}
    assert audit_actions(admin) == [("settings.lms_tested", {"ok": False})]


def test_lms_saved_connection_and_its_secret(signed_in):
    admin = signed_in("admin")
    admin.put(f"{SETTINGS}/lmsConnection", json={**LMS, "enabled": True, "baseUrl": stub(), "apiSecret": "saved-secret"}, record=False, expect=200)
    # The saved connection.
    assert admin.post(f"{SETTINGS}/lms/test", expect=200, mask=("message",)).json()["ok"] is True
    # The form for the saved address may leave the secret blank: the saved one is used.
    assert admin.post(f"{SETTINGS}/lms/test", json={**LMS, "baseUrl": stub()}, expect=200, mask=("message",)).json()["ok"] is True
    assert [call.headers["authorization"] for call in stubs.calls("/s4/lms")] == ["token key-1:saved-secret"] * 2
    # Another address never gets the saved secret.
    other = stub().replace("127.0.0.1", "localhost")
    assert admin.post(f"{SETTINGS}/lms/test", json={**LMS, "baseUrl": other}, expect=400).json()["code"] == "secret_required"


# ---------------------------------------------------------------------------
# ZRA
# ---------------------------------------------------------------------------

ZRA = {"baseUrl": "https://127.0.0.1:1", "apiKey": "zra-key", "username": "zra-user", "password": "zra-pass", "timeoutSeconds": 5}


def test_zra_nothing_configured(signed_in):
    r = signed_in("admin").post(f"{SETTINGS}/zra/test", expect=400)
    assert r.json()["code"] == "zra_not_configured"


def test_zra_form_missing_credentials(signed_in):
    r = signed_in("admin").post(f"{SETTINGS}/zra/test", json={"baseUrl": "https://zra.example.test", "timeoutSeconds": 10}, expect=400)
    assert r.json()["code"] == "zra_not_configured"


def test_zra_form_invalid(signed_in):
    r = signed_in("admin").post(f"{SETTINGS}/zra/test", json={**ZRA, "baseUrl": "https://zra.example.test/path"}, expect=400)
    assert r.json()["code"] == "invalid_input"


def test_zra_unreachable(signed_in):
    admin = signed_in("admin")
    r = admin.post(f"{SETTINGS}/zra/test", json=ZRA, expect=200)
    assert r.json()["ok"] is False
    assert audit_actions(admin) == [("settings.zra_tested", {"ok": False})]


def test_zra_saved_credentials_for_the_saved_address(signed_in):
    admin = signed_in("admin")
    admin.put(f"{SETTINGS}/zra", json={**ZRA, "enabled": True}, record=False, expect=200)
    # Saved and switched on: the empty body uses it.
    assert admin.post(f"{SETTINGS}/zra/test", expect=200).json()["ok"] is False
    # The saved address: blank credentials come from the saved ones.
    form = {"baseUrl": ZRA["baseUrl"], "timeoutSeconds": 5}
    assert admin.post(f"{SETTINGS}/zra/test", json=form, expect=200).json()["ok"] is False
    # Another address: they don't.
    r = admin.post(f"{SETTINGS}/zra/test", json={**form, "baseUrl": "https://127.0.0.1:2"}, expect=400)
    assert r.json()["code"] == "zra_not_configured"


# ---------------------------------------------------------------------------
# Credit bureau
# ---------------------------------------------------------------------------

CRB = {
    "provider": "product109",
    "wsdlUrl": "",
    "transportUsername": "transport",
    "transportPassword": "transport-pass",
    "messageUsername": "message",
    "messagePassword": "message-pass",
    "code": "SUB01",
    "infinityCode": "INF01",
    "reportReason": 2,
    "reportSector": 2,
    "timeoutSeconds": 5,
}
REACHED = re.compile(r"^Reached the bureau and its Product 109 service in \d+ ms\. The message username and password are only checked by a real credit check\.$")


def test_crb_environment_demo_needs_no_connection(signed_in):
    """The stack runs CRB_PROVIDER=demo: the saved setup (provider environment) is the demo,
    which needs no connection and writes no audit entry."""
    admin = signed_in("admin")
    r = admin.post(f"{SETTINGS}/crb/test", expect=200)
    assert r.json()["ok"] is True
    admin.post(f"{SETTINGS}/crb/test", json={"provider": "demo", "reportReason": 2, "reportSector": 2, "timeoutSeconds": 30}, expect=200)
    admin.post(f"{SETTINGS}/crb/test", json={"provider": "environment", "reportReason": 2, "reportSector": 2, "timeoutSeconds": 30}, expect=200)
    assert audit_actions(admin) == []


def test_crb_none_selected(signed_in):
    r = signed_in("admin").post(f"{SETTINGS}/crb/test", json={"provider": "none", "reportReason": 2, "reportSector": 2, "timeoutSeconds": 30}, expect=400)
    assert r.json()["code"] == "crb_not_configured"


def test_crb_form_invalid(signed_in):
    r = signed_in("admin").post(f"{SETTINGS}/crb/test", json={**CRB, "reportReason": 0}, expect=400)
    assert r.json()["code"] == "invalid_input"


def test_crb_not_fully_set_up(signed_in):
    admin = signed_in("admin")
    r = admin.post(f"{SETTINGS}/crb/test", json={**CRB, "wsdlUrl": stub("/s4/crb?wsdl"), "transportPassword": "", "messagePassword": ""}, expect=200)
    assert r.json() == {"ok": False, "message": "The credit bureau is not fully set up (missing transport password, message password)."}


def test_crb_test_identity_refused_on_a_deployment(signed_in):
    body = {**CRB, "wsdlUrl": stub("/s4/crb?wsdl"), "testIdentity": "111111/11/1|Test|Person"}
    r = signed_in("admin").post(f"{SETTINGS}/crb/test", json=body, expect=200)
    assert r.json() == {"ok": False, "message": "The bureau test identity is set on a production deployment. Remove it."}


def test_crb_form_reaches_the_bureau(signed_in):
    admin = signed_in("admin")
    r = admin.post(f"{SETTINGS}/crb/test", json={**CRB, "wsdlUrl": stub("/s4/crb?wsdl")}, expect=200, mask=("message",))
    assert r.json()["ok"] is True and REACHED.match(r.json()["message"])
    calls = stubs.calls("/s4/crb")
    assert calls and calls[0].headers["authorization"] == "Basic dHJhbnNwb3J0OnRyYW5zcG9ydC1wYXNz"
    assert audit_actions(admin) == [("settings.crb_tested", {"ok": True, "source": "settings"})]


def test_crb_bureau_refuses_the_credentials(signed_in):
    admin = signed_in("admin")
    r = admin.post(f"{SETTINGS}/crb/test", json={**CRB, "wsdlUrl": stub("/s4/crb-denied?wsdl")}, expect=200)
    assert r.json() == {"ok": False, "message": "The credit bureau refused our credentials."}
    assert audit_actions(admin) == [("settings.crb_tested", {"ok": False, "source": "settings", "code": "crb_auth_failed"})]


def test_crb_saved_setup(signed_in, keep_settings):
    keep_settings("crb")
    admin = signed_in("admin")
    admin.put(f"{SETTINGS}/crb", json={**CRB, "wsdlUrl": stub("/s4/crb?wsdl")}, record=False, expect=200)
    assert admin.post(f"{SETTINGS}/crb/test", expect=200, mask=("message",)).json()["ok"] is True
    # The saved WSDL: blank passwords come from the saved ones.
    form = {**CRB, "wsdlUrl": stub("/s4/crb?wsdl"), "transportPassword": "", "messagePassword": ""}
    assert admin.post(f"{SETTINGS}/crb/test", json=form, expect=200, mask=("message",)).json()["ok"] is True
    # Another WSDL address: they don't.
    form["wsdlUrl"] = stub("/s4/crb?wsdl").replace("127.0.0.1", "localhost")
    assert admin.post(f"{SETTINGS}/crb/test", json=form, expect=200).json()["ok"] is False


# ---------------------------------------------------------------------------
# SMS
# ---------------------------------------------------------------------------


def test_sms_not_configured(signed_in):
    r = signed_in("admin").post(f"{SETTINGS}/sms/test", json={"phone": "0971234567"}, expect=400)
    assert r.json()["code"] == "sms_not_configured"


def test_sms_needs_a_zambian_number(signed_in):
    admin = signed_in("admin")
    admin.put(f"{SETTINGS}/sms", json={"provider": "africastalking", "username": "sandbox", "apiKey": "at-key"}, record=False, expect=200)
    for phone in (None, "12345", "+44 7700 900123"):
        r = admin.post(f"{SETTINGS}/sms/test", json={"phone": phone}, expect=400)
        assert r.json()["code"] == "invalid_input"


# ---------------------------------------------------------------------------
# Customer records (KYC)
# ---------------------------------------------------------------------------


def kyc_form(base_path="/s4/kyc", **change):
    return {
        "baseUrl": stub(base_path),
        "authType": "apiKey",
        "apiKeyHeader": "X-Parity-Key",
        "apiKey": "kyc-key",
        "lookups": {"nrc": {"enabled": True, "method": "GET", "path": "/person/{id}"}, "passport": {"enabled": True, "path": "/missing/{id}"}, "tpin": {"enabled": True, "path": "/broken/{id}"}},
        "foundPath": "found",
        "foundValue": "true",
        "recordPath": "data",
        "mappings": {"personal": [{"field": "personalInfo.firstName", "path": "firstName"}, {"field": "personalInfo.surname", "path": "surname", "tidy": "upper"}, {"field": "contact.mobile", "path": "phone", "tidy": "phone"}]},
        **change,
    }


def test_kyc_needs_an_id(signed_in):
    r = signed_in("admin").post(f"{SETTINGS}/kyc/test", json={"idType": "nrc"}, expect=400)
    assert r.json() == {"code": "invalid_input", "message": "Enter an ID number to look up."}


def test_kyc_saved_setup_has_no_lookups(signed_in):
    admin = signed_in("admin")
    r = admin.post(f"{SETTINGS}/kyc/test", json={"idType": "nonsense", "id": "123456/78/1"}, expect=200, mask=("ms",))
    assert r.json()["status"] == "error" and r.json()["httpStatus"] is None
    assert [action for action, _ in audit_actions(admin)] == ["settings.kyc_tested"]


def test_kyc_form_invalid(signed_in):
    r = signed_in("admin").post(f"{SETTINGS}/kyc/test", json={"form": kyc_form(baseUrl="not a url"), "id": "1"}, expect=400)
    assert r.json()["code"] == "invalid_input"


def test_kyc_found(signed_in):
    admin = signed_in("admin")
    r = admin.post(f"{SETTINGS}/kyc/test", json={"form": kyc_form(), "idType": "nrc", "id": "123456/78/1"}, expect=200, mask=("ms",))
    body = r.json()
    assert (body["status"], body["httpStatus"], body["error"]) == ("found", 200, None)
    assert body["raw"]["data"]["apiToken"] == "[hidden]"
    [call] = stubs.calls("/s4/kyc")
    assert call.path == "/s4/kyc/person/123456%2F78%2F1"
    assert call.headers["x-parity-key"] == "kyc-key"


@pytest.mark.parametrize("id_type", ["passport", "tpin"])
def test_kyc_not_found_and_errors(signed_in, id_type):
    signed_in("admin").post(f"{SETTINGS}/kyc/test", json={"form": kyc_form(), "idType": id_type, "id": "ZN000123"}, expect=200, mask=("ms",))


def test_kyc_saved_key_only_for_the_saved_host(signed_in, keep_settings):
    keep_settings("kyc")
    admin = signed_in("admin")
    admin.put(f"{SETTINGS}/kyc", json={**kyc_form(), "enabled": True}, record=False, expect=200)
    # The saved setup itself.
    assert admin.post(f"{SETTINGS}/kyc/test", json={"id": "1"}, expect=200, mask=("ms",)).json()["status"] == "found"
    # The saved host with the key left blank: the saved key is sent.
    admin.post(f"{SETTINGS}/kyc/test", json={"form": kyc_form(apiKey=""), "id": "2"}, expect=200, mask=("ms",))
    # Another host: the key header goes out empty.
    other = kyc_form(apiKey="", baseUrl=stub("/s4/kyc").replace("127.0.0.1", "localhost"))
    admin.post(f"{SETTINGS}/kyc/test", json={"form": other, "id": "3"}, expect=200, mask=("ms",))
    assert [call.headers.get("x-parity-key") for call in stubs.calls("/s4/kyc")] == ["kyc-key", "kyc-key", ""]


# ---------------------------------------------------------------------------
# AI
# ---------------------------------------------------------------------------


def test_ai_invalid_values(signed_in):
    r = signed_in("admin").post(f"{SETTINGS}/ai/test", json={"service": "gemini", "values": {"geminiModel": "not a model"}}, expect=400)
    assert r.json()["code"] == "invalid_input"


def test_ai_unknown_service_and_missing_connection(signed_in):
    admin = signed_in("admin")
    assert admin.post(f"{SETTINGS}/ai/test", json={"service": "nonsense"}, expect=200).json() == {"ok": False, "message": "Unknown service."}
    admin.post(f"{SETTINGS}/ai/test", json={"service": "openai-compatible"}, expect=200)
    admin.post(f"{SETTINGS}/ai/test", expect=200)
    assert [detail for _, detail in audit_actions(admin)] == [
        {"service": "", "ok": False},
        {"service": "openai-compatible", "ok": False},
        {"service": "nonsense", "ok": False},
    ]


def test_ai_model_answers(signed_in):
    admin = signed_in("admin")
    values = {"openaiCompatibleBaseUrl": stub("/s4/ai/v1"), "openaiCompatibleModel": "parity-model", "openaiCompatibleApiKey": "ai-key"}
    r = admin.post(f"{SETTINGS}/ai/test", json={"service": "openai-compatible", "values": values}, expect=200, mask=("message",))
    assert r.json()["ok"] is True and re.match(r"^parity-model answered in \d+ ms\.$", r.json()["message"])
    [call] = stubs.calls("/s4/ai")
    assert call.headers["authorization"] == "Bearer ai-key"
    assert call.json()["model"] == "parity-model"


def test_ai_model_down(signed_in):
    values = {"openaiCompatibleBaseUrl": stub("/s4/ai-down/v1"), "openaiCompatibleModel": "parity-model"}
    r = signed_in("admin").post(f"{SETTINGS}/ai/test", json={"service": "openai-compatible", "values": values}, expect=200)
    assert r.json()["ok"] is False
