"""Staff and customer sign-in, two-step sign-in, sessions and password links
(api/_handlers/auth.js), under /api/v1/auth/*.

Every answer, message, Redis key and audit entry is Node's. Sign-in answers carry the user row
as it was read *before* the session was created (so `lastLoginAt` is the previous sign-in).
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings

from core.audit import record_audit
from core.auth import forget_session_user, session_user
from core.contract import documented
from core.http import HttpError, add_cookie, fail
from core.kv import kv
from core.rbac import require_user
from core.roles import ROLES, is_staff_role
from core.security._js import js_string, js_truthy
from core.security.passwords import hash_password, validate_password, verify_against_dummy, verify_password
from core.security.ratelimit import count_attempt, ip_of, rate_key, under_limit
from core.security.secrets import decrypt_secret, encrypt_secret
from core.security.sessions import SESSION_COOKIE, create_session, destroy_session, destroy_user_sessions, parse_cookies
from core.security.client_ip import header
from core.security.otp import check_otp, consume_otp
from core.security.tokens import hash_token, new_token
from core.security.totp import match_totp, new_recovery_codes, new_totp_secret, otpauth_url, remember_totp_step, totp_replayed, use_recovery_code, verify_totp
from core.security.two_factor import needs_two_factor_setup

from .branding import brand_name
from .emails import send_password_link_email
from .inputs import email as parse_email
from .inputs import field, text
from .people import execute, fetch_all, fetch_one, now, public_user, role_label, user_by_email, user_by_id

log = logging.getLogger("los.auth")

RESET_TTL_MS = 60 * 60 * 1000
INVITE_TTL_MS = 7 * 24 * 60 * 60 * 1000
LOGIN_WINDOW_SECONDS = 15 * 60
MAX_LOGIN_FAILURES = 10
MAX_LOGIN_FAILURES_PER_IP = 50
MAX_TWO_FACTOR_FAILURES = 10
TWO_FACTOR_CHALLENGE_SECONDS = 5 * 60
INVALID_CREDENTIALS = "That email and password don’t match an active staff account."
INVALID_TOKEN = "This link has expired or has already been used. Ask for a new one."
CHALLENGE_EXPIRED = "That sign-in has expired. Enter your password again."


# ---------------------------------------------------------------------------
# Environment switches (Node reads process.env)
# ---------------------------------------------------------------------------


def _node_env() -> str:
    return os.environ.get("NODE_ENV", getattr(settings, "ENVIRONMENT", "development"))


def _is_deployed() -> bool:
    """runtime.js isDeployed: Vercel or NODE_ENV=production."""
    return bool(os.environ.get("VERCEL")) or _node_env() == "production" or bool(getattr(settings, "IS_PRODUCTION", False))


def demo_enabled() -> bool:
    # Fix #19: never on a live site. Node allows it there with LOS_DEMO_ENABLED=true, and it signs
    # anyone in as any role, administrator included.
    if settings.LIVE_SITE:
        return False
    flag = os.environ.get("LOS_DEMO_ENABLED")
    return flag == "true" or (not os.environ.get("VERCEL") and _node_env() != "production" and flag != "false")


def features() -> dict:
    """features.js: admin tools switched on by variable (on locally unless set to "false")."""

    def flag(name: str) -> bool:
        value = os.environ.get(name)
        return value == "true" or (not _is_deployed() and value != "false")

    return {"dataWipe": flag("LOS_DATA_WIPE_ENABLED"), "retentionSettings": flag("LOS_RETENTION_SETTINGS_ENABLED")}


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------


def login_key(request, address: str) -> str:
    return rate_key("login", f"{address}|{ip_of(request)}")


def two_factor_failures_key(user_id) -> str:
    return rate_key("2fa-fail", user_id)


def challenge_key(token) -> str:
    return f"los:2fa-challenge:{hash_token(token)}"


def _number(value) -> float:
    """`Number(value) || 0` for a counter read back from Redis."""
    if value is None or isinstance(value, bool):
        return float(bool(value))
    if isinstance(value, (int, float)):
        return value if value == value else 0
    try:
        return float(str(value).strip() or 0)
    except ValueError:
        return 0


def _sign_in(request, user: dict) -> None:
    """createSession: the row, last_login_at, and the cookie (the only Set-Cookie sent)."""
    created = create_session(request, user)
    add_cookie(request, created.cookie)
    forget_session_user(request)


# ---------------------------------------------------------------------------
# The first administrator
# ---------------------------------------------------------------------------


def bootstrap_admin() -> None:
    """LOS_ADMIN_EMAIL / LOS_ADMIN_PASSWORD seed one admin while there is no staff account."""
    address = parse_email(os.environ.get("LOS_ADMIN_EMAIL"))
    password = os.environ.get("LOS_ADMIN_PASSWORD")
    if not address or not password:
        return
    if fetch_one("select id from users where role <> 'customer' and is_demo = false limit 1"):
        return
    try:
        password_hash = hash_password(password)
    except HttpError as error:
        log.warning("[auth] LOS_ADMIN_PASSWORD not used: %s No administrator was created.", error.message)
        return
    name = text(os.environ.get("LOS_ADMIN_NAME"), 100) or "Administrator"
    execute(
        "insert into users (email, name, role, status, password_hash) values (%s, %s, 'admin', 'active', %s) on conflict do nothing",
        [address, name, password_hash],
    )


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


@documented("GET", "/api/v1/auth/me")
def me(request):
    user = session_user(request)
    shown = None
    if user:
        shown = {**public_user(user), "twoFactorSetupRequired": bool(is_staff_role(user.get("role")) and needs_two_factor_setup(user))}
    return {"user": shown, "demoEnabled": demo_enabled(), "features": features()}


@documented("POST", "/api/v1/auth/login")
def login(request):
    address = parse_email(field(request, "email"))
    password = field(request, "password")
    if not address or not isinstance(password, str) or not password:
        fail(400, "Enter your email and password.", "invalid_input")

    if not under_limit(login_key(request, address), MAX_LOGIN_FAILURES, LOGIN_WINDOW_SECONDS) or not under_limit(
        rate_key("login-ip", ip_of(request)), MAX_LOGIN_FAILURES_PER_IP, LOGIN_WINDOW_SECONDS
    ):
        fail(429, "Too many sign-in attempts. Try again in 15 minutes.", "rate_limited")

    bootstrap_admin()
    user = user_by_email(address)
    # One message for every failure; the dummy check keeps the timing the same too.
    if not user or not is_staff_role(user["role"]) or not user["password_hash"]:
        verify_against_dummy(password)
        fail(401, INVALID_CREDENTIALS, "invalid_credentials")
    if not verify_password(password, user["password_hash"]):
        record_audit(request=request, actor=user, action="auth.login_failed", entity_type="user", entity_id=user["id"])
        fail(401, INVALID_CREDENTIALS, "invalid_credentials")
    if user["status"] != "active":
        fail(401, INVALID_CREDENTIALS, "invalid_credentials")

    # Two-step sign-in: the session waits for the code; the attempt count is cleared then.
    if user["totp_enabled_at"]:
        return start_two_factor_challenge(user, login_key(request, address))

    kv.delete(login_key(request, address))
    _sign_in(request, user)
    record_audit(request=request, actor=user, action="auth.login", entity_type="user", entity_id=user["id"])
    return {"user": public_user(user)}


def start_two_factor_challenge(user: dict, login_rate_key: str | None = None) -> dict:
    """A pending second step for `user`; `login_rate_key` is cleared once it succeeds."""
    challenge = new_token()
    kv.set(challenge_key(challenge), {"userId": user["id"], "loginRateKey": login_rate_key}, ex=TWO_FACTOR_CHALLENGE_SECONDS)
    return {"twoFactorRequired": True, "challenge": challenge}


@documented("POST", "/api/v1/auth/login/verify")
def verify_login(request):
    challenge = text(field(request, "challenge"), 100)
    code = text(field(request, "code"), 20)
    stored = kv.get(challenge_key(challenge)) if challenge else None
    if not js_truthy(stored):
        fail(401, CHALLENGE_EXPIRED, "challenge_expired")
    stored = stored if isinstance(stored, dict) else {}
    # Counted before the check, atomically, so parallel guesses can't share one attempt.
    attempts = count_attempt(f"{challenge_key(challenge)}:attempts", TWO_FACTOR_CHALLENGE_SECONDS)
    account_failures = _number(kv.get(two_factor_failures_key(stored.get("userId"))))
    if attempts > 5 or account_failures >= MAX_TWO_FACTOR_FAILURES:
        kv.delete(challenge_key(challenge))
        fail(429, "Too many wrong codes. Wait 15 minutes, then enter your password again.", "rate_limited")

    user = user_by_id(stored.get("userId"))
    if not user or user["status"] != "active" or not user["totp_enabled_at"]:
        fail(401, CHALLENGE_EXPIRED, "challenge_expired")

    secret = decrypt_secret(user["totp_secret"])
    step = match_totp(secret, code) if secret else None
    # A code already used to sign in (valid for up to 90 seconds) is refused.
    replayed = step is not None and totp_replayed(user["id"], step)
    used_recovery = False
    if step is None or replayed:
        remaining = use_recovery_code(user["recovery_codes"], code)
        if remaining is None:
            count_attempt(two_factor_failures_key(user["id"]), LOGIN_WINDOW_SECONDS)
            fail(400, "That code isn’t right. Check your authenticator app and try again.", "invalid_code")
        from core.json import dumps

        execute("update users set recovery_codes = %s::jsonb where id = %s", [dumps(remaining), user["id"]])
        used_recovery = True
    else:
        remember_totp_step(user["id"], step)
    kv.delete(challenge_key(challenge))
    kv.delete(two_factor_failures_key(user["id"]))
    if stored.get("loginRateKey"):
        kv.delete(stored["loginRateKey"])
    _sign_in(request, user)
    record_audit(
        request=request,
        actor=user,
        action="auth.login_recovery_code" if used_recovery else "auth.login",
        entity_type="user",
        entity_id=user["id"],
    )
    return {"user": public_user(user), "usedRecoveryCode": used_recovery}


def _staff(request) -> dict:
    return require_user(request, staff=True, allow_two_factor_setup=True)


@documented("POST", "/api/v1/auth/2fa/setup")
def setup_two_factor(request):
    """A new secret (stored encrypted, not yet active) and the QR link for it."""
    user = _staff(request)
    if user["totp_enabled_at"]:
        fail(409, "Two-step sign-in is already on. Turn it off first to set up a new phone.", "already_enabled")
    secret = new_totp_secret()
    execute("update users set totp_secret = %s, updated_at = %s where id = %s", [encrypt_secret(secret), now(), user["id"]])
    return {"secret": secret, "otpauthUrl": otpauth_url(secret=secret, email=user["email"], issuer=brand_name())}


@documented("POST", "/api/v1/auth/2fa/enable")
def enable_two_factor(request):
    """Confirms setup with a first code; the recovery codes are shown this once."""
    user = _staff(request)
    secret = decrypt_secret(user["totp_secret"])
    if not secret:
        fail(400, "Start the setup again.", "no_setup")
    if not verify_totp(secret, field(request, "code")):
        fail(400, "That code isn’t right. Enter the six digits your app shows now.", "invalid_code")
    generated = new_recovery_codes()
    from core.json import dumps

    moment = now()
    execute(
        "update users set totp_enabled_at = %s, recovery_codes = %s::jsonb, updated_at = %s where id = %s",
        [moment, dumps(generated["hashes"]), moment, user["id"]],
    )
    record_audit(request=request, actor=user, action="auth.two_factor_enabled", entity_type="user", entity_id=user["id"])
    return {"recoveryCodes": generated["codes"]}


@documented("POST", "/api/v1/auth/2fa/disable")
def disable_two_factor(request):
    """Off, after a current code or the password proves it is really them."""
    user = _staff(request)
    if not user["totp_enabled_at"]:
        return {"ok": True}
    secret = decrypt_secret(user["totp_secret"])
    password = field(request, "password")
    proven = bool(secret and verify_totp(secret, field(request, "code"))) or bool(js_truthy(password) and verify_password(password, user["password_hash"]))
    if not proven:
        fail(400, "Enter a current code from your app, or your password.", "invalid_code")
    if needs_two_factor_setup({**user, "totp_enabled_at": None}):
        fail(403, "Your role requires two-step sign-in, so it can’t be turned off.", "required_by_policy")
    execute(
        "update users set totp_secret = null, totp_enabled_at = null, recovery_codes = null, updated_at = %s where id = %s",
        [now(), user["id"]],
    )
    record_audit(request=request, actor=user, action="auth.two_factor_disabled", entity_type="user", entity_id=user["id"])
    return {"ok": True}


def _current_session_id(request) -> str:
    return hash_token(parse_cookies(header(request, "cookie")).get(SESSION_COOKIE) or "")


@documented("GET", "/api/v1/auth/sessions")
def list_sessions(request):
    """The signed-in person's browsers, newest activity first."""
    user = _staff(request)
    current = _current_session_id(request)
    rows = fetch_all("select * from sessions where user_id = %s order by last_seen_at desc", [user["id"]])
    return {
        "sessions": [
            {
                "id": row["id"][:16],
                "current": row["id"] == current,
                "createdAt": row["created_at"],
                "lastSeenAt": row["last_seen_at"],
                "ip": row["ip"],
                "userAgent": row["user_agent"],
            }
            for row in rows
        ]
    }


