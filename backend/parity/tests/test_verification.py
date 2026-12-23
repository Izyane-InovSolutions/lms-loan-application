"""Confirming the applicant's email or phone when an application starts, with and without a KYC lookup."""

import pytest

from harness import db, mail, people
from _auth_helpers import latest_message, no_mail_to, turn_on_kyc

APPLICANT = "applicant@parity.test"
RECORD_EMAIL = "zawadi.phiri@example.com"  # on the stub's record for 111111/11/1


def start(api, body, **kwargs):
    return api.post("/api/v1/verification/start", json=body, **kwargs)


def check(api, body, **kwargs):
    return api.post("/api/v1/verification/check", json=body, **kwargs)


def wrong(code: str) -> str:
    return "100000" if code != "100000" else "100001"


def test_confirm_an_email(anon):
    assert start(anon, {"channel": "email", "email": f"  {APPLICANT.upper()} "}, expect=200).json() == {"sent": True}
    message = latest_message(APPLICANT)
    assert message["Subject"] == "Your code to start your loan application"
    code = mail.latest_code(APPLICANT)
    r = check(anon, {"channel": "email", "email": APPLICANT, "code": f" {code} "}, expect=200)
    assert (r.json()["channel"], r.json()["value"]) == ("email", APPLICANT) and len(r.json()["ticket"]) == 48
    # The code is spent.
    assert check(anon, {"channel": "email", "email": APPLICANT, "code": code}, expect=400).json()["code"] == "invalid_code"


def test_a_code_for_another_contact_does_not_match(anon):
    start(anon, {"channel": "email", "email": APPLICANT}, expect=200)
    code = mail.latest_code(APPLICANT)
    check(anon, {"channel": "email", "email": "other@parity.test", "code": code}, expect=400)
    check(anon, {"channel": "email", "email": APPLICANT, "code": code}, expect=200)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"channel": "fax"},
        {"channel": "email"},
        {"channel": "email", "email": "not-an-email"},
        {"channel": "phone"},
        {"channel": "phone", "phone": "12345"},
    ],
)
def test_start_needs_a_valid_contact(anon, body):
    assert start(anon, body, expect=400).json()["code"] == "invalid_input"


@pytest.mark.parametrize("phone", ["0971234567", "971234567", "+260 97 123 4567"])
def test_no_text_messages_here(anon, phone):
    assert start(anon, {"channel": "phone", "phone": phone}, expect=400).json()["code"] == "sms_unavailable"


def test_staff_emails_cannot_apply(anon):
    r = start(anon, {"channel": "email", "email": people.email("loan_officer").upper()}, expect=403)
    assert r.json()["code"] == "staff_account"
    assert no_mail_to(people.email("loan_officer"))


def test_one_code_a_minute(anon):
    start(anon, {"channel": "email", "email": APPLICANT}, expect=200)
    assert start(anon, {"channel": "email", "email": APPLICANT}, expect=429).json()["code"] == "too_soon"


def test_codes_per_address_are_limited(anon):
    for n in range(30):
        start(anon, {"channel": "email", "email": f"applicant{n}@parity.test"}, record=False, expect=200)
    assert start(anon, {"channel": "email", "email": "one-more@parity.test"}, expect=429).json()["code"] == "rate_limited"


def test_codes_per_contact_are_limited(anon):
    r = db.redis_client()
    for _ in range(15):
        start(anon, {"channel": "email", "email": APPLICANT}, record=False, expect=200)
        r.delete(f"otp:start:email:{APPLICANT}")  # past the one-minute wait (setup only)
    assert start(anon, {"channel": "email", "email": APPLICANT}, expect=429).json()["code"] == "rate_limited"


def test_check_needs_a_valid_contact_and_a_live_code(anon):
    assert check(anon, {"channel": "email", "email": "bad", "code": "123456"}, expect=400).json()["code"] == "invalid_input"
    r = check(anon, {"channel": "email", "email": APPLICANT, "code": "123456"}, expect=400)
    assert r.json() == {"code": "invalid_code", "message": "That code has expired. Please request a new one."}


def test_six_wrong_codes_burn_the_code(anon):
    start(anon, {"channel": "email", "email": APPLICANT}, expect=200)
    code = mail.latest_code(APPLICANT)
    for _ in range(5):
        assert check(anon, {"channel": "email", "email": APPLICANT, "code": wrong(code)}, expect=400).json()["code"] == "invalid_code"
    assert check(anon, {"channel": "email", "email": APPLICANT, "code": code}, expect=429).json()["code"] == "rate_limited"
    check(anon, {"channel": "email", "email": APPLICANT, "code": code}, expect=400)


@pytest.mark.parametrize("reference", ["not-a-reference", "0" * 48])
def test_an_unknown_lookup(anon, reference):
    for call in (start, check):
        r = call(anon, {"reference": reference, "contact": "email", "code": "123456"}, expect=400)
        assert r.json()["code"] == "lookup_expired"


# --- With a customer lookup --------------------------------------------------------------


def lookup(api, id_number="111111/11/1"):
    return api.post("/api/v1/kyc/lookup", json={"idType": "nrc", "id": id_number}, record=False, expect=200).json()["reference"]


def test_code_to_the_email_on_record_fills_the_form(anon, signed_in):
    turn_on_kyc(signed_in("admin"))
    reference = lookup(anon)
    start(anon, {"reference": reference, "contact": "email"}, expect=200)
    code = mail.latest_code(RECORD_EMAIL)
    r = check(anon, {"reference": reference, "contact": "email", "code": code}, expect=200)
    fill = r.json()["fill"]
    assert (r.json()["channel"], r.json()["value"]) == ("email", RECORD_EMAIL)
    assert (fill["idField"], fill["id"], fill["values"]["personalInfo.surname"]) == ("personalInfo.nrc", "111111/11/1", "Phiri")


def test_code_to_the_mobile_on_record_needs_sms(anon, signed_in):
    turn_on_kyc(signed_in("admin"))
    reference = lookup(anon)
    assert start(anon, {"reference": reference, "contact": "mobile"}, expect=400).json()["code"] == "sms_unavailable"


def test_a_contact_the_record_does_not_have(anon, signed_in):
    turn_on_kyc(signed_in("admin"))
    for id_number in ("222222/22/2", "999999/99/9"):
        reference = lookup(anon, id_number)
        r = start(anon, {"reference": reference, "contact": "email"}, expect=400)
        assert r.json()["code"] == "invalid_input"


@pytest.mark.parametrize("policy", ["none", "fields", "all"])
def test_another_contact_gets_what_the_workspace_allows(anon, signed_in, policy):
    turn_on_kyc(signed_in("admin"), otherContact={"policy": policy, "fields": ["personalInfo.firstName", "personalInfo.surname"]})
    reference = lookup(anon)
    start(anon, {"reference": reference, "channel": "email", "email": APPLICANT}, expect=200)
    code = mail.latest_code(APPLICANT)
    check(anon, {"reference": reference, "channel": "email", "email": APPLICANT, "code": code}, expect=200)


def test_another_contact_can_be_refused(anon, signed_in):
    turn_on_kyc(signed_in("admin"), otherContact={"policy": "refuse", "fields": []})
    reference = lookup(anon)
    for call in (start, check):
        r = call(anon, {"reference": reference, "channel": "email", "email": APPLICANT, "code": "123456"}, expect=403)
        assert r.json()["code"] == "other_contact_refused"
    # Not found on the records: any contact will do.
    other = lookup(anon, "999999/99/9")
    start(anon, {"reference": other, "channel": "email", "email": APPLICANT}, expect=200)
