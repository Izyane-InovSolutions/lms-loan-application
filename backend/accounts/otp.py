"""The standalone emailed-code endpoints (api/otp/request.js, verify.js, verify-email.js).

Keep-or-fix #4: unlike Node, these answer with `Cache-Control: no-store` (core.middleware), go
through the same-origin check (core.routing) and add an error `code` next to Node's unchanged
`message`. Everything else is as Node: the messages, statuses, limits and Redis keys.
"""

from __future__ import annotations

import logging

from core.contract import documented
from core.http import fail
from core.kv import kv
from core.roles import is_staff_role
from core.security._js import js_string, js_trim, js_truthy, now_ms
from core.security.otp import OTP_PURPOSES, check_otp, consume_otp, otp_key, store_otp
from core.security.ratelimit import ip_of, rate_key, under_limit
from core.security.tokens import generate_otp_code, generate_token, normalize_email
from core.settings_store import get_setting

from .emails import send_otp_email
from .inputs import field
from .people import fetch_one
from .verification import dev_log_codes

log = logging.getLogger("los.otp")

OTP_COOLDOWN_MS = 60 * 1000
MAX_REQUESTS_PER_IP_PER_HOUR = 30
MAX_REQUESTS_PER_EMAIL_PER_DAY = 15
DRAFT_TTL_SECONDS = 7 * 24 * 60 * 60


def _session_user(request):
    """getSessionUser(req).catch(() => null)."""
    from core.auth import session_user

    try:
        return session_user(request)
    except Exception:  # noqa: BLE001
        return None


@documented("POST", "/api/otp/request")
def request_code(request):
    email = normalize_email(field(request, "email"))
    if not email:
        fail(400, "Enter a valid email address.", "invalid_input")

    # Each purpose is only accepted by its own check; anything else is a resume code.
    purpose = field(request, "purpose")
    purpose = purpose if isinstance(purpose, str) and purpose in OTP_PURPOSES else "resume"
    key = otp_key(purpose, email)
    existing = kv.get(key)
    created = existing.get("createdAt") if isinstance(existing, dict) else None
    if js_truthy(existing) and isinstance(created, (int, float)) and not isinstance(created, bool) and now_ms() - created < OTP_COOLDOWN_MS:
        fail(429, "Please wait a moment before requesting another code.", "too_soon")
    if not under_limit(rate_key("otp-request-ip", ip_of(request)), MAX_REQUESTS_PER_IP_PER_HOUR, 60 * 60) or not under_limit(
        rate_key("otp-request-email", email), MAX_REQUESTS_PER_EMAIL_PER_DAY, 24 * 60 * 60
    ):
        fail(429, "Too many codes requested. Please try again later.", "rate_limited")

    code = generate_otp_code()
    store_otp(purpose, email, code)

    # The agent named in the email is whoever is signed in, never a name from the request.
    session = _session_user(request) if purpose in ("consent", "offer") else None
    agent_name = session["name"] if session and is_staff_role(session.get("role")) else ""
    try:
        send_otp_email(email, code, purpose=purpose, agent_name=agent_name)
    except Exception as error:  # noqa: BLE001 - the email could not be sent
        if dev_log_codes():
            log.warning("[dev] could not email %s; their %s code is %s", email, purpose, code)
            return {"message": "OTP sent."}
        log.warning("[otp] could not email a %s code: %s", purpose, error)
        kv.delete(key)
        fail(502, "Could not send the verification email. Please try again.", "send_failed")
    return {"message": "OTP sent."}


def _email_and_code(request):
    email = normalize_email(field(request, "email"))
    raw = field(request, "code")
    code = js_trim(js_string(raw) if js_truthy(raw) else "")
    if not email or not code:
        fail(400, "Email and code are required.", "invalid_input")
    return email, code


def _check(email, code, request):
    problem = check_otp(email=email, code=code, purpose="resume", request=request)
    if problem:
        fail(problem["status"], problem["message"], "rate_limited" if problem["status"] == 429 else "invalid_code")


@documented("POST", "/api/otp/verify-email")
def verify_email(request):
    """Confirms the caller owns the email address (no draft involved)."""
    email, code = _email_and_code(request)
    _check(email, code, request)
    consume_otp("resume", email)
    return {"verified": True}


def _filing_branch(draft: dict):
    """branches.js filingBranchOf: the branch of the staff member who started the draft."""
    attribution = draft.get("attribution")
    if not isinstance(attribution, dict) or not js_truthy(attribution.get("startedByStaff")):
        return None
    starter_id = attribution.get("sourcedBy")
    if not js_truthy(starter_id):
        return None
    starter = fetch_one("select branch_id from users where id = %s and status = 'active' limit 1", [js_string(starter_id)])
    if not starter or not starter.get("branch_id"):
        return None
    branch_id = starter["branch_id"]
    branches = get_setting("branches").get("list") or []
    name = next((b.get("name") for b in branches if isinstance(b, dict) and b.get("id") == branch_id), None)
    return {"id": branch_id, "name": name or branch_id}


@documented("POST", "/api/otp/verify")
def verify(request):
    """Resumes a saved draft: the code, then a draft token."""
    email, code = _email_and_code(request)
    _check(email, code, request)

    draft = kv.get(f"draft:{email}")
    if not js_truthy(draft):
        fail(404, "No in-progress application found for this email.", "no_draft")

    # Consumed only now that the resume is certain to succeed.
    consume_otp("resume", email)

    draft = draft if isinstance(draft, dict) else {}
    # The code proved the email: a draft started before codes were asked for counts as confirmed.
    if not js_truthy(draft.get("verified")) and js_truthy(draft.get("id")):
        from applications.draft_store import draft_lock, with_current_documents
        from core.kv import KVBusy

        draft["verified"] = {"channel": "email", "value": email, "at": now_ms()}
        aliases = draft.get("aliases")
        aliases = aliases if isinstance(aliases, list) else (list(aliases) if isinstance(aliases, str) else [])
        keys = [f"draft:{alias}" for alias in dict.fromkeys([js_string(entry) for entry in aliases] + [email])]

        # Under the draft's lock, with the documents stored now (an upload may have just landed).
        def writes(read):
            current = with_current_documents(draft, read(f"draft:{email}"))
            return {key: current for key in keys}

        try:
            with draft_lock(email):
                draft = kv.transaction(keys, writes, ex=DRAFT_TTL_SECONDS)[f"draft:{email}"]
        except KVBusy:
            fail(503, "We’re still saving your application. Wait a moment and try again.", "busy")

    token = generate_token()
    kv.set(f"draftToken:{token}", email, ex=DRAFT_TTL_SECONDS)
    return {"draftToken": token, "draft": {**draft, "filingBranch": _filing_branch(draft)}}


ROUTES = [
    ("POST", "/api/otp/request", request_code),
    ("POST", "/api/otp/verify", verify),
    ("POST", "/api/otp/verify-email", verify_email),
]