@documented("POST", "/api/v1/auth/sessions/revoke")
def revoke_sessions(request):
    """Signs out one other browser (by the listed id prefix), or all of them."""
    user = _staff(request)
    current = _current_session_id(request)
    rows = fetch_all("select id from sessions where user_id = %s", [user["id"]])
    if js_truthy(field(request, "all")):
        target = [row for row in rows if row["id"] != current]
    else:
        prefix = text(field(request, "id"), 16)
        target = [row for row in rows if row["id"].startswith(prefix) and row["id"] != current]
    if target:
        execute("delete from sessions where id = any(%s)", [[row["id"] for row in target]])
    record_audit(
        request=request,
        actor=user,
        action="auth.sessions_revoked",
        entity_type="user",
        entity_id=user["id"],
        detail={"count": len(target)},
    )
    return {"revoked": len(target)}


@documented("POST", "/api/v1/auth/logout")
def logout(request):
    user = session_user(request)
    add_cookie(request, destroy_session(request))
    forget_session_user(request)
    if user:
        record_audit(request=request, actor=user, action="auth.logout", entity_type="user", entity_id=user["id"])
    return {"ok": True}


# ---------------------------------------------------------------------------
# Password links (shared with the users module: invites and admin-triggered resets)
# ---------------------------------------------------------------------------


