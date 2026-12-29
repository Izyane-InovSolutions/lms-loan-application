"""Staff sign-in, session cookie, sign-out and the router's shared behaviour."""

import pytest

from harness import config, people

ADMIN = people.email("admin")


def test_login_sets_the_session_cookie(anon):
    r = anon.post("/api/v1/auth/login", json={"email": ADMIN, "password": config.PASSWORD}, expect=200)
    assert r.json()["user"]["email"] == ADMIN
    cookie = r.headers["set-cookie"]
    for attribute in ("los_session=", "Path=/", "HttpOnly", "SameSite=Lax", "Max-Age=43200"):
        assert attribute in cookie
    anon.get("/api/v1/auth/me", expect=200)


def test_email_is_trimmed_and_lowercased(anon):
    anon.post("/api/v1/auth/login", json={"email": f"  {ADMIN.upper()} ", "password": config.PASSWORD}, expect=200)


def test_wrong_password_is_refused(anon):
    r = anon.post("/api/v1/auth/login", json={"email": ADMIN, "password": "not-the-password"}, expect=401)
    assert r.json()["code"] == "invalid_credentials"


def test_unknown_email_gets_the_same_answer(anon):
    r = anon.post("/api/v1/auth/login", json={"email": "nobody@parity.test", "password": config.PASSWORD}, expect=401)
    assert r.json()["code"] == "invalid_credentials"


def test_customers_cannot_use_the_staff_sign_in(anon):
    anon.post("/api/v1/auth/login", json={"email": people.email("customer"), "password": config.PASSWORD}, expect=401)


@pytest.mark.parametrize("body", [{}, {"email": "not-an-email", "password": "x"}, {"email": ADMIN}, {"email": ADMIN, "password": ""}])
def test_invalid_input(anon, body):
    r = anon.post("/api/v1/auth/login", json=body, expect=400)
    assert r.json()["code"] == "invalid_input"


def test_eleventh_attempt_is_rate_limited(anon):
    for _ in range(10):
        anon.post("/api/v1/auth/login", json={"email": ADMIN, "password": "not-the-password"}, expect=401)
    r = anon.post("/api/v1/auth/login", json={"email": ADMIN, "password": config.PASSWORD}, expect=429)
    assert r.json()["code"] == "rate_limited"


def test_me_without_a_session(anon):
    anon.get("/api/v1/auth/me")


def test_logout_ends_the_session(signed_in):
    admin = signed_in("admin")
    admin.get("/api/v1/auth/me", expect=200)
    admin.post("/api/v1/auth/logout", expect=200)
    admin.get("/api/v1/auth/me")


def test_sessions_list(signed_in):
    signed_in("admin").get("/api/v1/auth/sessions", expect=200)


def test_cross_origin_write_is_refused(anon):
    r = anon.post(
        "/api/v1/auth/login",
        json={"email": ADMIN, "password": config.PASSWORD},
        headers={"Origin": "http://evil.example"},
        expect=403,
    )
    assert r.json()["code"] == "cross_origin"


def test_unknown_route(anon):
    r = anon.get("/api/v1/no-such-thing", expect=404, check_contract=False)
    assert r.json()["code"] == "not_found"


def test_wrong_method_lists_the_allowed_ones(anon):
    r = anon.delete("/api/v1/branding", expect=405, check_contract=False)
    assert r.json()["code"] == "method_not_allowed"
    assert "GET" in r.headers["allow"]


# --- More of sign-in -------------------------------------------------------------------

from _auth_helpers import actions, audit, make_user, sign_in_as  # noqa: E402


def test_sign_in_and_failures_are_audited(anon, signed_in):
    anon.post("/api/v1/auth/login", json={"email": ADMIN, "password": "not-the-password"}, expect=401)
    anon.post("/api/v1/auth/login", json={"email": "nobody@parity.test", "password": "not-the-password"}, expect=401)
    anon.post("/api/v1/auth/login", json={"email": ADMIN, "password": config.PASSWORD}, expect=200)
    entries = audit(signed_in("admin"), action="auth.")
    # The unknown email leaves no trace; the wrong password does, against the account.
    assert actions(entries) == ["auth.login", "auth.login", "auth.login_failed"]


def test_disabled_and_invited_accounts_cannot_sign_in(anon):
    make_user("gone@parity.test", "Gone Person", "loan_officer", status="disabled")
    make_user("new@parity.test", "New Person", "loan_officer", status="invited", password=None)
    r = anon.post("/api/v1/auth/login", json={"email": "gone@parity.test", "password": config.PASSWORD}, expect=401)
    assert r.json()["code"] == "invalid_credentials"
    anon.post("/api/v1/auth/login", json={"email": "new@parity.test", "password": config.PASSWORD}, expect=401)


def test_a_successful_sign_in_clears_the_account_counter(anon):
    for _ in range(9):
        anon.post("/api/v1/auth/login", json={"email": ADMIN, "password": "not-the-password"}, expect=401)
    anon.post("/api/v1/auth/login", json={"email": ADMIN, "password": config.PASSWORD}, expect=200)
    for _ in range(10):
        anon.post("/api/v1/auth/login", json={"email": ADMIN, "password": "not-the-password"}, expect=401)
    anon.post("/api/v1/auth/login", json={"email": ADMIN, "password": config.PASSWORD}, expect=429)


