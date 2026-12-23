"""Authenticator-app codes (RFC 6238) and recovery codes: a port of ``api/_lib/auth/totp.js``,
plus the replay guard from ``api/_handlers/auth.js:52,168-182``.

* HMAC-SHA1, 6 digits, 30-second steps; counter ``floor(ms / 1000 / 30)`` as 8 bytes big-endian.
* Secret: 20 random bytes, base32 (RFC 4648 alphabet) without padding: 32 characters. Stored
  encrypted in ``users.totp_secret`` (``core.security.secrets``).
* A code is accepted for steps -1, 0, +1, compared in constant time. The matched step is
  remembered in Redis at ``los:totp-used:<userId>`` (a number, 5 minutes), and a code whose step
  is ``<=`` the stored one is refused, so a code signs in once.
* Recovery codes: ten ``XXXX-XXXX`` codes; stored as a JSON list of
  ``sha256hex(code without '-', upper-cased)`` in ``users.recovery_codes``; using one removes it.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets as _random
import struct
from typing import Any
from urllib.parse import quote

from core.kv import kv as _kv

from ._js import js_string, js_trim, js_truthy, now_ms, timing_safe_equal, utf8

__all__ = [
    "DEFAULT_BRAND_NAME",
    "base32_decode",
    "base32_encode",
    "hash_recovery_code",
    "match_totp",
    "match_unused_totp",
    "needs_two_factor_setup",
    "new_recovery_codes",
    "new_totp_secret",
    "otpauth_url",
    "remember_totp_step",
    "totp_code",
    "totp_replayed",
    "use_recovery_code",
    "used_totp_key",
    "verify_totp",
]

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
STEP_SECONDS = 30
DIGITS = 6
USED_TTL_SECONDS = 5 * 60
# src/config/branding.js DEFAULT_BRAND_NAME; the handler passes the configured brand name.
DEFAULT_BRAND_NAME = "Loan Origination"

_JS_SPACE = "\t\n\v\f\r    -     　﻿"
_SPACES = re.compile(f"[{_JS_SPACE}]+")
_TRAILING_PADDING = re.compile(r"=+\Z")
_SIX_DIGITS = re.compile(r"[0-9]{6}\Z")


def base32_encode(data: bytes) -> str:
    """RFC 4648 base32 without padding (the last group is zero-filled)."""
    bits = 0
    value = 0
    output = []
    for byte in data:
        value = ((value << 8) | byte) & 0xFFFFFFFF
        bits += 8
        while bits >= 5:
            output.append(ALPHABET[(value >> (bits - 5)) & 31])
            bits -= 5
    if bits > 0:
        output.append(ALPHABET[(value << (5 - bits)) & 31])
    return "".join(output)


def base32_decode(text: Any) -> bytes:
    """Drops trailing ``=``, then all whitespace, upper-cases; ``ValueError`` on other characters."""
    clean = _SPACES.sub("", _TRAILING_PADDING.sub("", js_string(text))).upper()
    bits = 0
    value = 0
    out = bytearray()
    for char in clean:
        index = ALPHABET.find(char)
        if index == -1:
            raise ValueError("Invalid base32")
        value = ((value << 5) | index) & 0xFFFFFFFF
        bits += 5
        if bits >= 8:
            out.append((value >> (bits - 8)) & 255)
            bits -= 8
    return bytes(out)


def new_totp_secret() -> str:
    return base32_encode(_random.token_bytes(20))


def _code_at(secret: str, counter: int) -> str:
    digest = hmac.new(base32_decode(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 15
    binary = ((digest[offset] & 127) << 24) | (digest[offset + 1] << 16) | (digest[offset + 2] << 8) | digest[offset + 3]
    return str(binary % 10**DIGITS).zfill(DIGITS)


def _counter(now: float) -> int:
    return math.floor(now / 1000 / STEP_SECONDS)


def totp_code(secret: str, now: float | None = None) -> str:
    """The code for ``now`` (epoch milliseconds, default the current time)."""
    return _code_at(secret, _counter(now_ms() if now is None else now))


def match_totp(secret: str, code: Any, now: float | None = None) -> int | None:
    """The time step ``code`` belongs to if valid now or one step either side, else None."""
    candidate = _SPACES.sub("", js_string(code) if js_truthy(code) else "")
    if not _SIX_DIGITS.match(candidate):
        return None
    counter = _counter(now_ms() if now is None else now)
    for step in (-1, 0, 1):
        if timing_safe_equal(_code_at(secret, counter + step).encode(), candidate.encode()):
            return counter + step
    return None


def verify_totp(secret: str, code: Any, now: float | None = None) -> bool:
    return match_totp(secret, code, now) is not None


def otpauth_url(*, secret: str, email: str, issuer: str = DEFAULT_BRAND_NAME) -> str:
    """The ``otpauth://`` link for the QR code (``encodeURIComponent`` on label and issuer)."""

    def enc(text: str) -> str:
        return quote(text, safe="-_.!~*'()")

    return (
        f"otpauth://totp/{enc(f'{issuer}:{email}')}?secret={secret}&issuer={enc(issuer)}"
        f"&algorithm=SHA1&digits={DIGITS}&period={STEP_SECONDS}"
    )