def secret_link_origin(request) -> str:
    """http.js secretLinkOrigin: APP_URL, never the Host header in production."""
    configured = (getattr(settings, "APP_URL", "") or "").rstrip("/")
    if configured:
        return configured
    if _node_env() == "production" or getattr(settings, "IS_PRODUCTION", False):
        fail(500, "Set APP_URL to this site’s address before it can email password links.", "app_url_missing")
    host = header(request, "x-forwarded-host") or header(request, "host")
    proto = header(request, "x-forwarded-proto") or "http"
    return f"{proto}://{host}"


def issue_password_link(request, *, user: dict, purpose: str, actor: dict | None) -> dict:
    """A one-time password link, emailed: `{"emailed": bool, "url": str}`. A new link replaces
    any outstanding one, so only the latest email works."""
    origin = secret_link_origin(request)
    token = new_token()
    ttl = INVITE_TTL_MS if purpose == "invite" else RESET_TTL_MS
    execute("delete from password_tokens where user_id = %s and used_at is null", [user["id"]])
    execute(
        "insert into password_tokens (id, user_id, purpose, expires_at, created_by) values (%s, %s, %s, %s, %s)",
        [hash_token(token), user["id"], purpose, now() + timedelta(milliseconds=ttl), (actor or {}).get("id")],
    )
    url = f"{origin}/admin/set-password?token={quote(token, safe='-_.!~*()' + chr(39))}"
    try:
        send_password_link_email(
            user["email"],
            name=user["name"],
            url=url,
            purpose=purpose,
            invited_by=(actor or {}).get("name"),
            role_label=role_label(user["role"]),
        )
        return {"emailed": True, "url": url}
    except Exception as error:  # noqa: BLE001 - the link still works; the admin can copy it
        log.warning("[auth] could not email %s link: %s", purpose, error)
        return {"emailed": False, "url": url}


