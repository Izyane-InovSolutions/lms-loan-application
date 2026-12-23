"""Two-step sign-in: setup, enable, the second step at sign-in, recovery codes, disable, policy."""

import time

import pytest

from harness import config, people
from _auth_helpers import actions, audit, enable_two_factor, require_two_factor, restores_server_caches, totp, wrong_totp  # noqa: F401

ADMIN = people.email("admin")
OFFICER = people.email("loan_officer")


def password_step(api, email=ADMIN, **kwargs):
    return api.post("/api/v1/auth/login", json={"email": email, "password": config.PASSWORD}, **kwargs)


def test_full_two_step_flow(anon, signed_in):
    admin = signed_in("admin")
    setup = admin.post("/api/v1/auth/2fa/setup", expect=200).json()
    secret = setup["secret"]
    assert setup["otpauthUrl"].startswith("otpauth://totp/") and f"secret={secret}" in setup["otpauthUrl"]
    codes = admin.post("/api/v1/auth/2fa/enable", json={"code": totp(secret)}, expect=200).json()["recoveryCodes"]
    assert len(codes) == 10 and all(len(code) == 9 and code[4] == "-" for code in codes)
    assert admin.get("/api/v1/auth/me", expect=200).json()["user"]["twoFactorEnabled"] is True

    # Sign-in now stops after the password and sets no cookie.
    first = password_step(anon, expect=200)
    assert first.json()["twoFactorRequired"] is True and "set-cookie" not in first.headers
    anon.get("/api/v1/auth/me", expect=200)
    verified = anon.post("/api/v1/auth/login/verify", json={"challenge": first.json()["challenge"], "code": totp(secret)}, expect=200)
    assert verified.json()["usedRecoveryCode"] is False and "los_session=" in verified.headers["set-cookie"]
    anon.get("/api/v1/auth/me", expect=200)
    anon.post("/api/v1/auth/logout", expect=200)

    # A recovery code works once.
    challenge = password_step(anon, expect=200).json()["challenge"]
    r = anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": codes[0]}, expect=200)
    assert r.json()["usedRecoveryCode"] is True
    anon.post("/api/v1/auth/logout", expect=200)
    challenge = password_step(anon, expect=200).json()["challenge"]
    assert anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": codes[0]}, expect=400).json()["code"] == "invalid_code"
    # Lower case and without the dash, another recovery code still matches.
    anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": codes[1].replace("-", "").lower()}, expect=200)

    # Turning it off with a current code.
    admin.post("/api/v1/auth/2fa/disable", json={"code": totp(secret)}, expect=200)
    assert admin.get("/api/v1/auth/me", expect=200).json()["user"]["twoFactorEnabled"] is False
    password_step(anon, expect=200)
    assert actions(audit(admin, action="auth.")) == [
        "auth.login",
        "auth.two_factor_disabled",
        "auth.login_recovery_code",
        "auth.logout",
        "auth.login_recovery_code",
        "auth.logout",
        "auth.login",
        "auth.two_factor_enabled",
        "auth.login",
    ]


def test_a_code_used_to_sign_in_cannot_be_used_again(anon, signed_in):
    secret, _ = enable_two_factor(signed_in("admin"))
    code = totp(secret)
    challenge = password_step(anon, expect=200).json()["challenge"]
    anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": code}, expect=200)
    anon.post("/api/v1/auth/logout", expect=200)
    challenge = password_step(anon, expect=200).json()["challenge"]
    r = anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": code}, expect=400)
    assert r.json()["code"] == "invalid_code"
    # The next step's code is accepted (one step of drift either way).
    anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": totp(secret, time.time() + 30)}, expect=200)


def test_the_challenge_is_used_up(anon, signed_in):
    secret, _ = enable_two_factor(signed_in("admin"))
    challenge = password_step(anon, expect=200).json()["challenge"]
    anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": totp(secret)}, expect=200)
    r = anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": totp(secret)}, expect=401)
    assert r.json()["code"] == "challenge_expired"


@pytest.mark.parametrize("body", [{}, {"code": "123456"}, {"challenge": "not-a-challenge", "code": "123456"}])
def test_unknown_challenge(anon, body):
    assert anon.post("/api/v1/auth/login/verify", json=body, expect=401).json()["code"] == "challenge_expired"


def test_five_wrong_codes_end_the_challenge(anon, signed_in):
    secret, _ = enable_two_factor(signed_in("admin"))
    challenge = password_step(anon, expect=200).json()["challenge"]
    for _ in range(5):
        assert anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": wrong_totp(secret)}, expect=400).json()["code"] == "invalid_code"
    r = anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": totp(secret)}, expect=429)
    assert r.json()["code"] == "rate_limited"
    anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": totp(secret)}, expect=401)