# ---- replay guard (api/_handlers/auth.js) ----------------------------------------------------


def used_totp_key(user_id: Any) -> str:
    return f"los:totp-used:{js_string(user_id)}"


def _number(value: Any) -> float:
    """``Number(value)`` for what the key can hold (null → 0, junk → NaN)."""
    if value is None:
        return 0
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        text = js_trim(value)
        try:
            return float(text) if text else 0
        except ValueError:
            return float("nan")
    return float("nan")


def totp_replayed(user_id: Any, step: int, *, store: Any = None) -> bool:
    """``Number(await kv.get('los:totp-used:<id>')) >= step`` (NaN compares false)."""
    return _number((store or _kv).get(used_totp_key(user_id))) >= step


def remember_totp_step(user_id: Any, step: int, *, store: Any = None) -> None:
    """Stores the step just used (a JSON number, 5 minutes)."""
    (store or _kv).set(used_totp_key(user_id), step, ex=USED_TTL_SECONDS)


def match_unused_totp(user_id: Any, secret: str | None, code: Any, *, now: float | None = None, store: Any = None) -> int | None:
    """The step if ``code`` is valid and not used before, else None (then try a recovery code).

    Does not remember the step: call :func:`remember_totp_step` once sign-in goes ahead, as Node.
    """
    step = match_totp(secret, code, now) if secret else None
    if step is None or totp_replayed(user_id, step, store=store):
        return None
    return step


# ---- recovery codes ----------------------------------------------------------------------------


def hash_recovery_code(code: str) -> str:
    return hashlib.sha256(utf8(code.replace("-", "").upper())).hexdigest()


def new_recovery_codes() -> dict:
    """``{"codes": [...10 'XXXX-XXXX'], "hashes": [...]}``: show the codes once, store the hashes."""
    codes = []
    for _ in range(10):
        raw = base32_encode(_random.token_bytes(5))[:8]
        codes.append(f"{raw[:4]}-{raw[4:]}")
    return {"codes": codes, "hashes": [hash_recovery_code(code) for code in codes]}


def use_recovery_code(hashes: Any, code: Any) -> list | None:
    """The remaining hashes if ``code`` matched one (it is used up), else None."""
    hashed = hash_recovery_code(js_string(code) if js_truthy(code) else "")
    if not isinstance(hashes, list) or hashed not in hashes:
        return None
    return [entry for entry in hashes if entry != hashed]


def needs_two_factor_setup(user: dict, required_roles: list | None = None) -> bool:
    """``api/_lib/auth/twoFactor.js``: the role requires 2FA, it is off, and not a demo user.

    ``required_roles`` is ``security.requireTwoFactorRoles``; when omitted the cached policy
    from :mod:`core.security.two_factor` is used (the normal path).
    """
    if required_roles is None:
        from .two_factor import needs_two_factor_setup as with_policy

        return with_policy(user)
    return (
        not js_truthy(user.get("totp_enabled_at"))
        and not js_truthy(user.get("is_demo"))
        and user.get("role") in (required_roles or [])
    )