@documented("POST", "/api/v1/auth/password/forgot")
def forgot_password(request):
    address = parse_email(field(request, "email"))
    if not address:
        fail(400, "Enter a valid email address.", "invalid_input")
    if not under_limit(rate_key("forgot", address), 3, 60 * 60):
        fail(429, "Too many reset requests. Try again later.", "rate_limited")
    user = user_by_email(address)
    if user and is_staff_role(user["role"]) and user["status"] not in ("disabled", "deleted"):
        # Someone who never finished their invite gets a fresh invite rather than a "reset".
        issue_password_link(request, user=user, purpose="invite" if user["status"] == "invited" else "reset", actor=None)
        record_audit(request=request, actor=user, action="auth.password_reset_requested", entity_type="user", entity_id=user["id"])
    # Same answer whether or not the account exists.
    return {"message": "If that email belongs to a staff account, we’ve sent a link to set a new password."}


def find_password_token(token) -> dict | None:
    """The unused, unexpired token and its (not disabled or deleted) user, or None."""
    if not js_truthy(token):
        return None
    row = fetch_one(
        "select t.id as token_id, t.purpose as token_purpose, u.* from password_tokens t "
        "inner join users u on u.id = t.user_id "
        "where t.id = %s and t.used_at is null and t.expires_at > %s limit 1",
        [hash_token(token), now()],
    )
    if not row or row["status"] in ("disabled", "deleted"):
        return None
    return row


