"""The signature seal and the data-request subject hash (``api/_lib/signing.js:41-68``,
``api/_handlers/privacy.js:32``).

The seal is ``hex(HMAC-SHA256(seal_key('signature'), JSON.stringify(fields)))`` where ``fields``
is an 11-element array (see :func:`sealed_fields`). ``JSON.stringify`` is reproduced byte for
byte by :func:`core.security._js.json_stringify`: compact, no ASCII escaping, ``\\u00xx`` for
control characters, ``\\udxxx`` for lone surrogates, JS number formatting.

**Timestamps**: the seal uses ``toISOString()``, so milliseconds only. Postgres keeps
microseconds, so a row Django inserts must have ``signed_at`` passed through
:func:`core.security._js.truncate_to_ms` *before* both inserting and sealing, or Node (which
reads the column back into a millisecond ``Date``) will compute a different seal.

Rows may be dicts with Node's camelCase keys (``signerName``), dicts with the column names
(``signer_name``), or objects with either as attributes (a Django model instance).
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from ._js import JsTypeError, iso_string, js_string, js_trim, js_truthy, json_stringify, timing_safe_equal, utf8
from .secrets import seal_key

__all__ = ["hash_data_request_subject", "seal_of", "sealed_fields", "verify_seal"]

_SNAKE = {
    "applicationId": "application_id",
    "signerName": "signer_name",
    "signerEmail": "signer_email",
    "codeVerified": "code_verified",
    "capturedBy": "captured_by",
    "signedAt": "signed_at",
    "documentId": "document_id",
    "signedDocumentId": "signed_document_id",
    "signedSha256": "signed_sha256",
}
_ABSENT = object()


def _get(row: Any, name: str) -> Any:
    """``row[name]``, trying the camelCase name, then the snake_case one; None when absent."""
    for key in (name, _SNAKE.get(name, name)):
        if isinstance(row, dict):
            value = row.get(key, _ABSENT)
        else:
            value = getattr(row, key, _ABSENT)
        if value is not _ABSENT:
            return value
    return None


def sealed_fields(row: Any) -> str:
    """The exact string Node HMACs: ``JSON.stringify([...])`` of, in order,

    ``id, applicationId, signerName, signerEmail, method, Boolean(codeVerified),
    capturedBy ?? null, ip ?? null, new Date(signedAt).toISOString(),
    sha256hex(String(image || '')), documents.map(e => [kind, documentId, sha256,
    signedDocumentId, signedSha256])``.

    ``label`` and ``templateVersion`` of each document are not sealed. ``signedAt`` of None is
    the epoch, as ``new Date(null)`` is.
    """
    signed_at = _get(row, "signedAt")
    image = _get(row, "image")
    documents = _get(row, "documents")
    if not js_truthy(documents):
        documents = []
    if not isinstance(documents, (list, tuple)):
        raise JsTypeError("(row.documents || []).map is not a function")
    entries = []
    for entry in documents:
        if entry is None:
            raise JsTypeError("Cannot read properties of null")
        entries.append([_get(entry, name) for name in ("kind", "documentId", "sha256", "signedDocumentId", "signedSha256")])
    fields = [
        _get(row, "id"),
        _get(row, "applicationId"),
        _get(row, "signerName"),
        _get(row, "signerEmail"),
        _get(row, "method"),
        js_truthy(_get(row, "codeVerified")),
        _get(row, "capturedBy"),
        _get(row, "ip"),
        iso_string(0 if signed_at is None else signed_at),
        hashlib.sha256(utf8(js_string(image) if js_truthy(image) else "")).hexdigest(),
        entries,
    ]
    return json_stringify(fields)  # type: ignore[return-value]


def seal_of(row: Any) -> str | None:
    """The lowercase hex seal for a record, or None when there is no seal key (unsealed)."""
    key = seal_key("signature")
    if key is None:
        return None
    return hmac.new(key, utf8(sealed_fields(row)), hashlib.sha256).hexdigest()


def verify_seal(row: Any) -> bool | None:
    """True if the record still matches its seal, False if not, None if never sealed or no key.

    This is what the API exposes as ``sealValid`` (the raw seal is never sent).
    """
    seal = _get(row, "seal") if row is not None else None
    if not js_truthy(seal):
        return None
    expected = seal_of(row)
    if not expected:
        return None
    return timing_safe_equal(utf8(expected), utf8(js_string(seal)))


def hash_data_request_subject(email: Any) -> str:
    """``data_requests.email_hash``: ``hex(HMAC-SHA256(seal_key('data-request-subject'),
    String(email).trim().toLowerCase()))``.

    On a deployment without ``LOS_SECRETS_KEY`` Node's ``createHmac(…, null)`` throws; this
    raises :class:`JsTypeError` likewise rather than hashing with another key.
    """
    key = seal_key("data-request-subject")
    if key is None:
        raise JsTypeError('The "key" argument must be of type string or an instance of Buffer. Received null')
    return hmac.new(key, utf8(js_trim(js_string(email)).lower()), hashlib.sha256).hexdigest()