def test_ten_wrong_codes_lock_the_account_across_challenges(anon, signed_in):
    secret, _ = enable_two_factor(signed_in("admin"))
    for _ in range(2):
        challenge = password_step(anon, expect=200).json()["challenge"]
        for _ in range(5):
            anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": wrong_totp(secret)}, expect=400)
    challenge = password_step(anon, expect=200).json()["challenge"]
    assert anon.post("/api/v1/auth/login/verify", json={"challenge": challenge, "code": totp(secret)}, expect=429).json()["code"] == "rate_limited"


def test_setup_and_enable_errors(anon, signed_in):
    assert anon.post("/api/v1/auth/2fa/setup", expect=401).json()["code"] == "unauthenticated"
    assert anon.post("/api/v1/auth/2fa/enable", json={"code": "123456"}, expect=401).json()["code"] == "unauthenticated"
    assert anon.post("/api/v1/auth/2fa/disable", json={"code": "123456"}, expect=401).json()["code"] == "unauthenticated"
    customer = signed_in("customer")
    assert customer.post("/api/v1/auth/2fa/setup", expect=403).json()["code"] == "forbidden"
    assert customer.post("/api/v1/auth/2fa/enable", json={"code": "123456"}, expect=403).json()["code"] == "forbidden"
    assert customer.post("/api/v1/auth/2fa/disable", json={}, expect=403).json()["code"] == "forbidden"

    officer = signed_in("loan_officer")
    assert officer.post("/api/v1/auth/2fa/enable", json={"code": "123456"}, expect=400).json()["code"] == "no_setup"
    secret = officer.post("/api/v1/auth/2fa/setup", expect=200).json()["secret"]
    for code in (wrong_totp(secret), "12345", "abcdef", None):
        assert officer.post("/api/v1/auth/2fa/enable", json={"code": code}, expect=400).json()["code"] == "invalid_code"
    # A second setup replaces the secret: the first one's codes no longer work.
    second = officer.post("/api/v1/auth/2fa/setup", expect=200).json()["secret"]
    assert second != secret
    officer.post("/api/v1/auth/2fa/enable", json={"code": f" {totp(second)[:3]} {totp(second)[3:]} "}, expect=200)
    assert officer.post("/api/v1/auth/2fa/setup", expect=409).json()["code"] == "already_enabled"


def test_disable(signed_in):
    officer = signed_in("loan_officer")
    # Not on: nothing to do.
    officer.post("/api/v1/auth/2fa/disable", json={}, expect=200)
    secret, _ = enable_two_factor(officer)
    assert officer.post("/api/v1/auth/2fa/disable", json={}, expect=400).json()["code"] == "invalid_code"
    officer.post("/api/v1/auth/2fa/disable", json={"code": wrong_totp(secret)}, expect=400)
    officer.post("/api/v1/auth/2fa/disable", json={"password": "not-the-password"}, expect=400)
    # The password is enough.
    officer.post("/api/v1/auth/2fa/disable", json={"password": config.PASSWORD}, expect=200)
    officer.get("/api/v1/auth/me", expect=200)
    entries = audit(signed_in("admin"), entity=f"user:{officer.get('/api/v1/auth/me', record=False).json()['user']['id']}")
    assert actions(entries) == ["auth.two_factor_disabled", "auth.two_factor_enabled", "auth.login"]


def test_policy_requires_setup_before_anything_else(signed_in, restores_server_caches):
    admin = signed_in("admin")
    officer = signed_in("loan_officer")
    require_two_factor(admin, ["loan_officer"])
    me = officer.get("/api/v1/auth/me", expect=200).json()["user"]
    assert me["twoFactorSetupRequired"] is True
    r = officer.get("/api/v1/roles", expect=403)
    assert r.json()["code"] == "two_factor_setup_required"
    officer.post("/api/v1/notifications/read", json={"all": True}, expect=403)
    # What setting it up needs still works.
    officer.get("/api/v1/auth/sessions", expect=200)
    secret, _ = enable_two_factor(officer, record=True)
    assert officer.get("/api/v1/auth/me", expect=200).json()["user"]["twoFactorSetupRequired"] is False
    officer.get("/api/v1/roles", expect=200)
    # And it can't be turned off while the policy stands.
    r = officer.post("/api/v1/auth/2fa/disable", json={"code": totp(secret)}, expect=403)
    assert r.json()["code"] == "required_by_policy"


@pytest.mark.demo
def test_policy_never_asks_demo_users(signed_in, restores_server_caches):
    require_two_factor(signed_in("admin"), ["loan_officer"])
    demo = signed_in("admin")
    demo.post("/api/v1/auth/demo", json={"role": "loan_officer"}, expect=200)
    assert demo.get("/api/v1/auth/me", expect=200).json()["user"]["twoFactorSetupRequired"] is False