def test_me_for_each_kind_of_visitor(anon, signed_in):
    anon.get("/api/v1/auth/me", expect=200)
    signed_in("loan_officer").get("/api/v1/auth/me", expect=200)
    signed_in("dsa").get("/api/v1/auth/me", expect=200)
    signed_in("customer").get("/api/v1/auth/me", expect=200)


def test_logout_is_audited_and_harmless_when_signed_out(anon, signed_in):
    r = anon.post("/api/v1/auth/logout", expect=200)
    assert "Max-Age=0" in r.headers["set-cookie"]
    officer = signed_in("loan_officer")
    officer.post("/api/v1/auth/logout", expect=200)
    officer.post("/api/v1/auth/logout", expect=200)
    assert actions(audit(signed_in("admin"), action="auth.logout")) == ["auth.logout"]


# --- Sessions ----------------------------------------------------------------------------


def test_sessions_need_a_staff_sign_in(anon, signed_in):
    assert anon.get("/api/v1/auth/sessions", expect=401).json()["code"] == "unauthenticated"
    assert anon.post("/api/v1/auth/sessions/revoke", json={"all": True}, expect=401).json()["code"] == "unauthenticated"
    customer = signed_in("customer")
    assert customer.get("/api/v1/auth/sessions", expect=403).json()["code"] == "forbidden"
    assert customer.post("/api/v1/auth/sessions/revoke", json={"all": True}, expect=403).json()["code"] == "forbidden"


def test_revoke_one_other_session(recorder, signed_in):
    here = signed_in("admin")
    elsewhere = sign_in_as(recorder, ADMIN, "admin (other browser)")
    third = sign_in_as(recorder, ADMIN, "admin (third browser)")
    listed = here.get("/api/v1/auth/sessions", expect=200).json()["sessions"]
    assert len(listed) == 3 and sum(s["current"] for s in listed) == 1
    # Which listed id is the other browser's: the one that disappears from its own list view.
    other_ids = [s["id"] for s in elsewhere.get("/api/v1/auth/sessions", expect=200).json()["sessions"] if s["current"]]
    r = here.post("/api/v1/auth/sessions/revoke", json={"id": other_ids[0]}, expect=200)
    assert r.json() == {"revoked": 1}
    assert elsewhere.get("/api/v1/auth/me", expect=200).json()["user"] is None
    assert third.get("/api/v1/auth/me", expect=200).json()["user"] is not None
    # The current session is never revoked, even by its own id.
    current = [s["id"] for s in listed if s["current"]][0]
    assert here.post("/api/v1/auth/sessions/revoke", json={"id": current}, expect=200).json() == {"revoked": 0}
    entries = audit(here, action="auth.sessions_revoked")
    assert [entry["detail"] for entry in entries] == [{"count": 0}, {"count": 1}]


def test_revoke_all_other_sessions(recorder, signed_in):
    here = signed_in("admin")
    others = [sign_in_as(recorder, ADMIN, f"admin (browser {n})") for n in (2, 3)]
    assert here.post("/api/v1/auth/sessions/revoke", json={"all": True}, expect=200).json() == {"revoked": 2}
    for other in others:
        assert other.get("/api/v1/auth/me", expect=200).json()["user"] is None
    here.get("/api/v1/auth/sessions", expect=200)


def test_revoke_with_neither_id_nor_all_revokes_every_other(recorder, signed_in):
    """Keep-or-fix #6 (kept): the empty prefix matches every session."""
    here = signed_in("admin")
    other = sign_in_as(recorder, ADMIN, "admin (other browser)")
    assert here.post("/api/v1/auth/sessions/revoke", json={}, expect=200).json() == {"revoked": 1}
    assert other.get("/api/v1/auth/me", expect=200).json()["user"] is None


# --- Demo sign-in ------------------------------------------------------------------------


@pytest.mark.demo
@pytest.mark.parametrize("role", ["admin", "loan_officer", "sales_manager", "dsa", "partner_staff", "customer"])
def test_demo_sign_in(anon, role):
    r = anon.post("/api/v1/auth/demo", json={"role": role}, expect=200)
    assert r.json()["user"]["isDemo"] is True
    assert len(r.headers.get_list("set-cookie")) == 1
    anon.get("/api/v1/auth/me", expect=200)


@pytest.mark.demo
def test_demo_sign_in_replaces_a_session(signed_in):
    officer = signed_in("loan_officer")
    r = officer.post("/api/v1/auth/demo", json={"role": "rm"}, expect=200)
    assert len(r.headers.get_list("set-cookie")) == 1
    assert officer.get("/api/v1/auth/me", expect=200).json()["user"]["email"] == "demo.rm@demo.los.local"
    entries = audit(signed_in("admin"), action="auth.demo_login")
    assert len(entries) == 1


@pytest.mark.demo
@pytest.mark.parametrize("body", [{}, {"role": "wizard"}, {"role": ["admin"]}])
def test_demo_sign_in_needs_a_known_role(anon, body):
    r = anon.post("/api/v1/auth/demo", json=body, expect=400)
    assert r.json()["code"] == "invalid_input"
