"""Branding (api/_handlers/branding.js) and the legal endpoints of api/_handlers/settings.js.

Two route lists, registered at Node's places in ``settings.LOS_V1_ROUTES``:
``LEGAL_ROUTES`` with the settings routes, ``BRANDING_ROUTES`` at branding's place.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time

from django.http import HttpResponse

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.json import json_response
from core.rbac import require_user
from core.security._js import js_string, js_trim, js_truthy
from core.settings_store import get_setting, set_setting

from .blob import delete_blobs, put_blob, read_blob
from .branding import LOGO_MAX_BYTES, LOGO_TYPES, get_branding, public_branding
from .legal import (
    LEGAL_KINDS,
    discard_legal_draft,
    get_draft_legal,
    get_published_legal,
    is_placeholder,
    legal_history,
    publish_legal_draft,
    save_legal_draft,
)
from .upload import read_single_upload

log = logging.getLogger(__name__)

SETTINGS_MANAGE = "settings.manage"
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}

# ---------------------------------------------------------------------------
# JS string helpers (lengths and slices count UTF-16 code units, as in Node)
# ---------------------------------------------------------------------------


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _utf16_slice(text: str, end: int) -> str:
    if _utf16_length(text) <= end:
        return text
    units = text.encode("utf-16-le")[: end * 2]
    # A surrogate pair cut in half leaves a lone surrogate, which Postgres stores as U+FFFD.
    return units.decode("utf-16-le", errors="replace")


def _member(value, key):
    """``value?.[key]`` on a parsed JSON body (undefined → None)."""
    return value.get(key) if isinstance(value, dict) else None


def text(value, max_length=500) -> str:
    """http.js ``text``: ``String(value ?? '').trim().slice(0, max)``."""
    return _utf16_slice(js_trim(js_string("" if value is None else value)), max_length)


def _base36(number: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while True:
        number, rest = divmod(number, 36)
        out = digits[rest] + out
        if not number:
            return out


# ---------------------------------------------------------------------------
# Terms and privacy notice
# ---------------------------------------------------------------------------

LEGAL_TAGS = ["Legal"]


def _assert_kind(kind) -> None:
    if kind not in LEGAL_KINDS:
        fail(404, "Unknown document.", "not_found")


@documented("GET", "/api/v1/legal/{kind}")
def published_legal(request, kind):
    """Public: the published text applicants read before submitting."""
    _assert_kind(kind)
    document = get_published_legal(kind)
    return {key: document[key] for key in ("kind", "version", "title", "body", "publishedAt")}


@documented("GET", "/api/v1/admin/legal/{kind}")
def legal_for_admin(request, kind):
    require_user(request, permission=SETTINGS_MANAGE)
    _assert_kind(kind)
    published = get_published_legal(kind)
    return {"published": published, "draft": get_draft_legal(kind), "history": legal_history(kind), "placeholder": is_placeholder(published)}


@documented("PUT", "/api/v1/admin/legal/{kind}/draft")
def save_legal(request, kind):
    actor = require_user(request, permission=SETTINGS_MANAGE)
    _assert_kind(kind)
    data = body(request)
    title = text(_member(data, "title"), 200)
    raw_body = _member(data, "body")
    content = _utf16_slice(js_trim(js_string(raw_body if js_truthy(raw_body) else "")), 50000)
    if _utf16_length(title) < 3 or _utf16_length(content) < 20:
        fail(400, "Give the document a title and its full text.", "invalid_input")
    draft = save_legal_draft(kind, title, content)
    record_audit(request=request, actor=actor, action="legal.draft_saved", entity_type="legal", entity_id=kind)
    return {"draft": draft}


@documented("DELETE", "/api/v1/admin/legal/{kind}/draft")
def discard_legal(request, kind):
    actor = require_user(request, permission=SETTINGS_MANAGE)
    _assert_kind(kind)
    discard_legal_draft(kind)
    record_audit(request=request, actor=actor, action="legal.draft_discarded", entity_type="legal", entity_id=kind)
    return {"ok": True}


@documented("POST", "/api/v1/admin/legal/{kind}/publish")
def publish_legal(request, kind):
    actor = require_user(request, permission=SETTINGS_MANAGE)
    _assert_kind(kind)
    published = publish_legal_draft(kind, actor)
    if not published:
        fail(400, "Save a draft before publishing.", "no_draft")
    record_audit(request=request, actor=actor, action="legal.published", entity_type="legal", entity_id=kind, detail={"version": published["version"]})
    return {"published": published}


# ---------------------------------------------------------------------------
# Branding
# ---------------------------------------------------------------------------

BRANDING_TAGS = ["Branding"]
LOGO_HEADERS_NOTE = (
    "Headers: Content-Type (the logo's stored type), Content-Length, Cache-Control "
    "`public, max-age=31536000, immutable` when `v` equals the logo's version exactly, otherwise "
    "`public, max-age=300`; Content-Security-Policy `default-src 'none'`; X-Content-Type-Options nosniff. "
    "Error responses keep `Cache-Control: no-store`."
)


def branding_version(body: dict) -> str:
    """A short fingerprint of what GET /branding shows: it changes whenever any of it does."""
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def etag_matches(header: str | None, etag: str) -> bool:
    """If-None-Match against our ETag (weak comparison, a list, or `*`; RFC 9110 13.1.2)."""
    if not header:
        return False
    tags = [tag.strip() for tag in header.split(",")]
    return "*" in tags or any(tag.removeprefix("W/") == etag for tag in tags)


@documented("GET", "/api/v1/branding")
def get_public(request):
    """Public: the name and logo address every page shows.

    Approved fix #17 (stale branding): the body carries a content `version`, the response an
    ETag of it and `Cache-Control: no-cache`, and a matching If-None-Match gets 304, so browsers
    always revalidate and a theme or name change reaches every visitor on their next page load."""
    body = public_branding()
    version = branding_version(body)
    headers = {"ETag": f'"{version}"', "Cache-Control": "no-cache"}
    if etag_matches(request.META.get("HTTP_IF_NONE_MATCH"), headers["ETag"]):
        response = HttpResponse(status=304)
        for name, value in headers.items():
            response[name] = value
        return response
    return json_response({**body, "version": version}, headers=headers)


@documented("GET", "/api/v1/customer-options")
def get_customer_options(request):
    """Public: what applicants are offered, as set by admins (Settings → Workflow)."""
    return get_setting("customerOptions")


@documented("GET", "/api/v1/branding/logo")
def get_logo(request):
    """Public: the custom logo itself. 404 when none is set, and the page uses the bundled one."""
    logo = get_branding()["logo"]
    if not logo:
        fail(404, "No custom logo is set.", "not_found")
    stored = read_blob(logo)
    if not stored:
        fail(404, "The logo is no longer in storage.", "not_found")
    response = HttpResponse(stored["data"], status=200)
    response["Content-Type"] = logo.get("contentType")
    response["Content-Length"] = str(len(stored["data"]))
    # The address carries the upload's version, so a matching request can be cached for good.
    version = logo.get("version")
    immutable = isinstance(version, str) and request.search_params.get("v") == version
    response["Cache-Control"] = "public, max-age=31536000, immutable" if immutable else "public, max-age=300"
    response["Content-Security-Policy"] = "default-src 'none'"
    return response


@documented("POST", "/api/v1/admin/branding/logo")
def upload_logo(request):
    actor = require_user(request, permission=SETTINGS_MANAGE)
    file = read_single_upload(request)["file"]
    if file["contentType"] not in LOGO_TYPES:
        fail(400, "Upload the logo as a PNG, JPG or WebP image.", "unsupported_type")
    if len(file["data"]) > LOGO_MAX_BYTES:
        fail(413, "That image is too large. Upload a logo of 1 MB or less.", "file_too_large")

    previous = get_setting("branding").get("logo")
    version = _base36(int(time.time() * 1000))
    stored = put_blob(f"branding/logo-{version}.{EXTENSIONS[file['contentType']]}", file["data"], content_type=file["contentType"])
    logo = {
        "pathname": stored["pathname"],
        "url": stored["url"],
        "contentType": file["contentType"],
        "size": len(file["data"]),
        "filename": _utf16_slice(file["filename"], 200),
        "version": version,
    }
    set_setting("branding", {"logo": logo}, actor)
    _delete_previous(previous)
    record_audit(request=request, actor=actor, action="settings.logo_updated", entity_type="setting", entity_id="branding",
                 detail={"filename": logo["filename"], "size": logo["size"]})
    return {"branding": public_branding()}


def _delete_previous(previous) -> None:
    if isinstance(previous, dict) and js_truthy(previous.get("pathname")):
        try:
            delete_blobs([previous])
        except Exception as error:  # noqa: BLE001 - Node: .catch(console.warn)
            log.warning("[branding] old logo not removed: %s", error)


@documented("DELETE", "/api/v1/admin/branding/logo")
def remove_logo(request):
    """Back to the bundled logo."""
    actor = require_user(request, permission=SETTINGS_MANAGE)
    previous = get_setting("branding").get("logo")
    if js_truthy(previous):
        set_setting("branding", {"logo": None}, actor)
        _delete_previous(previous)
        record_audit(request=request, actor=actor, action="settings.logo_removed", entity_type="setting", entity_id="branding")
    return {"branding": public_branding()}


# Part of Node's settingsRoutes (api/_handlers/settings.js), in its order.
LEGAL_ROUTES = [
    ("GET", "/legal/:kind", published_legal),
    ("GET", "/admin/legal/:kind", legal_for_admin),
    ("PUT", "/admin/legal/:kind/draft", save_legal),
    ("DELETE", "/admin/legal/:kind/draft", discard_legal),
    ("POST", "/admin/legal/:kind/publish", publish_legal),
]

# Node's brandingRoutes (api/_handlers/branding.js).
BRANDING_ROUTES = [
    ("GET", "/branding", get_public),
    ("GET", "/customer-options", get_customer_options),
    ("GET", "/branding/logo", get_logo),
    ("POST", "/admin/branding/logo", upload_logo),
    ("DELETE", "/admin/branding/logo", remove_logo),
]
