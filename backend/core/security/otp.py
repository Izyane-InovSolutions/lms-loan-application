"""Emailed one-time codes: a port of ``api/_lib/otp.js``.

Each code serves one purpose only (``resume``, ``login``, ``consent``, ``offer``, ``sign``,
``start``). Keys and values are shared with Node in Redis:

==========================================  ===================================================  ======
Key                                         Value                                                TTL
==========================================  ===================================================  ======
``otp:<purpose>:<email>``                   ``{"id": uuid, "code": "123456", "createdAt": ms}``  600 s
``otp-attempts:<purpose>:<email>:<id>``     per-code attempt counter (max 5)                     600 s
``los:otp-fail-email:<sha256(email)>``      failures per address (lock at 20)                    24 h
``los:otp-fail-ip:<sha256(ip)>``            failures per caller (lock at 50)                     1 h
==========================================  ===================================================  ======

For ``start`` the "email" is ``email:<address>`` or ``phone:<+260…>``. :func:`check_otp`
counts the attempt *before* comparing (atomic INCR), and never consumes the code: callers call
:func:`consume_otp` once the rest of the request is sure to succeed. The returned messages are
part of the API contract, byte for byte.
"""

from __future__ import annotations

import uuid
from typing import Any

from core.kv import kv as _kv

from ._js import js_string, js_trim, js_truthy, now_ms, timing_safe_equal, utf8
from .ratelimit import count_attempt, ip_of, rate_key

__all__ = [
    "OTP_PURPOSES",
    "OTP_TTL_SECONDS",
    "attempts_key",
    "check_otp",
    "consume_otp",
    "otp_key",
    "otp_locked",
    "store_otp",
]

OTP_PURPOSES = ("resume", "login", "consent", "offer", "sign", "start")
OTP_TTL_SECONDS = 600
MAX_ATTEMPTS = 5
MAX_DAILY_FAILURES = 20
MAX_IP_FAILURES_PER_HOUR = 50
DAY_SECONDS = 24 * 60 * 60

EXPIRED = {"status": 400, "message": "That code has expired. Please request a new one."}
TOO_MANY = {"status": 429, "message": "Too many incorrect attempts. Please request a new code later."}
TOO_MANY_FOR_CODE = {"status": 429, "message": "Too many incorrect attempts. Please request a new code."}
INCORRECT = {"status": 400, "message": "The code entered is incorrect."}


def otp_key(purpose: str, email: str) -> str:
    return f"otp:{purpose}:{email}"


def attempts_key(purpose: str, email: str, record: dict) -> str:
    """Per code, by its id (``record.id || record.createdAt``)."""
    ident = record.get("id") if js_truthy(record.get("id")) else record.get("createdAt")
    return f"otp-attempts:{purpose}:{email}:{'undefined' if ident is None else js_string(ident)}"


def _daily_failures_key(email: str) -> str:
    return rate_key("otp-fail-email", email)


def _ip_failures_key(request: Any) -> str:
    return rate_key("otp-fail-ip", ip_of(request))


def _number(value: Any) -> float:
    """``Number(value || 0)`` for what a counter key can hold (NaN for junk, which never locks)."""
    if not js_truthy(value):
        return 0
    if isinstance(value, bool):
        return 1
    if isinstance(value, (int, float)):
        return value
    try:
        text = js_trim(js_string(value))
        return float(text) if text else 0
    except ValueError:
        return float("nan")


def otp_locked(email: str, request: Any = None, *, store: Any = None) -> bool:
    """True once this address (20 failures/day) or caller (50/hour) has used up its guesses."""
    store = store or _kv
    daily = store.get(_daily_failures_key(email))
    per_ip = store.get(_ip_failures_key(request)) if request is not None else None
    return _number(daily) >= MAX_DAILY_FAILURES or _number(per_ip) >= MAX_IP_FAILURES_PER_HOUR


def store_otp(purpose: str, email: str, code: str, *, store: Any = None) -> str | None:
    """Stores a new code for ``purpose``, replacing any earlier one; returns ``"OK"``."""
    store = store or _kv
    record = {"id": str(uuid.uuid4()), "code": code, "createdAt": now_ms()}
    return store.set(otp_key(purpose, email), record, ex=OTP_TTL_SECONDS)


def _same_code(a: Any, b: str) -> bool:
    return timing_safe_equal(utf8(js_string(a) if a is not None else "undefined"), utf8(b))


def check_otp(*, email: str, code: Any, purpose: str, request: Any = None, store: Any = None) -> dict | None:
    """None when ``code`` matches; otherwise ``{"status", "message"}`` to send back.

    Order, as Node: unknown purpose raises; no stored code → 400 expired; locked → 429; count
    this attempt (the 6th deletes the code → 429); wrong code → count a failure for the address
    and the caller → 400.
    """
    if purpose not in OTP_PURPOSES:
        raise ValueError(f"Unknown code purpose: {purpose}")
    store = store or _kv
    key = otp_key(purpose, email)
    record = store.get(key)
    if not js_truthy(record):
        return dict(EXPIRED)
    if otp_locked(email, request, store=store):
        return dict(TOO_MANY)
    record = record if isinstance(record, dict) else {}
    attempts = count_attempt(attempts_key(purpose, email, record), OTP_TTL_SECONDS, store=store)
    if attempts > MAX_ATTEMPTS:
        store.delete(key)
        return dict(TOO_MANY_FOR_CODE)
    given = js_trim(js_string(code) if js_truthy(code) else "")
    if not _same_code(record.get("code"), given):
        count_attempt(_daily_failures_key(email), DAY_SECONDS, store=store)
        if request is not None:
            count_attempt(_ip_failures_key(request), 60 * 60, store=store)
        return dict(INCORRECT)
    return None


def consume_otp(purpose: str, email: str, *, store: Any = None) -> int:
    """Deletes the code (``DEL``)."""
    return (store or _kv).delete(otp_key(purpose, email))
