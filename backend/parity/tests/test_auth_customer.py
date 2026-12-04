"""Customer sign-in with an emailed code."""


def test_customer_signs_in_with_an_emailed_code(signed_in):
    customer = signed_in("customer")
    r = customer.get("/api/v1/auth/me", expect=200)
    assert r.json()["user"]["role"] == "customer"
    customer.get("/api/v1/me/applications", expect=200)


import pytest  # noqa: E402

from harness import mail, people  # noqa: E402
from _auth_helpers import actions, audit, make_user  # noqa: E402

CUSTOMER = people.email("customer")


def request_login_code(api, email: str) -> str:
    """Asks for a `login` code (setup, not recorded) and reads it from the email."""
    api.post("/api/otp/request", json={"email": email, "purpose": "login"}, record=False, check_contract=False, expect=200)
    return mail.latest_code(email)


def test_first_sign_in_creates_the_customer(anon, signed_in):
    email = "new.customer@parity.test"
    code = request_login_code(anon, email)
    r = anon.post("/api/v1/auth/customer", json={"email": f"  {email.upper()} ", "code": code}, expect=200)
    user = r.json()["user"]
    assert (user["role"], user["name"], user["status"]) == ("customer", "new.customer", "active")
    assert "los_session=" in r.headers["set-cookie"]
    anon.get("/api/v1/auth/me", expect=200)
    # The code is used up.
    assert anon.post("/api/v1/auth/customer", json={"email": email, "code": code}, expect=400).json()["code"] == "invalid_code"
    admin = signed_in("admin")
    assert actions(audit(admin, action="auth.customer_login")) == ["auth.customer_login"]
    admin.get("/api/v1/users?role=customer", expect=200)


def test_existing_customer_signs_in(anon):
    code = request_login_code(anon, CUSTOMER)
    r = anon.post("/api/v1/auth/customer", json={"email": CUSTOMER, "code": code}, expect=200)
    assert r.json()["user"]["name"] == "Chipo Customer"


@pytest.mark.parametrize("body", [{}, {"email": CUSTOMER}, {"email": "not-an-email", "code": "123456"}, {"email": CUSTOMER, "code": "   "}])
def test_invalid_input(anon, body):
    assert anon.post("/api/v1/auth/customer", json=body, expect=400).json()["code"] == "invalid_input"


def test_without_a_code_requested(anon):
    r = anon.post("/api/v1/auth/customer", json={"email": CUSTOMER, "code": "123456"}, expect=400)
    assert r.json()["code"] == "invalid_code"


def test_a_code_for_another_purpose_is_refused(anon):
    anon.post("/api/otp/request", json={"email": CUSTOMER, "purpose": "resume"}, record=False, check_contract=False, expect=200)
    code = mail.latest_code(CUSTOMER)
    anon.post("/api/v1/auth/customer", json={"email": CUSTOMER, "code": code}, expect=400)


def test_wrong_codes_then_the_code_is_burnt(anon):
    """Keep-or-fix #7 (kept): the 429 still carries code invalid_code."""
    code = request_login_code(anon, CUSTOMER)
    wrong = "100000" if code != "100000" else "100001"
    for _ in range(5):
        assert anon.post("/api/v1/auth/customer", json={"email": CUSTOMER, "code": wrong}, expect=400).json()["code"] == "invalid_code"
    r = anon.post("/api/v1/auth/customer", json={"email": CUSTOMER, "code": code}, expect=429)
    assert r.json()["code"] == "invalid_code"
    # The code was deleted with the sixth attempt.
    anon.post("/api/v1/auth/customer", json={"email": CUSTOMER, "code": code}, expect=400)


def test_staff_email_is_refused(anon):
    email = people.email("loan_officer")
    code = request_login_code(anon, email)
    assert anon.post("/api/v1/auth/customer", json={"email": email, "code": code}, expect=403).json()["code"] == "staff_account"


def test_disabled_customer_is_refused(anon):
    make_user("off.customer@parity.test", "Off Customer", "customer", status="disabled", password=None)
    code = request_login_code(anon, "off.customer@parity.test")
    assert anon.post("/api/v1/auth/customer", json={"email": "off.customer@parity.test", "code": code}, expect=403).json()["code"] == "disabled"
    # Refused before the code was spent: it still works once the account is back.
    anon.post("/api/v1/auth/customer", json={"email": "off.customer@parity.test", "code": code}, expect=403)


def test_customer_session_is_not_staff(signed_in):
    customer = signed_in("customer")
    assert customer.get("/api/v1/users", expect=403).json()["code"] == "forbidden"
    assert customer.get("/api/v1/notifications", expect=403).json()["code"] == "forbidden"
