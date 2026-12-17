"""Customer SMS (accounts/sms.py) over real HTTP against a local Africa's Talking stand-in.

The provider host is hard-coded in AfricasTalking.send (sandbox or production), so the stand-in is
reached by rewriting the request URL just before the real urllib.request.urlopen runs: the
request object, form encoding, headers, socket I/O and HTTP parsing are all the code's own. The
original URL and the timeout the code asked for are recorded and asserted. No real provider is
ever contacted.

Settings come from the real settings table (set_setting, with the API key encrypted at rest), so
get_sms/text_customer read and decrypt them as in production.
"""
import logging
import time
import urllib.parse
import urllib.request
import uuid

import pytest
from django.test import Client

from accounts import sms
from core.kv import kv
from core.security.otp import otp_key
from core.security.ratelimit import rate_key
from core.settings_store import set_setting

from ._integration_servers import HttpStub, Reply

REAL_URLOPEN = urllib.request.urlopen
API_KEY = "it-only-sms-api-key"


def accepted(number="+260971234567", message_id="ATXid_it_1"):
    return {"SMSMessageData": {"Message": "Sent to 1/1 Total Cost: ZMW 0.3", "Recipients": [{"statusCode": 101, "number": number, "status": "Success", "cost": "ZMW 0.3", "messageId": message_id}]}}


@pytest.fixture
def provider(monkeypatch):
    """start(*replies, timeout=None) runs the stand-in; `timeout` overrides the socket timeout the
    code passes (15 s) so hang tests stay fast. Returns the stub; `calls` keeps what the code asked."""
    state = {"stubs": [], "calls": []}

    def start(*replies, timeout=None):
        stub = HttpStub(list(replies) or [Reply(201, json_body=accepted())]).start()
        state["stubs"].append(stub)

        def urlopen(request, timeout_arg=None, **kwargs):
            asked = kwargs.get("timeout", timeout_arg)
            stub.calls.append({"url": request.full_url, "timeout": asked})
            request.full_url = stub.url + urllib.parse.urlsplit(request.full_url).path
            return REAL_URLOPEN(request, timeout=timeout if timeout is not None else asked)

        stub.calls = []
        monkeypatch.setattr(sms.urllib.request, "urlopen", urlopen)
        return stub

    yield start
    for stub in state["stubs"]:
        stub.stop()


@pytest.fixture
def configured(db, monkeypatch):
    monkeypatch.delenv("LOS_DEV_LOG_CODES", raising=False)

    def configure(*, username="it-user", sender_id="LENDER", customer_sms=True, api_key=API_KEY):
        set_setting("sms", {"provider": "africastalking", "username": username, "apiKey": api_key, "senderId": sender_id})
        set_setting("notifications", {"customerSms": customer_sms})

    return configure


def form(request):
    return {key: values[0] for key, values in urllib.parse.parse_qs(request["body"].decode()).items()}


# --- payload, recipient and auth ----------------------------------------------------------------


@pytest.mark.parametrize("phone", ["0971234567", "971234567", "+260 97 123 4567", "260971234567", "097-123-4567", 971234567])
def test_payload_recipient_normalisation_and_auth(configured, provider, phone):
    configured()
    stub = provider()
    assert sms.text_customer(phone, "Your application LOS-1 moved on.") is True
    [request] = stub.requests
    assert request["method"] == "POST" and request["path"] == "/version1/messaging"
    assert request["headers"]["apikey"] == API_KEY  # decrypted from the settings table
    assert request["headers"]["accept"] == "application/json"
    assert request["headers"]["content-type"] == "application/x-www-form-urlencoded"
    assert form(request) == {"username": "it-user", "to": "+260971234567", "message": "Your application LOS-1 moved on.", "from": "LENDER"}
    assert stub.calls == [{"url": "https://api.africastalking.com/version1/messaging", "timeout": 15}]


def test_sandbox_username_targets_the_sandbox_host_and_no_sender_id_omits_from(configured, provider):
    configured(username="sandbox", sender_id="")
    stub = provider()
    assert sms.text_customer("0971234567", "x" * 400) is True
    sent = form(stub.requests[0])
    assert "from" not in sent and sent["message"] == "x" * 300  # cut to 300 characters
    assert stub.calls[0]["url"] == "https://api.sandbox.africastalking.com/version1/messaging"


