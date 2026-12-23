"""AI provider calls (ai/engine.py, ai/providers.py, ai/transport.py) against local HTTP stubs.

The live AI setting is saved in the settings table (set_setting) with an OpenAI-compatible
"self-hosted" provider whose base URL is a local http.server, and, for fallback cases, Azure
OpenAI whose endpoint is a second local stub. Requests go out through the real httpx transport.
Timeouts are shrunk with the code's own knobs (generate_json's timeout_ms, AI_TIMEOUT_SECONDS);
only the retry back-off sleep is replaced, so retries are counted without waiting 5.5 s.
"""
import base64
import json
import secrets
import time
import uuid
from types import SimpleNamespace

import httpx
import pytest
from django.test import Client
from django.core.files.uploadedfile import SimpleUploadedFile

from ai import engine, transport
from ai.errors import AiProviderError, classify_failure
from core.kv import kv
from core.security.ratelimit import rate_key
from core.settings_store import set_setting

from ._integration_servers import HttpStub, Reply, TcpStub, closed_port

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00" + b"\x90wS\xde"
ANALYSIS = {"detectedType": "payslip", "matchesExpectedType": True, "legibility": "clear", "extracted": {}, "issues": [], "authenticityConcerns": []}


def completion(content):
    return Reply(200, json_body={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content) if not isinstance(content, str) else content}}]})


OK = completion({"ok": True})


@pytest.fixture
def stubs():
    running = []

    def start(*replies):
        stub = HttpStub(list(replies) or [OK]).start()
        running.append(stub)
        return stub

    yield start
    for stub in running:
        stub.stop()


@pytest.fixture
def ai(db, monkeypatch):
    """configure(primary_url, fallback_url=None) saves the AI setting; `sleeps` records back-offs."""
    for name in ("AI_TIMEOUT_SECONDS", "AI_PROVIDER", "AI_DAILY_LIMIT_PER_APPLICANT", "AI_DAILY_LIMIT_PER_IP", "AI_DAILY_LIMIT_GLOBAL"):
        monkeypatch.delenv(name, raising=False)
    sleeps = []
    # engine.time is the global time module: replace only the engine's reference to it.
    monkeypatch.setattr(engine, "time", SimpleNamespace(monotonic=time.monotonic, sleep=sleeps.append))
    transport.ssl_context()  # parse the CA bundle once, outside the short deadlines below

    def configure(primary_url, fallback_url=None):
        value = {"enabled": True, "insights": True, "provider": "openai-compatible", "ocr": "off", "fallback": bool(fallback_url), "fallbacks": ["azure-openai"] if fallback_url else [],
                 "openaiCompatibleBaseUrl": primary_url + "/v1", "openaiCompatibleModel": "it-model", "openaiCompatibleApiKey": "it-ai-key"}
        if fallback_url:
            value.update(azureOpenaiEndpoint=fallback_url, azureOpenaiApiKey="it-azure-key", azureOpenaiDeployment="it-deployment")
        set_setting("ai", value)

    configure.sleeps = sleeps
    return configure


def generate(**kwargs):
    return engine.generate_json(system="Check", text="Reply with ok.", schema=SCHEMA, schema_name="it_check", **kwargs)


# --- transport failures --------------------------------------------------------------------------


def test_success_sends_the_configured_auth_and_schema(ai, stubs):
    stub = stubs(OK)
    ai(stub.url)
    assert generate() == {"result": {"ok": True}, "provider": "openai-compatible", "model": "it-model", "ocr": None}
    [request] = stub.requests
    body = json.loads(request["body"])
    assert request["path"] == "/v1/chat/completions" and request["headers"]["authorization"] == "Bearer it-ai-key"
    assert body["model"] == "it-model" and body["response_format"]["json_schema"] == {"name": "it_check", "schema": SCHEMA, "strict": True}


def test_response_timeout_is_a_504_timeout_and_is_not_retried(ai, stubs):
    stub = stubs(Reply(200, delay=3))
    ai(stub.url)
    started = time.monotonic()
    with pytest.raises(TimeoutError) as caught:
        generate(timeout_ms=500)
    assert time.monotonic() - started < 2
    assert classify_failure(caught.value)["status"] == 504 and classify_failure(caught.value)["code"] == "timeout"
    assert len(stub.requests) == 1 and ai.sleeps == []


