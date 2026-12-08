"""Branding (api/_handlers/branding.js) and the legal endpoints of api/_handlers/settings.js.

Two route lists, registered at Node's places in ``settings.LOS_V1_ROUTES``:
``LEGAL_ROUTES`` with the settings routes, ``BRANDING_ROUTES`` at branding's place.
"""

from __future__ import annotations

import logging
import time

from django.http import HttpResponse
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema

from core.audit import record_audit
from core.http import body, fail
from core.rbac import require_user
from core.security._js import js_string, js_trim, js_truthy
from core.settings_store import get_setting, set_setting

from . import schema as s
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


@extend_schema(
    operation_id="legalGetPublished",
    tags=LEGAL_TAGS,
    summary="The published terms or privacy notice (public)",
    description="Latest `published` row of the kind. Version 1 (the placeholder) is created by the "
    "database migration, so this read never writes (keep-or-fix #3).",
    auth=[],
    parameters=[s.KIND],
    responses={
        200: OpenApiResponse(s.SettingsLegalPublicSerializer, description="The published document."),
        404: s.error("`not_found` ('Unknown document.')"),
        500: s.SERVER_ERROR,
    },
)
def published_legal(request, kind):
    """Public: the published text applicants read before submitting."""
    _assert_kind(kind)
    document = get_published_legal(kind)
    return {key: document[key] for key in ("kind", "version", "title", "body", "publishedAt")}


@extend_schema(
    operation_id="legalGetAdmin",
    tags=LEGAL_TAGS,
    summary="Published version, draft and history of a legal document",
    parameters=[s.KIND],
    responses={
        200: OpenApiResponse(s.SettingsLegalAdminResponseSerializer, description="Editor view."),
        401: s.UNAUTHENTICATED,
        403: s.error("`two_factor_setup_required`, `forbidden`"),
        404: s.error("`not_found` ('Unknown document.') - checked AFTER auth."),
        500: s.SERVER_ERROR,
    },
)
def legal_for_admin(request, kind):
    require_user(request, permission=SETTINGS_MANAGE)
    _assert_kind(kind)
    published = get_published_legal(kind)
    return {"published": published, "draft": get_draft_legal(kind), "history": legal_history(kind), "placeholder": is_placeholder(published)}


@extend_schema(
    operation_id="legalSaveDraft",
    tags=LEGAL_TAGS,
    summary="Save (create or replace) the draft of a legal document",
    parameters=[s.KIND],
    request=s.SettingsLegalDraftRequestSerializer,
    responses={
        200: OpenApiResponse(s.LegalDraftResponseSerializer, description="The saved draft row."),
        400: s.error("`invalid_input` ('Give the document a title and its full text.')"),
        401: s.UNAUTHENTICATED,
        403: s.error("`cross_origin`, `two_factor_setup_required`, `forbidden`"),
        404: s.error("`not_found` ('Unknown document.')"),
        500: s.SERVER_ERROR,
    },
)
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


@extend_schema(
    operation_id="legalDiscardDraft",
    tags=LEGAL_TAGS,
    summary="Discard the draft of a legal document",
    description="Always succeeds (and audits) even when there is no draft.",
    parameters=[s.KIND],
    request=None,
    responses={
        200: OpenApiResponse(s.OK, description="`{ok:true}`"),
        401: s.UNAUTHENTICATED,
        403: s.error("`cross_origin`, `two_factor_setup_required`, `forbidden`"),
        404: s.error("`not_found` ('Unknown document.')"),
        500: s.SERVER_ERROR,
    },
)
def discard_legal(request, kind):
    actor = require_user(request, permission=SETTINGS_MANAGE)
    _assert_kind(kind)
    discard_legal_draft(kind)
    record_audit(request=request, actor=actor, action="legal.draft_discarded", entity_type="legal", entity_id=kind)
    return {"ok": True}


@extend_schema(
    operation_id="legalPublish",
    tags=LEGAL_TAGS,
    summary="Publish the draft as the next version",
    description="In one transaction: the current published row becomes `archived`, the draft becomes "
    "`published` with version = max(version)+1, publishedBy = actor, publishedAt = now. No request body is read.",
    parameters=[s.KIND],
    request=None,
    responses={
        200: OpenApiResponse(s.LegalPublishResponseSerializer, description="The new published row."),
        400: s.error("`no_draft` ('Save a draft before publishing.')"),
        401: s.UNAUTHENTICATED,
        403: s.error("`cross_origin`, `two_factor_setup_required`, `forbidden`"),
        404: s.error("`not_found` ('Unknown document.')"),
        500: s.SERVER_ERROR,
    },
)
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


