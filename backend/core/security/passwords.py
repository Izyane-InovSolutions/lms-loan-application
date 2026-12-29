"""Password hashing, a port of ``api/_lib/auth/password.js``.

Stored format: ``"<salt>:<hash>"``, where ``salt`` is 16 random bytes as 32 lowercase hex
characters and ``hash`` is the 64-byte scrypt key (N=16384, r=8, p=1, Node's defaults) as 128 hex
characters. The salt fed to scrypt is the **hex string itself** (its ASCII bytes), not the 16 raw
bytes; the password is UTF-8. There is no algorithm prefix, so Django's hasher framework is not
used: callers use :func:`verify_password` directly.

Lengths are counted in UTF-16 code units, as JS ``String#length`` does: an emoji counts twice.
"""

from __future__ import annotations

import hashlib
import re
import secrets as _random
from typing import Any

from core.http import HttpError

from ._js import utf8

__all__ = [
    "MAX_PASSWORD_LENGTH",
    "MIN_PASSWORD_LENGTH",
    "WEAK_PASSWORD_MESSAGE",
    "hash_password",
    "js_length",
    "validate_password",
    "verify_against_dummy",
    "verify_password",
]

KEY_LENGTH = 64
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
WEAK_PASSWORD_MESSAGE = f"Use a password between {MIN_PASSWORD_LENGTH} and {MAX_PASSWORD_LENGTH} characters."

# Node's crypto.scrypt defaults.
_N, _R, _P = 16384, 8, 1
_MAXMEM = 64 * 1024 * 1024
_HEX = frozenset("0123456789abcdefABCDEF")


def js_length(text: str) -> int:
    """``String#length``: UTF-16 code units."""
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def _scrypt(password: str, salt: str, length: int) -> bytes:
    if length == 0:
        return b""  # Node's scrypt accepts keylen 0 and yields an empty buffer.
    return hashlib.scrypt(utf8(password), salt=utf8(salt), n=_N, r=_R, p=_P, maxmem=_MAXMEM, dklen=length)


def _hex_bytes(text: str) -> bytes:
    """``Buffer.from(text, 'hex')``: pairs up to the first invalid one; a lone last digit is dropped."""
    out = bytearray()
    for i in range(0, len(text) - 1, 2):
        pair = text[i : i + 2]
        if pair[0] not in _HEX or pair[1] not in _HEX:
            break
        out.append(int(pair, 16))
    return bytes(out)


def validate_password(password: Any) -> None:
    """Raises ``HttpError(400, …, 'weak_password')`` unless 12–128 characters (UTF-16 units)."""
    if not isinstance(password, str) or not (MIN_PASSWORD_LENGTH <= js_length(password) <= MAX_PASSWORD_LENGTH):
        raise HttpError(400, WEAK_PASSWORD_MESSAGE, "weak_password")


def hash_password(password: Any, *, _salt: str | None = None) -> str:
    """Validates, then returns ``"<32 hex salt>:<128 hex key>"``. ``_salt`` is for test vectors only."""
    validate_password(password)
    salt = _salt if _salt is not None else _random.token_bytes(16).hex()
    return f"{salt}:{_scrypt(password, salt, KEY_LENGTH).hex()}"


# The hash part of a well-formed stored password: a 64-byte scrypt key in hex.
_WELL_FORMED_KEY = re.compile(r"[0-9a-fA-F]{%d}" % (KEY_LENGTH * 2))


def verify_password(password: Any, stored: Any) -> bool:
    """Constant-time check of ``password`` against a stored ``salt:hash``.

    Mirrors Node: False for an empty/missing hash, a non-string password or one over 128 units
    (never hashed); only the first two ``:``-separated parts are read.

    Deliberate difference (owner's decision): Node decodes the hash part leniently
    (``Buffer.from(hex)``) and derives a key of that length, so a malformed hash such as
    ``salt:zz`` decodes to zero bytes and accepts ANY password. Here the hash part must be the
    128 hex characters every Node-made hash has (a 64-byte key); anything else never verifies.
    Every hash Node writes passes this check, so no real account is affected.
    """
    if not stored or not isinstance(password, str) or js_length(password) > MAX_PASSWORD_LENGTH:
        return False
    parts = str(stored).split(":")
    salt = parts[0]
    encoded = parts[1] if len(parts) > 1 else ""
    if not salt or not _WELL_FORMED_KEY.fullmatch(encoded):
        return False
    expected = _hex_bytes(encoded)
    actual = _scrypt(password, salt, len(expected))
    return len(actual) == len(expected) and _random.compare_digest(actual, expected)


_dummy_hash: str | None = None


def verify_against_dummy(password: Any) -> bool:
    """Runs a real scrypt against a throwaway hash so an unknown email takes as long. Always False."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password("not-a-real-password-for-timing")
    verify_password(password if isinstance(password, str) else "", _dummy_hash)
    return False