def test_connect_timeout_when_the_tls_handshake_never_completes(ai):
    with TcpStub("silent") as silent:
        ai(f"https://127.0.0.1:{silent.port}")
        started = time.monotonic()
        with pytest.raises(TimeoutError) as caught:
            generate(timeout_ms=500)
        assert time.monotonic() - started < 2
    # httpx's ConnectTimeout and the whole-call asyncio deadline are both 0.5 s; either may win.
    assert isinstance(caught.value.__cause__, (httpx.ConnectTimeout, TimeoutError))
    assert classify_failure(caught.value)["code"] == "timeout" and len(silent.sessions) == 1


def test_refused_connection_is_a_502_check_failed_and_is_not_retried(ai):
    ai(f"http://127.0.0.1:{closed_port()}")
    with pytest.raises(httpx.ConnectError) as caught:
        generate()
    assert classify_failure(caught.value) == {"status": 502, "code": "check_failed", "message": "The automatic check failed."}
    assert ai.sleeps == []


@pytest.mark.parametrize("reply", [
    Reply(200, "<html>gateway</html>", content_type="text/html"),
    completion("this is not json"),
    completion('{"ok": NaN}'),
])
def test_invalid_json_is_a_502_check_failed(ai, stubs, reply):
    stub = stubs(reply)
    ai(stub.url)
    with pytest.raises(ValueError) as caught:
        generate()
    assert classify_failure(caught.value)["code"] == "check_failed" and len(stub.requests) == 1


# --- retry and fallback policy -------------------------------------------------------------------


@pytest.mark.parametrize("status", [503, 429, 500])
def test_retryable_status_is_retried_twice_with_back_off(ai, stubs, status):
    stub = stubs(Reply(status, "busy"), Reply(status, "busy"), OK)
    ai(stub.url)
    assert generate()["result"] == {"ok": True}
    assert len(stub.requests) == 3 and ai.sleeps == [1.5, 4.0]


def test_persistent_503_ends_as_provider_unavailable_after_three_attempts(ai, stubs):
    stub = stubs(Reply(503, "overloaded"))
    ai(stub.url)
    with pytest.raises(AiProviderError) as caught:
        generate()
    assert caught.value.status == 503 and classify_failure(caught.value)["code"] == "provider_unavailable"
    assert len(stub.requests) == 3


def test_no_retry_when_less_than_15_s_would_remain(ai, stubs):
    stub = stubs(Reply(503, "busy"), OK)
    ai(stub.url)
    with pytest.raises(AiProviderError):
        generate(timeout_ms=10000)
    assert len(stub.requests) == 1 and ai.sleeps == []


def test_client_error_is_not_retried(ai, stubs):
    stub = stubs(Reply(400, json_body={"error": {"message": "bad schema"}}), OK)
    ai(stub.url)
    with pytest.raises(AiProviderError) as caught:
        generate()
    assert caught.value.retryable is False and classify_failure(caught.value)["code"] == "check_failed"
    assert len(stub.requests) == 1


def test_unavailable_primary_falls_back_once_without_retrying_the_primary(ai, stubs):
    primary, fallback = stubs(Reply(503, "busy")), stubs(OK)
    ai(primary.url, fallback.url)
    assert generate()["provider"] == "azure-openai"
    assert len(primary.requests) == 1 and ai.sleeps == []
    [request] = fallback.requests
    assert request["path"] == "/openai/v1/chat/completions" and request["headers"]["api-key"] == "it-azure-key"


def test_timed_out_primary_falls_back(ai, stubs):
    """The primary gets the budget minus 40 s held back for the fallback: 41 s leaves it 1 s."""
    primary, fallback = stubs(Reply(200, delay=4)), stubs(OK)
    ai(primary.url, fallback.url)
    started = time.monotonic()
    assert generate(timeout_ms=41000)["provider"] == "azure-openai"
    assert time.monotonic() - started < 3.5


def test_refused_primary_does_not_fall_back(ai, stubs):
    """A connection error classifies as check_failed (as in Node), so the fallback is never tried."""
    fallback = stubs(OK)
    ai(f"http://127.0.0.1:{closed_port()}", fallback.url)
    with pytest.raises(httpx.ConnectError):
        generate()
    assert fallback.requests == []


