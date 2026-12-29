"""Encrypted credentials and seal keys: a port of ``api/_lib/secrets.js``.

Format: ``enc:v1:<b64 iv>:<b64 tag>:<b64 ciphertext>``, AES-256-GCM, a 12-byte random IV, a
16-byte tag kept as its own field, no AAD, standard base64 with padding. The key is
``SHA-256(UTF-8 of LOS_SECRETS_KEY.trim())``: no KDF and no salt.

Key rules (read on every call, as Node reads ``process.env``):

* ``LOS_SECRETS_KEY`` set (after a JS ``trim``): that key.
* Unset and not a deployment (``settings.IS_PRODUCTION`` false): the fixed development key
  ``los-development-only-key-do-not-use-in-production``, so local Settings keep working.
* Unset on a deployment: :func:`encrypt_secret` raises :class:`SecretsKeyMissing`,
  :func:`decrypt_secret` returns None, and :func:`seal_key` returns None (records go unsealed).

There is **no plain-text passthrough**: ``decrypt_secret`` returns None for any value without the
``enc:v1:`` prefix (a plain-text credential left in the database reads as unset, ``''`` in
``getSetting``), for a wrong key and for tampered data. It never raises.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ._js import js_string, js_trim, js_truthy, utf8

__all__ = [
    "DEV_KEY",
    "PREFIX",
    "SecretsKeyMissing",
    "decrypt_secret",
    "decrypt_with_key",
    "encrypt_secret",
    "is_encrypted",
    "next_secret_value",
    "read_secret",
    "seal_key",
]

PREFIX = "enc:v1:"
DEV_KEY = "los-development-only-key-do-not-use-in-production"
KEY_MISSING_MESSAGE = "Set LOS_SECRETS_KEY in the environment before saving credentials in Settings."

# Tag lengths Node's decipher.setAuthTag accepts for GCM.
_NODE_TAG_LENGTHS = {4, 8, 12, 13, 14, 15, 16}
_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


class SecretsKeyMissing(RuntimeError):
    """``LOS_SECRETS_KEY`` is unset on a deployment (Node throws the same message)."""


def _configured() -> str:
    from django.conf import settings

    return js_trim(str(getattr(settings, "LOS_SECRETS_KEY", "") or ""))


def _is_deployed() -> bool:
    from django.conf import settings

    return bool(getattr(settings, "IS_PRODUCTION", False))


def _key_material() -> str:
    configured = _configured()
    if configured:
        return configured
    if _is_deployed():
        raise SecretsKeyMissing(KEY_MISSING_MESSAGE)
    return DEV_KEY


def _key() -> bytes:
    return hashlib.sha256(utf8(_key_material())).digest()


def _b64decode(text: str) -> bytes:
    """``Buffer.from(text, 'base64')``: lenient like Node (URL-safe letters, no padding needed,
    stray characters skipped, decoding stops at the first ``=``)."""
    bits = 0
    value = 0
    out = bytearray()
    for char in text:
        if char == "=":
            break
        if char == "-":
            char = "+"
        elif char == "_":
            char = "/"
        index = _B64.find(char)
        if index < 0:
            continue
        value = ((value << 6) | index) & 0xFFFFFF
        bits += 6
        if bits >= 8:
            bits -= 8
            out.append((value >> bits) & 0xFF)
    return bytes(out)


def is_encrypted(value: Any) -> bool:
    """True for a string starting with ``enc:v1:`` (``getPublicSetting``'s ``<field>Set``)."""
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt_secret(plain: Any, *, _iv: bytes | None = None) -> str | None:
    """Encrypts ``String(plain)``; None for None or ``''`` (``0`` and ``False`` are encrypted).

    ``_iv`` is for test vectors only. Raises :class:`SecretsKeyMissing` on a deployment
    without ``LOS_SECRETS_KEY``.
    """
    if plain is None or (isinstance(plain, str) and plain == ""):
        return None
    key = _key()
    iv = _iv if _iv is not None else os.urandom(12)
    encryptor = Cipher(algorithms.AES(key), modes.GCM(iv)).encryptor()
    data = encryptor.update(utf8(js_string(plain))) + encryptor.finalize()

    def encode(raw: bytes) -> str:
        return base64.b64encode(raw).decode("ascii")

    return f"{PREFIX}{encode(iv)}:{encode(encryptor.tag)}:{encode(data)}"


def decrypt_secret(stored: Any) -> str | None:
    """The plain value, or None if missing, not ``enc:v1:``, or undecryptable. Never raises."""
    return _decrypt(stored, _key)


def decrypt_with_key(stored: Any, key_material: str) -> str | None:
    """As :func:`decrypt_secret`, with a key that isn't ``LOS_SECRETS_KEY``: a previous one, while credentials are
    written again under a new key (integrations/credentials.py). Never raises."""
    return _decrypt(stored, lambda: hashlib.sha256(utf8(js_trim(str(key_material)))).digest())


def _decrypt(stored: Any, key) -> str | None:
    if not is_encrypted(stored):
        return None
    try:
        parts = stored[len(PREFIX) :].split(":")
        if len(parts) < 3:
            return None  # Node: Buffer.from(undefined) throws, caught.
        iv, tag, data = (_b64decode(part) for part in parts[:3])
        if not iv or len(tag) not in _NODE_TAG_LENGTHS:
            return None
        decryptor = Cipher(algorithms.AES(key()), modes.GCM(iv, tag, min_tag_length=4)).decryptor()
        plain = decryptor.update(data) + decryptor.finalize()
        return plain.decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - Node's catch-all: wrong key, tampering, odd IV length.
        return None


def read_secret(stored: Any) -> str:
    """A secret setting field as ``getSetting`` gives it to server code: plain text or ``''``."""
    return decrypt_secret(stored) or ""


_MISSING = object()


def next_secret_value(incoming: dict, stored: dict, field: str) -> str | None:
    """The value ``setSetting`` stores for one secret field (``api/_lib/settings.js:277-282``).

    ``incoming[field] is None`` (JSON null) clears it; a truthy value is encrypted; anything
    else (absent, ``''``, ``0``, ``False``) keeps what is stored (``stored[field] ?? null``).
    """
    value = incoming.get(field, _MISSING)
    if value is None:
        return None
    if value is not _MISSING and js_truthy(value):
        return encrypt_secret(value)
    return stored.get(field) if isinstance(stored, dict) else None


def seal_key(purpose: str) -> bytes | None:
    """``HMAC-SHA256(LOS_SECRETS_KEY.trim() or DEV_KEY, "los-seal:" + purpose)``, 32 raw bytes.

    None on a deployment without ``LOS_SECRETS_KEY``. Purposes in use: ``signature`` and
    ``data-request-subject``.
    """
    configured = _configured()
    if not configured and _is_deployed():
        return None
    return hmac.new(utf8(configured or DEV_KEY), utf8(f"los-seal:{purpose}"), hashlib.sha256).digest()
