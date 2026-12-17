"""The standalone emailed-code endpoints: /api/otp/request, /api/otp/verify, /api/otp/verify-email.

Keep-or-fix #4: Node sends these without Cache-Control: no-store, without the same-origin
check, and with errors of {message} only. Django adds no-store, the same-origin check and a
`code` next to the unchanged message, so every test here is marked fixed("#4") and checks
those additions itself on Django (django_extras)."""

import hashlib
import json
import uuid

import pytest

from harness import config, db, mail, people
from _auth_helpers import latest_message, no_mail_to

pytestmark = pytest.mark.fixed("#4")

EMAIL = "applicant@parity.test"


def django_extras(response) -> None:
    """What Django adds on purpose (keep-or-fix #4); Node's answers are in the snapshots."""
    if config.TARGET != "django":
        return
    assert response.headers.get("cache-control") == "no-store"
    if response.status_code >= 400:
        body = response.json()
        assert body.get("message") and body.get("code"), body


def request(api, body, **kwargs):
    r = api.post("/api/otp/request", json=body, **kwargs)
    django_extras(r)
    return r


def verify(api, body, path="/api/otp/verify-email", **kwargs):
    r = api.post(path, json=body, **kwargs)
    django_extras(r)
    return r


def wrong(code: str) -> str:
    return "100000" if code != "100000" else "100001"


def rate_key(scope: str, value: str) -> str:
    return f"los:{scope}:{hashlib.sha256(value.encode()).hexdigest()}"


# --- Requesting a code -------------------------------------------------------------------


@pytest.mark.parametrize("purpose", ["resume", "login", "consent", "offer", "sign", "start", "unknown", None])
def test_request_a_code(anon, purpose):
    body = {"email": f" {EMAIL.upper()} "} | ({"purpose": purpose} if purpose else {})
    assert request(anon, body, expect=200).json() == {"message": "OTP sent."}
    message = latest_message(EMAIL)
    code = mail.latest_code(EMAIL)
    assert code in message["Text"]
    # An unknown purpose is a resume code.
    stored = purpose if purpose in ("login", "consent", "offer", "sign", "start") else "resume"
    assert db.redis_client().exists(f"otp:{stored}:{EMAIL}") == 1


def test_consent_email_names_the_signed_in_agent(signed_in):
    agent = signed_in("dsa")
    request(agent, {"email": EMAIL, "purpose": "consent"}, expect=200)
    assert "Daniel Agent" in latest_message(EMAIL)["Text"]


@pytest.mark.parametrize("body", [{}, {"email": "not-an-email"}, {"email": None}, {"email": ["a@b.c", "d@e.f"]}])
def test_request_needs_an_email(anon, body):
    r = request(anon, body, expect=400)
    assert r.json()["message"] == "Enter a valid email address."


def test_a_one_item_list_counts_as_an_email(anon):
    """Node turns the value into a string first, so ["x@y.z"] is the address x@y.z."""
    request(anon, {"email": [EMAIL]}, expect=200)
    assert mail.latest_code(EMAIL)


def test_one_code_a_minute_per_purpose(anon):
    request(anon, {"email": EMAIL}, expect=200)
    r = request(anon, {"email": EMAIL}, expect=429)
    assert r.json()["message"] == "Please wait a moment before requesting another code."
    request(anon, {"email": EMAIL, "purpose": "login"}, expect=200)


def test_codes_per_address_are_limited(anon):
    for n in range(30):
        request(anon, {"email": f"applicant{n}@parity.test"}, record=False, expect=200)
    r = request(anon, {"email": "one-more@parity.test"}, expect=429)
    assert r.json()["message"] == "Too many codes requested. Please try again later."
    assert no_mail_to("one-more@parity.test")


def test_codes_per_email_are_limited(anon):
    r = db.redis_client()
    for _ in range(15):
        request(anon, {"email": EMAIL}, record=False, expect=200)
        r.delete(f"otp:resume:{EMAIL}")  # past the one-minute wait (setup only)
    request(anon, {"email": EMAIL}, expect=429)


@pytest.mark.parametrize("path", ["/api/otp/request", "/api/otp/verify", "/api/otp/verify-email"])
@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_only_post(anon, path, method):
    r = anon.request(method, path, check_contract=False)  # the contract documents POST only
    django_extras(r)
    assert r.status_code == 405 and r.json()["message"] == "Method not allowed"
    assert r.headers["allow"] == "POST"


def test_other_sites_may_request_codes_on_node(anon):
    """Node skips the same-origin check here; Django refuses with 403 cross_origin."""
    r = anon.post("/api/otp/request", json={"email": EMAIL}, headers={"Origin": "http://evil.example"})
    if config.TARGET == "django":
        assert r.status_code == 403 and r.json()["code"] == "cross_origin"
    else:
        assert r.status_code == 200 and "cache-control" not in r.headers


# --- Confirming an email (verify-email) --------------------------------------------------


def test_verify_email(anon):
    request(anon, {"email": EMAIL}, record=False, expect=200)
    code = mail.latest_code(EMAIL)
    assert verify(anon, {"email": EMAIL.upper(), "code": f" {code} "}, expect=200).json() == {"verified": True}
    # Used up.
    assert verify(anon, {"email": EMAIL, "code": code}, expect=400).json()["message"] == "That code has expired. Please request a new one."