@pytest.mark.parametrize("phone", [None, "", "12345", "+1 202 555 0100", "09712345678", "2609712345678"])
def test_invalid_recipient_is_dropped_without_calling_the_provider(configured, provider, phone):
    configured()
    stub = provider()
    assert sms.text_customer(phone, "hello") is False
    assert stub.requests == []


@pytest.mark.parametrize("setup", [dict(customer_sms=False), dict(api_key=""), dict(username="")])
def test_texts_off_or_provider_incomplete_sends_nothing(configured, provider, setup):
    configured(**setup)
    stub = provider()
    assert sms.text_customer("0971234567", "hello") is False
    assert stub.requests == []


# --- provider answers ----------------------------------------------------------------------------


def test_success_returns_the_provider_message_id(configured, provider):
    configured()
    provider(Reply(201, json_body=accepted(message_id="ATXid_abc")))
    assert sms.get_sms().send("+260971234567", "hi") == {"id": "ATXid_abc"}


@pytest.mark.parametrize("reply, message", [
    (Reply(401, "The supplied authentication is invalid"), "SMS provider answered 401"),
    (Reply(400, json_body={"SMSMessageData": {"Message": "InvalidSenderId", "Recipients": []}}), "InvalidSenderId"),
    (Reply(201, json_body={"SMSMessageData": {"Message": "Sent to 0/1", "Recipients": [{"statusCode": 403, "status": "InvalidPhoneNumber", "number": "+260971234567"}]}}), "InvalidPhoneNumber"),
    (Reply(201, json_body={"SMSMessageData": {"Recipients": [{"statusCode": 405, "status": "InsufficientBalance"}]}}), "InsufficientBalance"),
    (Reply(500, "Internal Server Error"), "SMS provider answered 500"),
    (Reply(503, ""), "SMS provider answered 503"),
    (Reply(201, "<html>not json</html>", content_type="text/html"), "SMS provider answered 201"),
])
def test_provider_rejection_raises_once_and_text_customer_reports_false(configured, provider, reply, message):
    configured()
    stub = provider(reply)
    with pytest.raises(RuntimeError, match=message):
        sms.get_sms().send("+260971234567", "hi")
    assert sms.text_customer("0971234567", "hi") is False
    assert len(stub.requests) == 2  # one per call: no retry


def test_timeout_raises_a_non_runtime_error_and_text_customer_reports_false(configured, provider):
    configured()
    stub = provider(Reply(201, json_body=accepted(), delay=3), timeout=0.5)
    started = time.monotonic()
    with pytest.raises(OSError):  # URLError / TimeoutError, not the RuntimeError of a refusal
        sms.get_sms().send("+260971234567", "hi")
    assert time.monotonic() - started < 2
    assert sms.text_customer("0971234567", "hi") is False
    assert [call["timeout"] for call in stub.calls] == [15, 15]


def test_send_is_bounded_by_its_timeout_even_when_the_provider_trickles(configured, provider, monkeypatch):
    """Node's AbortSignal.timeout(15000) bounds the whole call; urlopen's timeout bounds each
    socket operation only, so a provider trickling its answer must still be cut off."""
    configured()
    monkeypatch.setattr(sms, "SEND_TIMEOUT_SECONDS", 0.5)
    provider(Reply(201, json_body=accepted(), drip=0.015), timeout=0.5)  # ~200 bytes: ~3 s in total
    started = time.monotonic()
    try:
        sms.get_sms().send("+260971234567", "hi")
    except OSError:
        pass
    assert time.monotonic() - started < 1.5


# --- retry, duplicates, delivery status ----------------------------------------------------------


def test_no_retry_after_a_5xx(configured, provider):
    configured()
    stub = provider(Reply(503, ""), Reply(201, json_body=accepted()))
    assert sms.text_customer("0971234567", "hi") is False
    assert len(stub.requests) == 1


def test_no_duplicate_prevention_for_customer_texts(configured, provider):
    configured()
    stub = provider()
    assert [sms.text_customer("0971234567", "Same update") for _ in range(3)] == [True, True, True]
    assert len(stub.requests) == 3


