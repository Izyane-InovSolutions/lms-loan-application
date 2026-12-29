"""The brand for emails (api/_lib/branding.js getBranding, brandName, getLetterhead's logo)."""

from __future__ import annotations

import functools
import hashlib
import logging
from pathlib import Path
from typing import Any

from django.conf import settings

from core.settings_store import get_setting

from .image_alpha import has_transparent_background
from .theme import DEFAULT_BRAND_NAME, normalise_theme

log = logging.getLogger("los.branding")

BUNDLED_LOGO = Path(__file__).resolve().parent / "assets" / "Icon.png"
PDF_IMAGE_TYPES = ("image/png", "image/jpeg")
LOCAL_BLOB_URL_PREFIX = "/local-blob/"


def get_branding() -> dict:
    stored = dict(get_setting("branding") or {})
    name = stored.pop("name", None)
    logo = stored.pop("logo", None)
    picked = {key: stored.pop(key, None) for key in ("address", "phone", "email", "website")}
    from core.security._js import js_string, js_trim, js_truthy

    clean_name = js_trim(js_string(name) if js_truthy(name) else "") or DEFAULT_BRAND_NAME
    has_logo = isinstance(logo, dict) and js_truthy(logo.get("pathname"))
    return {"name": clean_name, "logo": logo if has_logo else None, **picked, **normalise_theme(stored)}


def brand_name() -> str:
    """Never raises: the default name if the settings can't be read."""
    try:
        return get_branding()["name"] or DEFAULT_BRAND_NAME
    except Exception:  # noqa: BLE001 - Node: getBranding().catch(() => null)
        return DEFAULT_BRAND_NAME


def _blob_pathname(ref: dict) -> str:
    url = str(ref.get("url") or "")
    if ref.get("pathname"):
        return str(ref["pathname"])
    if url.startswith(LOCAL_BLOB_URL_PREFIX):
        return url[len(LOCAL_BLOB_URL_PREFIX):]
    return url


def _read_blob(ref: dict) -> bytes | None:
    """The stored file's bytes, or None when it is gone."""
    from configuration.blob import read_blob
    found = read_blob(ref)
    return found["data"] if found else None


@functools.lru_cache(maxsize=1)
def _bundled_logo() -> bytes | None:
    try:
        return BUNDLED_LOGO.read_bytes()
    except OSError:
        return None


def letterhead_logo(branding: dict) -> dict | None:
    """getLetterhead().logo: `{bytes, contentType}` of the uploaded logo, or the bundled one."""
    logo = branding.get("logo")
    if logo and logo.get("contentType") in PDF_IMAGE_TYPES:
        try:
            data = _read_blob(logo)
        except Exception:  # noqa: BLE001 - readBlob(...).catch(() => null)
            data = None
        return {"bytes": data, "contentType": logo["contentType"]} if data else None
    if not logo:
        data = _bundled_logo()
        return {"bytes": data, "contentType": "image/png"} if data else None
    return None


@functools.lru_cache(maxsize=32)
def _transparent(fingerprint: str, data: bytes, content_type: str) -> bool:
    return has_transparent_background(data, content_type)


def is_transparent(logo: dict) -> bool:
    """Worked out once per logo (by its SHA-1), as emailLayout.js does."""
    data: Any = logo["bytes"]
    return _transparent(hashlib.sha1(data).hexdigest(), data, logo["contentType"])