@extend_schema(
    operation_id="brandingGetPublic",
    tags=BRANDING_TAGS,
    summary="The public brand - name, logo address, letterhead contacts and theme",
    description="Public. `name` falls back to \"Loan Origination\" when blank; `logo` counts only when it has "
    "a pathname; the theme is normalised (unknown values -> defaults, colour lower-cased). "
    "`Cache-Control: no-store`, no ETag (the version/ETag fix comes at cut-over).",
    auth=[],
    responses={200: OpenApiResponse(s.BrandingPublicSerializer, description="Public branding."), 500: s.SERVER_ERROR},
)
def get_public(request):
    """Public: the name and logo address every page shows."""
    return public_branding()


@extend_schema(
    operation_id="brandingGetCustomerOptions",
    tags=BRANDING_TAGS,
    summary="What applicants are offered (public)",
    description="Public. The `customerOptions` setting merged over the defaults (all true). Extra stored keys pass through.",
    auth=[],
    responses={200: OpenApiResponse(s.SettingsCustomerOptionsSerializer, description="Customer options."), 500: s.SERVER_ERROR},
)
def get_customer_options(request):
    """Public: what applicants are offered, as set by admins (Settings → Workflow)."""
    return get_setting("customerOptions")


@extend_schema(
    operation_id="brandingGetLogo",
    tags=BRANDING_TAGS,
    summary="The custom logo file (public)",
    description="Public. The stored logo bytes. 404 when no custom logo is set (the page uses the bundled one) "
    "or the file is gone from storage. " + LOGO_HEADERS_NOTE,
    auth=[],
    parameters=[
        OpenApiParameter("v", str, OpenApiParameter.QUERY, required=False,
                         description="The logo version (logo.version). Only an exact match gets the immutable 1-year cache."),
    ],
    responses={
        (200, "image/png"): OpenApiResponse(s.LOGO_IMAGE, description="The image bytes."),
        (200, "image/jpeg"): OpenApiResponse(s.LOGO_IMAGE, description="The image bytes."),
        (200, "image/webp"): OpenApiResponse(s.LOGO_IMAGE, description="The image bytes."),
        404: s.error("`not_found`: 'No custom logo is set.' or 'The logo is no longer in storage.'"),
        500: s.SERVER_ERROR,
    },
)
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


@extend_schema(
    operation_id="brandingUploadLogo",
    tags=BRANDING_TAGS,
    summary="Upload a new logo",
    description="multipart/form-data with one `file` (max 4.5 MB, one file). The type is sniffed from the bytes "
    "(never the browser's claim) and must be PNG, JPEG or WebP; size <= 1 MiB. Optional ClamAV scan "
    "(CLAMAV_HOST). Stored at `branding/logo-<version>.<png|jpg|webp>`, version = upload time in base-36 ms. "
    "The previous logo file is deleted afterwards (a failure is only logged).",
    request=s.LOGO_UPLOAD_REQUEST,
    responses={
        200: OpenApiResponse(s.BrandingLogoChangeResponseSerializer, description="The public branding after the change."),
        400: s.error("`bad_upload`, `invalid_input` ('Choose a file to upload.'), `unsupported_type`, `infected`"),
        401: s.UNAUTHENTICATED,
        403: s.error("`cross_origin`, `two_factor_setup_required`, `forbidden`"),
        413: s.error("`file_too_large`: > 4.5 MB ('...4 MB or less.') or > 1 MiB ('Upload a logo of 1 MB or less.')"),
        500: s.SERVER_ERROR,
        503: s.error("`scan_unavailable` (CLAMAV_REQUIRED=true and the scanner is unreachable)"),
    },
)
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


@extend_schema(
    operation_id="brandingRemoveLogo",
    tags=BRANDING_TAGS,
    summary="Back to the bundled logo",
    description="No-op (and no audit) when no custom logo is set; still returns the branding.",
    request=None,
    responses={
        200: OpenApiResponse(s.BrandingLogoChangeResponseSerializer, description="The public branding after the change."),
        401: s.UNAUTHENTICATED,
        403: s.error("`cross_origin`, `two_factor_setup_required`, `forbidden`"),
        500: s.SERVER_ERROR,
    },
)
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