def test_delivery_status_is_only_a_boolean_and_the_message_id_is_dropped(configured, provider):
    configured()
    provider(Reply(201, json_body=accepted(message_id="ATXid_keep_me")))
    assert sms.text_customer("0971234567", "hi") is True  # no id, no delivery-report hook


def test_a_failed_customer_text_is_logged(configured, provider, caplog):
    """Node's textCustomer logs console.warn('[sms] could not text +260971…: <reason>')."""
    configured()
    provider(Reply(500, "down"))
    with caplog.at_level(logging.DEBUG):
        assert sms.text_customer("0971234567", "hi") is False
    assert any(record.getMessage().startswith("[sms] could not text +260971…: ") for record in caplog.records)


@pytest.mark.django_db
def test_customer_update_task_sends_one_text_and_never_retries(configured, provider, monkeypatch):
    from accounts import emails
    from applications import tasks
    from db.models import Application
    configured()
    stub = provider(Reply(503, ""))
    monkeypatch.setattr(emails, "send_application_update_email", lambda *a, **k: None)
    row = Application.objects.create(reference=f"LOS-2026-{uuid.uuid4().int % 10**6:06d}", submission_key=f"it-{uuid.uuid4().hex}", loan_type="personal", applicant_email="sms@integration.test", applicant_name="Ada Banda", applicant_phone="0971234567", amount=5000, tenure=6, total_repayable=5600, monthly_instalment=933.33, data={})
    tasks.customer_update(str(row.pk), {"headline": "Approved", "body": "Good news"}, "https://los.example")  # raises nothing
    assert len(stub.requests) == 1
    assert form(stub.requests[0])["message"].startswith(f"Approved ({row.reference}). Details: https://los.example/my-applications")


# --- the verification route (POST /api/v1/verification/start) ------------------------------------


@pytest.fixture
def applicant():
    """A fresh phone number and client address, and cleanup of the Redis keys the route writes."""
    number = f"097{uuid.uuid4().int % 10**7:07d}"
    phone = f"+260{number[1:]}"
    ip = f"10.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}"
    yield {"number": number, "phone": phone, "ip": ip}
    subject = f"phone:{phone}"
    for key in (otp_key("start", subject), rate_key("verify-start-ip", ip), rate_key("verify-start-contact", subject)):
        kv.delete(key)


def start_code(applicant):
    return Client(REMOTE_ADDR=applicant["ip"]).post("/api/v1/verification/start", {"channel": "phone", "phone": applicant["number"]}, content_type="application/json")


def test_start_code_is_texted_once_and_a_second_request_within_60_s_is_refused(configured, provider, applicant):
    configured()
    stub = provider()
    first = start_code(applicant)
    assert first.status_code == 200 and first.json() == {"sent": True}
    stored = kv.get(otp_key("start", f"phone:{applicant['phone']}"))
    sent = form(stub.requests[0])
    assert sent["to"] == applicant["phone"] and stored["code"] in sent["message"]
    second = start_code(applicant)
    assert second.status_code == 429 and second.json()["code"] == "too_soon"
    assert len(stub.requests) == 1


@pytest.mark.parametrize("reply, timeout", [(Reply(500, "down"), None), (Reply(401, "bad key"), None), (Reply(201, json_body=accepted(), delay=3), 0.5)])
def test_failed_start_text_is_502_and_leaves_no_code_so_the_applicant_can_retry(configured, provider, applicant, reply, timeout):
    configured()
    stub = provider(reply, Reply(201, json_body=accepted()), timeout=timeout)
    failed = start_code(applicant)
    assert failed.status_code == 502
    assert failed.json() == {"code": "send_failed", "message": "We couldn’t send the text message. Try again, or use your email."}
    assert kv.get(otp_key("start", f"phone:{applicant['phone']}")) is None
    retried = start_code(applicant)  # no cooldown left behind by the failure
    assert retried.status_code == 200 and len(stub.requests) == 2


def test_start_by_text_without_a_provider_is_refused_before_any_send(configured, provider, applicant):
    configured(api_key="")
    stub = provider()
    response = start_code(applicant)
    assert response.status_code == 400 and response.json()["code"] == "sms_unavailable"
    assert stub.requests == []
