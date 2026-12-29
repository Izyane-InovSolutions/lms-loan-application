"""Forgotten passwords: the emailed link, checking it, and setting a new password."""

import pytest

from harness import config, people
from _auth_helpers import actions, audit, enable_two_factor, get_with_secret, latest_message, make_user, no_mail_to, password_link_token, totp

OFFICER = people.email("loan_officer")
NEW_PASSWORD = "a-brand-new-password-456"
FORGOT_ANSWER = "If that email belongs to a staff account, we’ve sent a link to set a new password."


def test_forgot_password_end_to_end(anon, signed_in):
    officer = signed_in("loan_officer")
    r = anon.post("/api/v1/auth/password/forgot", json={"email": f" {OFFICER.upper()} "}, expect=200)
    assert r.json() == {"message": FORGOT_ANSWER}
    message = latest_message(OFFICER)
    assert message["Subject"] == "Reset your loan workspace password"
    assert f"{config.BASE_URL}/admin/set-password?token=" in message["Text"]
    token = password_link_token(OFFICER)

    described = get_with_secret(anon, f"/api/v1/auth/password/token?token={token}", token, expect=200).json()
    assert described == {"purpose": "reset", "email": OFFICER, "name": "Oscar Officer", "role": "loan_officer"}

    r = anon.post("/api/v1/auth/password/set", json={"token": token, "password": NEW_PASSWORD}, expect=200)
    assert r.json()["user"]["email"] == OFFICER and "los_session=" in r.headers["set-cookie"]
    anon.get("/api/v1/auth/me", expect=200)
    # Every older session is gone, the link is spent, and only the new password works.
    assert officer.get("/api/v1/auth/me", expect=200).json()["user"] is None
    get_with_secret(anon, f"/api/v1/auth/password/token?token={token}", token, expect=404)
    anon.post("/api/v1/auth/password/set", json={"token": token, "password": NEW_PASSWORD}, expect=404)
    anon.post("/api/v1/auth/login", json={"email": OFFICER, "password": config.PASSWORD}, expect=401)
    anon.post("/api/v1/auth/login", json={"email": OFFICER, "password": NEW_PASSWORD}, expect=200)
    entries = audit(signed_in("admin"), q="password")
    assert actions(entries) == ["auth.password_reset", "auth.password_reset_requested"]


def test_forgot_password_gives_the_same_answer_for_anyone(anon):
    make_user("off@parity.test", "Off Officer", "loan_officer", status="disabled")
    for email in ("nobody@parity.test", people.email("customer"), "off@parity.test"):
        assert anon.post("/api/v1/auth/password/forgot", json={"email": email}, expect=200).json() == {"message": FORGOT_ANSWER}
        assert no_mail_to(email)


def test_a_new_link_replaces_the_old_one(anon):
    anon.post("/api/v1/auth/password/forgot", json={"email": OFFICER}, expect=200)
    first = password_link_token(OFFICER)
    anon.post("/api/v1/auth/password/forgot", json={"email": OFFICER}, expect=200)
    second = password_link_token(OFFICER, at_least=2)
    assert first != second
    get_with_secret(anon, f"/api/v1/auth/password/token?token={first}", first, expect=404)
    get_with_secret(anon, f"/api/v1/auth/password/token?token={second}", second, expect=200)


def test_an_unfinished_invite_gets_a_fresh_invite(anon):
    make_user("pending@parity.test", "Pending Person", "loan_officer", status="invited", password=None)
    anon.post("/api/v1/auth/password/forgot", json={"email": "pending@parity.test"}, expect=200)
    assert latest_message("pending@parity.test")["Subject"] == "You’ve been invited to the loan workspace"
    token = password_link_token("pending@parity.test")
    assert get_with_secret(anon, f"/api/v1/auth/password/token?token={token}", token, expect=200).json()["purpose"] == "invite"


def test_forgot_password_is_limited_to_three_an_hour(anon):
    for _ in range(3):
        anon.post("/api/v1/auth/password/forgot", json={"email": "nobody@parity.test"}, expect=200)
    r = anon.post("/api/v1/auth/password/forgot", json={"email": "nobody@parity.test"}, expect=429)
    assert r.json()["code"] == "rate_limited"
    # Per address: another one is still fine.
    anon.post("/api/v1/auth/password/forgot", json={"email": OFFICER}, expect=200)


@pytest.mark.parametrize("body", [{}, {"email": "not-an-email"}, {"email": ""}])
def test_forgot_password_needs_an_email(anon, body):
    assert anon.post("/api/v1/auth/password/forgot", json=body, expect=400).json()["code"] == "invalid_input"


@pytest.mark.parametrize("query", ["", "?token=", "?token=not-a-real-token"])
def test_unknown_token(anon, query):
    assert anon.get(f"/api/v1/auth/password/token{query}", expect=404).json()["code"] == "invalid_token"


@pytest.mark.parametrize("password", [None, "", "short-pass1", "x" * 129, 123456789012])
def test_set_password_needs_a_strong_password(anon, password):
    anon.post("/api/v1/auth/password/forgot", json={"email": OFFICER}, record=False, expect=200)
    token = password_link_token(OFFICER)
    r = anon.post("/api/v1/auth/password/set", json={"token": token, "password": password}, expect=400)
    assert r.json()["code"] == "weak_password"
    # The link survives a refused password.
    get_with_secret(anon, f"/api/v1/auth/password/token?token={token}", token, expect=200)


def test_set_password_checks_the_password_before_the_token(anon):
    assert anon.post("/api/v1/auth/password/set", json={"token": "nope", "password": "short"}, expect=400).json()["code"] == "weak_password"
    assert anon.post("/api/v1/auth/password/set", json={"token": "nope", "password": NEW_PASSWORD}, expect=404).json()["code"] == "invalid_token"
    assert anon.post("/api/v1/auth/password/set", json={"password": NEW_PASSWORD}, expect=404).json()["code"] == "invalid_token"


def test_a_link_for_an_account_since_disabled_is_refused(anon, signed_in):
    anon.post("/api/v1/auth/password/forgot", json={"email": OFFICER}, expect=200)
    token = password_link_token(OFFICER)
    admin = signed_in("admin")
    officer_id = admin.get("/api/v1/users?q=officer@", record=False, expect=200).json()["users"][0]["id"]
    admin.patch(f"/api/v1/users/{officer_id}", json={"status": "disabled"}, record=False, expect=200)
    get_with_secret(anon, f"/api/v1/auth/password/token?token={token}", token, expect=404)
    anon.post("/api/v1/auth/password/set", json={"token": token, "password": NEW_PASSWORD}, expect=404)


def test_set_password_with_two_step_on_asks_for_the_code(anon, signed_in):
    secret, _ = enable_two_factor(signed_in("loan_officer"))
    anon.post("/api/v1/auth/password/forgot", json={"email": OFFICER}, expect=200)
    token = password_link_token(OFFICER)
    r = anon.post("/api/v1/auth/password/set", json={"token": token, "password": NEW_PASSWORD}, expect=200)
    assert r.json()["twoFactorRequired"] is True and "set-cookie" not in r.headers
    anon.post("/api/v1/auth/login/verify", json={"challenge": r.json()["challenge"], "code": totp(secret)}, expect=200)
    anon.get("/api/v1/auth/me", expect=200)