# --- the HTTP API (POST /api/ai/analyze-document, /api/ai/prescreen) -------------------------------


@pytest.fixture
def applicant():
    token, email = secrets.token_hex(24), f"it-ai-{uuid.uuid4().hex[:10]}@integration.test"
    ip = f"10.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}"
    kv.set(f"draftToken:{token}", email, ex=600)
    yield {"token": token, "email": email, "ip": ip}
    for key in (f"draftToken:{token}", f"aiAnalysis:{email}:personal.documents.payslips", f"aiQuota:{email}", rate_key("ai-ip", ip)):
        kv.delete(key)


def analyze(applicant):
    return Client(REMOTE_ADDR=applicant["ip"]).post("/api/ai/analyze-document", {"docType": "payslips", "fieldKey": "personal.documents.payslips", "file": SimpleUploadedFile("payslip.png", PNG, content_type="image/png")}, HTTP_AUTHORIZATION=f"Bearer {applicant['token']}")


def test_api_success_stores_the_analysis(ai, stubs, applicant):
    stub = stubs(completion(ANALYSIS))
    ai(stub.url)
    response = analyze(applicant)
    assert response.status_code == 200, response.content
    assert response.json()["status"] == "analyzed" and response.json()["analysis"]["provider"] == "openai-compatible"
    content = json.loads(stub.requests[0]["body"])["messages"][1]["content"]
    assert content[1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(PNG).decode()}}
    assert kv.get(f"aiAnalysis:{applicant['email']}:personal.documents.payslips")["analysis"]["docType"] == "payslips"


@pytest.mark.parametrize("reply, timeout, expected", [
    (Reply(200, delay=3), "0.5", (504, "timeout", "The automatic check timed out.")),
    (Reply(503, "overloaded"), "1", (503, "provider_unavailable", "Automatic checks are unavailable right now.")),
    (Reply(200, "not json"), None, (502, "check_failed", "The automatic check failed.")),
    (completion("not json either"), None, (502, "check_failed", "The automatic check failed.")),
    (Reply(400, json_body={"error": "bad"}), None, (502, "check_failed", "The automatic check failed.")),
    ("refused", None, (502, "check_failed", "The automatic check failed.")),
])
def test_api_failure_status_code_and_no_partial_write(ai, stubs, applicant, monkeypatch, reply, timeout, expected):
    if reply == "refused":
        ai(f"http://127.0.0.1:{closed_port()}")
    else:
        ai(stubs(reply).url)
    if timeout:
        monkeypatch.setenv("AI_TIMEOUT_SECONDS", timeout)
    response = analyze(applicant)
    assert (response.status_code, response.json()["code"], response.json()["message"]) == expected
    assert kv.get(f"aiAnalysis:{applicant['email']}:personal.documents.payslips") is None
    assert kv.get(f"aiQuota:{applicant['email']}") == 1  # the failed call still used up quota


def test_api_daily_quota_refuses_before_calling_the_provider(ai, stubs, applicant, monkeypatch):
    stub = stubs(Reply(503, "down"))
    ai(stub.url)
    monkeypatch.setenv("AI_DAILY_LIMIT_PER_APPLICANT", "1")
    monkeypatch.setenv("AI_TIMEOUT_SECONDS", "1")
    assert analyze(applicant).status_code == 503
    second = analyze(applicant)
    assert second.status_code == 429 and second.json() == {"code": "quota_exceeded", "message": "Daily document check limit reached."}
    assert len(stub.requests) == 1


def test_api_prescreen_provider_down_is_503(ai, stubs, applicant, monkeypatch):
    ai(stubs(Reply(502, "bad gateway")).url)
    monkeypatch.setenv("AI_TIMEOUT_SECONDS", "1")
    response = Client(REMOTE_ADDR=applicant["ip"]).post("/api/ai/prescreen", {"loanType": "personal", "loan": {"amount": 5000, "tenure": 6}, "applicant": {}, "documents": []}, content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {applicant['token']}")
    assert response.status_code == 503 and response.json()["code"] == "provider_unavailable"
