"""The applicant's code when they start an application: api/_handlers/verification.js with
api/_lib/verification.js, api/_lib/staffEmail.js.

    POST /verification/start  { channel: 'email' | 'phone', email?, phone? }   → { sent: true }
    POST /verification/check  { channel, email?, phone?, code }                → { ticket, channel, value, fill? }

With a customer lookup (kyc.py): { reference, contact: 'mobile' | 'email' } sends to the contact
on the record, and the check also hands back the record's values to fill in.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from core.contract import documented
from core.http import body, fail
from core.kv import kv
from core.roles import is_staff_role
from core.security._js import js_string, js_trim, js_truthy, now_ms
from core.security.otp import check_otp, consume_otp, otp_key, store_otp
from core.security.ratelimit import ip_of, rate_key, under_limit
from core.security.tokens import generate_otp_code, generate_token
from core.settings_store import get_setting

from .emails import send_otp_email
from .inputs import EMAIL_PATTERN
from .kyc_lib import get_lookup, values_for
from .people import fetch_one
from .sms import get_sms

log = logging.getLogger("los.verification")

COOLDOWN_MS = 60 * 1000
MAX_PER_IP_PER_HOUR = 30
MAX_PER_CONTACT_PER_DAY = 15
TICKET_TTL_SECONDS = 30 * 60
CHANNELS = ("email", "phone")


# ---------------------------------------------------------------------------
# api/_lib/verification.js
# ---------------------------------------------------------------------------


def normalise_phone(value: Any) -> str | None:
    """A Zambian mobile as +260XXXXXXXXX, from 9 digits, 0-prefixed or +260; else None."""
    digits = re.sub(r"[^0-9]", "", js_string(value) if js_truthy(value) else "")
    if len(digits) == 9:
        return f"+260{digits}"
    if len(digits) == 10 and digits.startswith("0"):
        return f"+260{digits[1:]}"
    if len(digits) == 12 and digits.startswith("260"):
        return f"+{digits}"
    return None


def normalise_email(value: Any) -> str | None:
    return js_trim(js_string(value) if js_truthy(value) else "").lower() or None


def subject_for(channel: str, value: str) -> str:
    return f"{channel}:{value}"


def issue_ticket(channel: str, value: str, extra: dict | None = None) -> str:
    """A ticket (30 minutes) the draft redeems for the verified contact."""
    ticket = generate_token()
    kv.set(f"verify-ticket:{ticket}", {"channel": channel, "value": value, **(extra or {})}, ex=TICKET_TTL_SECONDS)
    return ticket


def redeem_ticket(ticket):
    if not isinstance(ticket, str) or not re.fullmatch(r"[0-9a-f]{48}", ticket):
        return None
    entry = kv.get(f"verify-ticket:{ticket}")
    if entry:
        kv.delete(f"verify-ticket:{ticket}")
    return entry


def contact_of(loan_type, data):
    data = data if isinstance(data, dict) else {}
    source = data.get("directorInfo" if loan_type == "business" else "personalInfo") or {}
    source = source if isinstance(source, dict) else {}
    return {"email": normalise_email(source.get("applicantEmail" if loan_type == "business" else "email")),
            "phone": normalise_phone(source.get("applicantPhone" if loan_type == "business" else "phone"))}


def refuse_staff_email(address: Any) -> None:
    """403 staff_account when the email belongs to a staff account (any status, any case)."""
    if not address:
        return
    row = fetch_one("select role from users where lower(email) = %s limit 1", [js_trim(js_string(address)).lower()])
    if row and is_staff_role(row["role"]):
        fail(403, "This email belongs to a staff account. Use a personal email to apply for a loan.", "staff_account")


def dev_log_codes() -> bool:
    """LOS_DEV_LOG_CODES=true, never on a deployment (runtime.js isDeployed)."""
    from django.conf import settings

    deployed = bool(os.environ.get("VERCEL")) or bool(getattr(settings, "IS_PRODUCTION", False))
    return os.environ.get("LOS_DEV_LOG_CODES") == "true" and not deployed


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


def _contact_from(data: Any) -> dict:
    data = data if isinstance(data, dict) else {}
    channel = data.get("channel")
    if not isinstance(channel, str) or channel not in CHANNELS:
        fail(400, "Choose email or phone.", "invalid_input")
    if channel == "email":
        address = normalise_email(data.get("email"))
        if not address or not EMAIL_PATTERN.match(address):
            fail(400, "Enter a valid email address.", "invalid_input")
        return {"channel": channel, "value": address}
    phone = normalise_phone(data.get("phone"))
    if not phone:
        fail(400, "Enter a valid Zambian mobile number.", "invalid_input")
    return {"channel": channel, "value": phone}


def _target(data: Any) -> dict:
    """Where the code goes: a contact on the looked-up record, or one the applicant typed."""
    data = data if isinstance(data, dict) else {}
    reference = data.get("reference")
    lookup = get_lookup(reference) if js_truthy(reference) else None
    if js_truthy(reference) and not js_truthy(lookup):
        fail(400, "That lookup has expired. Enter your ID number again.", "lookup_expired")
    lookup = lookup if isinstance(lookup, dict) else None
    contact = data.get("contact")
    if lookup and isinstance(contact, str) and contact in ("mobile", "email"):
        value = (lookup.get("contacts") or {}).get(contact) if lookup.get("found") else None
        if not value:
            fail(400, "There’s no such contact on your record.", "invalid_input")
        return {"channel": "phone" if contact == "mobile" else "email", "value": value, "lookup": lookup, "on_record": True}
    if lookup and lookup.get("found") and get_setting("kyc")["otherContact"]["policy"] == "refuse":
        fail(403, "Use one of the contacts on your record. If they’re out of date, please contact us.", "other_contact_refused")
    return {**_contact_from(data), "lookup": lookup, "on_record": False}


@documented("POST", "/api/v1/verification/start")
def start(request):
    target = _target(body(request))
    channel, value = target["channel"], target["value"]
    if channel == "email":
        refuse_staff_email(value)
    sms = get_sms() if channel == "phone" else None
    if channel == "phone" and not sms:
        fail(400, "Codes can’t be sent by text message here. Use your email instead.", "sms_unavailable")
    subject = subject_for(channel, value)
    existing = kv.get(otp_key("start", subject))
    created = existing.get("createdAt") if isinstance(existing, dict) else None
    if js_truthy(existing) and isinstance(created, (int, float)) and not isinstance(created, bool) and now_ms() - created < COOLDOWN_MS:
        fail(429, "Please wait a moment before asking for another code.", "too_soon")
    if not under_limit(rate_key("verify-start-ip", ip_of(request)), MAX_PER_IP_PER_HOUR, 60 * 60) or not under_limit(
        rate_key("verify-start-contact", subject), MAX_PER_CONTACT_PER_DAY, 24 * 60 * 60
    ):
        fail(429, "Too many codes requested. Please try again later.", "rate_limited")

    code = generate_otp_code()
    store_otp("start", subject, code)
    try:
        if channel == "email":
            send_otp_email(value, code, purpose="start")
        else:
            sms.send(value, f"Your code to start your loan application is {code}. It expires in 10 minutes. Don't share it with anyone.")
    except Exception as error:  # noqa: BLE001 - the email or text could not be sent
        if dev_log_codes():
            log.warning("[dev] could not send to %s; their start code is %s", value, code)
            return {"sent": True}
        log.warning("[verification] could not send a start code: %s", error)
        consume_otp("start", subject)
        fail(502, "We couldn’t send the email. Please try again." if channel == "email" else "We couldn’t send the text message. Try again, or use your email.", "send_failed")
    return {"sent": True}


@documented("POST", "/api/v1/verification/check")
def check(request):
    data = body(request)
    target = _target(data)
    channel, value, lookup = target["channel"], target["value"], target["lookup"]
    subject = subject_for(channel, value)
    problem = check_otp(email=subject, code=data.get("code") if isinstance(data, dict) else None, purpose="start", request=request)
    if problem:
        fail(problem["status"], problem["message"], "rate_limited" if problem["status"] == 429 else "invalid_code")
    consume_otp("start", subject)
    if not lookup:
        return {"ticket": issue_ticket(channel, value), "channel": channel, "value": value}
    contact = "record" if target["on_record"] else "other"
    values = values_for(lookup, contact, get_setting("kyc")["otherContact"])
    return {
        "ticket": issue_ticket(channel, value, {"kyc": {"reference": data.get("reference"), "contact": contact}}),
        "channel": channel,
        "value": value,
        "fill": {"values": values, "idField": lookup.get("idField"), "id": lookup.get("id")},
    }


ROUTES = [
    ("POST", "/verification/start", start),
    ("POST", "/verification/check", check),
]
