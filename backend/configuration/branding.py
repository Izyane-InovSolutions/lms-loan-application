"""The brand: a port of ``api/_lib/branding.js`` and the theme normaliser of ``src/config/theme.js``.

    get_branding()      the saved brand with the defaults filling any gap
    public_branding()   what GET /branding answers
    brand_name()        the name for emails, texts and documents (never raises)
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from core.security._js import js_string, js_trim, js_truthy
from core.settings_store import get_setting

DEFAULT_BRAND_NAME = "Loan Origination"
BRAND_NAME_MAX = 60
LOGO_TYPES = ["image/png", "image/jpeg", "image/webp"]
LOGO_MAX_BYTES = 1024 * 1024

DEFAULT_THEME = {"colour": "#1b4f72", "sidebar": "brand", "radius": "rounded", "font": "inter"}
SIDEBAR_STYLES = ("brand", "neutral")
RADIUS_OPTIONS = ("sharp", "rounded", "soft")
FONT_OPTIONS = ("inter", "manrope", "plex", "serif", "system")
# `OPTIONS[value]` in JS also finds what every object inherits (truthy), so these pass too.
_OBJECT_PROTOTYPE = (
    "constructor", "__proto__", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toLocaleString",
    "toString", "valueOf", "__defineGetter__", "__defineSetter__", "__lookupGetter__", "__lookupSetter__",
)
_HEX = re.compile(r"#[0-9a-f]{6}", re.I)
_UNDEFINED = object()
_BRAND_FIELDS = ("name", "logo", "address", "phone", "email", "website")


def is_hex_colour(value: Any) -> bool:
    """``/^#[0-9a-f]{6}$/i.test(String(value || ''))``."""
    return bool(_HEX.fullmatch(js_string(value) if js_truthy(value) else ""))


def _known(options, value) -> bool:
    if value is _UNDEFINED:
        return False
    key = js_string(value)
    return key in options or key in _OBJECT_PROTOTYPE


def normalise_theme(value: Any = None) -> dict:
    """A saved theme with every gap filled from the defaults, and unknown values dropped."""
    value = value if isinstance(value, dict) else {}
    colour = value.get("colour", _UNDEFINED)
    sidebar = value.get("sidebar", _UNDEFINED)
    radius = value.get("radius", _UNDEFINED)
    font = value.get("font", _UNDEFINED)
    if is_hex_colour(None if colour is _UNDEFINED else colour):
        if not isinstance(colour, str):
            raise TypeError("value.colour.toLowerCase is not a function")
        colour = colour.lower()
    else:
        colour = DEFAULT_THEME["colour"]
    return {
        "colour": colour,
        "sidebar": sidebar if _known(SIDEBAR_STYLES, sidebar) else DEFAULT_THEME["sidebar"],
        "radius": radius if _known(RADIUS_OPTIONS, radius) else DEFAULT_THEME["radius"],
        "font": font if _known(FONT_OPTIONS, font) else DEFAULT_THEME["font"],
    }


def _rest(value: dict) -> dict:
    return {key: item for key, item in value.items() if key not in _BRAND_FIELDS}


def get_branding() -> dict:
    """``{name, logo, address, phone, email, website, colour, sidebar, radius, font}``. Keys the
    setting lacks (only if stored as such) are left out, as JS leaves them undefined."""
    saved = get_setting("branding")
    name = saved.get("name")
    logo = saved.get("logo")
    result = {
        "name": js_trim(js_string(name if js_truthy(name) else "")) or DEFAULT_BRAND_NAME,
        "logo": logo if isinstance(logo, dict) and js_truthy(logo.get("pathname")) else None,
    }
    for field in ("address", "phone", "email", "website"):
        if field in saved:
            result[field] = saved[field]
    result.update(normalise_theme(_rest(saved)))
    return result


def logo_url(logo) -> str | None:
    """Where the browser loads a custom logo; the version changes with each upload."""
    if not logo:
        return None
    version = logo.get("version", _UNDEFINED)
    text = "undefined" if version is _UNDEFINED else js_string(version)
    return f"/api/v1/branding/logo?v={quote(text, safe="-_.!~*'()")}"


def public_branding() -> dict:
    """What the public site needs: name, custom logo address (null: the bundled one), the
    letterhead contacts, and the theme."""
    branding = get_branding()
    contact = {field: branding.get(field) if js_truthy(branding.get(field)) else "" for field in ("address", "phone", "email", "website")}
    return {"name": branding["name"], "logoUrl": logo_url(branding["logo"]), "contact": contact, "theme": normalise_theme(_rest(branding))}


def brand_name() -> str:
    """The brand name for emails, texts and documents. Never raises."""
    try:
        return get_branding()["name"] or DEFAULT_BRAND_NAME
    except Exception:  # noqa: BLE001 - Node: getBranding().catch(() => null)
        return DEFAULT_BRAND_NAME