@documented("GET", "/api/v1/auth/password/token")
def describe_password_token(request):
    row = find_password_token(request.search_params.get("token"))
    if not row:
        fail(404, INVALID_TOKEN, "invalid_token")
    return {"purpose": row["token_purpose"], "email": row["email"], "name": row["name"], "role": row["role"]}


@documented("POST", "/api/v1/auth/password/set")
def set_password(request):
    password = field(request, "password")
    validate_password(password)
    row = find_password_token(field(request, "token"))
    if not row:
        fail(404, INVALID_TOKEN, "invalid_token")

    password_hash = hash_password(password)
    moment = now()
    execute("update password_tokens set used_at = %s where id = %s", [moment, row["token_id"]])
    execute("update users set password_hash = %s, status = 'active', updated_at = %s where id = %s", [password_hash, moment, row["id"]])
    user = user_by_id(row["id"])

    # Anyone holding an old session loses it when the password changes.
    destroy_user_sessions(user["id"])
    record_audit(
        request=request,
        actor=user,
        action="auth.invite_accepted" if row["token_purpose"] == "invite" else "auth.password_reset",
        entity_type="user",
        entity_id=user["id"],
    )
    # The link proves control of the mailbox only: with two-step sign-in on, the code is still asked.
    if user["totp_enabled_at"]:
        return start_two_factor_challenge(user)
    _sign_in(request, user)
    return {"user": public_user(user)}


