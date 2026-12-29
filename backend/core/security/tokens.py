"""Random tokens and codes: a port of ``api/_lib/auth/tokens.js`` and ``api/_lib/token.js``.

========================  =====================================================  ======================
Function                  Format                                                 Node
========================  =====================================================  ======================
new_token()               32 random bytes, base64url, no padding: 43 chars       auth/tokens.js newToken
hash_token(token)         sha256(UTF-8 of String(token)), lowercase hex: 64      auth/tokens.js hashToken
new_referral_code()       8 chars from ABCDEFGHJKLMNPQRSTUVWXYZ23456789          auth/tokens.js
generate_otp_code()       "100000".."999999" (never a leading 0)                 token.js generateOtpCode
generate_token()          24 random bytes, lowercase hex: 48 chars               token.js generateToken
normalize_email(value)    trimmed, lower-cased, or None if not ``a@b.c``-shaped   token.js normalizeEmail
========================  =====================================================  ======================

Session ids, password-link ids and 2FA-challenge keys are ``hash_token`` of a ``new_token``.
Draft tokens, verification tickets and KYC lookup references are ``generate_token`` values,
checked with :data:`OPAQUE_TOKEN_PATTERN`.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets as _random
from typing import Any

from ._js import js_string, js_trim, js_truthy, utf8

__all__ = [
    "OPAQUE_TOKEN_PATTERN",
    "REFERRAL_ALPHABET",
    "generate_otp_code",
    "generate_token",
    "hash_token",
    "new_referral_code",
    "new_token",
    "normalize_email",
    "sha256_hex",
]

REFERRAL_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
OPAQUE_TOKEN_PATTERN = re.compile(r"[0-9a-f]{48}\Z")

# /^[^\s@]+@[^\s@]+\.[^\s@]+$/ with JS's \s (the trim set) and a true end anchor.
_WS = "\t\n\v\f\r    -     　﻿"
_EMAIL_PATTERN = re.compile(rf"[^{_WS}@]+@[^{_WS}@]+\.[^{_WS}@]+\Z")


def sha256_hex(text: Any) -> str:
    """``crypto.createHash('sha256').update(String(text)).digest('hex')``."""
    return hashlib.sha256(utf8(js_string(text))).hexdigest()


def new_token() -> str:
    """A secret for a cookie or emailed link (43 base64url characters). Store only its hash."""
    return base64.urlsafe_b64encode(_random.token_bytes(32)).rstrip(b"=").decode("ascii")


def hash_token(token: Any) -> str:
    """The stored id for a token: SHA-256 hex of ``String(token)``."""
    return sha256_hex(token)


def new_referral_code() -> str:
    """Eight characters without 0/O or 1/I."""
    return "".join(_random.choice(REFERRAL_ALPHABET) for _ in range(8))


def generate_otp_code() -> str:
    """Six digits, uniformly 100000–999999 (``crypto.randomInt(100000, 1000000)``)."""
    return str(100000 + _random.randbelow(900000))


def generate_token() -> str:
    """48 lowercase hex characters (draft tokens, verification tickets, KYC lookups)."""
    return _random.token_bytes(24).hex()


def normalize_email(email: Any) -> str | None:
    """``String(email || '').trim().toLowerCase()`` if it looks like ``x@y.z``, else None.

    Note: a list is stringified as JS does (``['a@b.co']`` becomes ``'a@b.co'``), which is how
    Node's OTP request accepts an email sent as a one-element list (HANDOFF suspected bug list).
    """
    trimmed = js_trim(js_string(email) if js_truthy(email) else "").lower()
    return trimmed if _EMAIL_PATTERN.match(trimmed) else None