@pytest.mark.parametrize("body", [{}, {"email": EMAIL}, {"code": "123456"}, {"email": "bad", "code": "123456"}, {"email": EMAIL, "code": "  "}])
@pytest.mark.parametrize("path", ["/api/otp/verify", "/api/otp/verify-email"])
def test_verify_needs_an_email_and_a_code(anon, path, body):
    assert verify(anon, body, path=path, expect=400).json()["message"] == "Email and code are required."


@pytest.mark.parametrize("path", ["/api/otp/verify", "/api/otp/verify-email"])
def test_wrong_codes_then_the_code_is_burnt(anon, path):
    request(anon, {"email": EMAIL}, record=False, expect=200)
    code = mail.latest_code(EMAIL)
    for _ in range(5):
        assert verify(anon, {"email": EMAIL, "code": wrong(code)}, path=path, expect=400).json()["message"] == "The code entered is incorrect."
    r = verify(anon, {"email": EMAIL, "code": code}, path=path, expect=429)
    assert r.json()["message"] == "Too many incorrect attempts. Please request a new code."
    verify(anon, {"email": EMAIL, "code": code}, path=path, expect=400)


def test_codes_are_only_good_for_their_purpose(anon):
    request(anon, {"email": EMAIL, "purpose": "login"}, record=False, expect=200)
    code = mail.latest_code(EMAIL)
    verify(anon, {"email": EMAIL, "code": code}, expect=400)
    verify(anon, {"email": EMAIL, "code": code}, path="/api/otp/verify", expect=400)


@pytest.mark.parametrize("scope, value, limit", [("otp-fail-email", EMAIL, 20), ("otp-fail-ip", "127.0.0.1", 50)])
def test_too_many_failures_lock_every_code(anon, scope, value, limit):
    request(anon, {"email": EMAIL}, record=False, expect=200)
    code = mail.latest_code(EMAIL)
    db.redis_client().set(rate_key(scope, value), limit - 1, ex=3600)  # earlier failures (setup only)
    verify(anon, {"email": EMAIL, "code": wrong(code)}, expect=400)
    r = verify(anon, {"email": EMAIL, "code": code}, expect=429)
    assert r.json()["message"] == "Too many incorrect attempts. Please request a new code later."
    # A missing code still says "expired" first.
    verify(anon, {"email": "nobody@parity.test", "code": code}, expect=400)


# --- Resuming a draft (verify) -----------------------------------------------------------


def test_verify_without_a_draft_keeps_the_code(anon):
    request(anon, {"email": EMAIL}, record=False, expect=200)
    code = mail.latest_code(EMAIL)
    r = verify(anon, {"email": EMAIL, "code": code}, path="/api/otp/verify", expect=404)
    assert r.json()["message"] == "No in-progress application found for this email."
    verify(anon, {"email": EMAIL, "code": code}, path="/api/otp/verify", expect=404)
    # Still unspent, so it confirms the email.
    verify(anon, {"email": EMAIL, "code": code}, expect=200)


def test_verify_resumes_a_draft(anon):
    draft = {"id": str(uuid.uuid4()), "loanType": "personal", "step": 2, "data": {"personalInfo": {"email": EMAIL, "firstName": "Ann"}}, "aliases": [EMAIL]}
    r = db.redis_client()
    r.set(f"draft:{EMAIL}", json.dumps(draft), ex=3600)  # a saved draft (setup only)
    request(anon, {"email": EMAIL}, record=False, expect=200)
    code = mail.latest_code(EMAIL)
    body = verify(anon, {"email": EMAIL, "code": code}, path="/api/otp/verify", expect=200, mask=("at",)).json()
    assert body["draft"]["id"] == draft["id"] and body["draft"]["filingBranch"] is None
    assert (body["draft"]["verified"]["channel"], body["draft"]["verified"]["value"]) == ("email", EMAIL)
    assert r.get(f"draftToken:{body['draftToken']}") is not None
    assert json.loads(r.get(f"draft:{EMAIL}"))["verified"]["value"] == EMAIL
    # The code is spent.
    verify(anon, {"email": EMAIL, "code": code}, path="/api/otp/verify", expect=400)


def test_a_draft_already_confirmed_is_left_as_it_is(anon):
    draft = {"id": str(uuid.uuid4()), "loanType": "business", "data": {}, "verified": {"channel": "phone", "value": "+260971234567", "at": 1}}
    db.redis_client().set(f"draft:{EMAIL}", json.dumps(draft), ex=3600)
    request(anon, {"email": EMAIL}, record=False, expect=200)
    code = mail.latest_code(EMAIL)
    body = verify(anon, {"email": EMAIL, "code": code}, path="/api/otp/verify", expect=200).json()
    assert body["draft"]["verified"] == draft["verified"]


def test_signed_in_staff_are_not_named_in_other_purposes(signed_in):
    agent = signed_in("dsa")
    request(agent, {"email": EMAIL, "purpose": "resume"}, expect=200)
    assert "Daniel Agent" not in latest_message(EMAIL)["Text"]
    assert people.email("dsa")