@documented("POST", "/api/v1/auth/customer")
def customer_sign_in(request):
    """Customer sign-in with the emailed `login` code; creates the customer on first use."""
    address = parse_email(field(request, "email"))
    code = text(field(request, "code"), 12)
    if not address or not code:
        fail(400, "Enter your email and the code we sent you.", "invalid_input")

    problem = check_otp(email=address, code=code, purpose="login", request=request)
    if problem:
        fail(problem["status"], problem["message"], "invalid_code")

    user = user_by_email(address)
    if user and is_staff_role(user["role"]):
        fail(403, "This email belongs to a staff account. Sign in on the staff page instead.", "staff_account")
    if user and user["status"] in ("disabled", "deleted"):
        fail(403, "This account has been disabled.", "disabled")

    consume_otp("login", address)
    if not user:
        created = fetch_one(
            "insert into users (email, name, role, status) values (%s, %s, 'customer', 'active') returning id",
            [address, address.split("@")[0]],
        )
        user = user_by_id(created["id"])
    # Applications filed under this email before the account existed become theirs.
    execute(
        "update applications set customer_id = %s where applicant_email = %s and customer_id is null",
        [user["id"], address],
    )
    _sign_in(request, user)
    record_audit(request=request, actor=user, action="auth.customer_login", entity_type="user", entity_id=user["id"])
    return {"user": public_user(user)}


DEMO_NAMES = {
    "admin": "Natasha Kalaba",
    "loan_officer": "Mwila Sakala",
    "sales_manager": "Bwalya Musonda",
    "rm": "Chanda Lungu",
    "dsa": "Kelvin Mbewe",
    "legal_officer": "Mulenga Banda",
    "customer": "Thandiwe Phiri",
}


def ensure_demo_user(role: str) -> dict:
    """The sample user for a role, created on first use; the demo DSA reports to the demo RM."""
    address = f"demo.{role.replace('_', '-', 1)}@demo.los.local"
    existing = user_by_email(address)
    if existing:
        return existing
    manager = ensure_demo_user("rm") if role == "dsa" else None
    created = fetch_one(
        "insert into users (email, name, role, status, is_demo, manager_id, referral_code) "
        "values (%s, %s, %s, 'active', true, %s, %s) on conflict do nothing returning id",
        [
            address,
            DEMO_NAMES.get(role) or f"Demo {js_string(role_label(role)).lower()}",
            role,
            manager["id"] if manager else None,
            f"DEMO{role.upper()}" if role in ("dsa", "rm") else None,
        ],
    )
    # Lost a race with a parallel first sign-in: read the row the other request wrote.
    return user_by_id(created["id"]) if created else user_by_email(address)


@documented("POST", "/api/v1/auth/demo")
def demo_sign_in(request):
    """Signs in as a sample user for a role (flagged is_demo)."""
    if not demo_enabled():
        fail(403, "Demo access is turned off.", "demo_disabled")
    role = field(request, "role")
    if not isinstance(role, str) or role not in ROLES:
        fail(400, "Choose a role to try.", "invalid_input")
    user = ensure_demo_user(role)
    # Node sets the clearing cookie and then the new one on the same header: only the new one goes out.
    destroy_session(request)
    _sign_in(request, user)
    record_audit(request=request, actor=user, action="auth.demo_login", entity_type="user", entity_id=user["id"])
    return {"user": public_user(user)}


ROUTES = [
    ("GET", "/auth/me", me),
    ("POST", "/auth/login", login),
    ("POST", "/auth/login/verify", verify_login),
    ("POST", "/auth/2fa/setup", setup_two_factor),
    ("POST", "/auth/2fa/enable", enable_two_factor),
    ("POST", "/auth/2fa/disable", disable_two_factor),
    ("GET", "/auth/sessions", list_sessions),
    ("POST", "/auth/sessions/revoke", revoke_sessions),
    ("POST", "/auth/logout", logout),
    ("POST", "/auth/password/forgot", forgot_password),
    ("GET", "/auth/password/token", describe_password_token),
    ("POST", "/auth/password/set", set_password),
    ("POST", "/auth/customer", customer_sign_in),
    ("POST", "/auth/demo", demo_sign_in),
]

__all__ = ["ROUTES", "issue_password_link", "public_user", "start_two_factor_challenge", "uuid"]
