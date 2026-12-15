"""Emails exactly as the Node backend sends them: ``api/_lib/email.js`` (the messages) and
``api/_lib/emailLayout.js`` (the branded HTML), sent over SMTP with Django's email backend.

    from core.email import send_password_link_email
    send_password_link_email("ada@example.com", name="Ada", url=..., purpose="invite", invited_by="Bo", role_label="Loan officer")

Every ``send_*`` raises on failure, as Node's do; callers decide whether that fails the request.

SMTP settings come from the same environment variables as Node (nodemailer):

* ``EMAIL_HOST``, ``EMAIL_PORT`` (default 587), ``EMAIL_HOST_USER``, ``EMAIL_HOST_PASSWORD``;
* ``EMAIL_USE_SSL=true``: implicit TLS (465); otherwise ``EMAIL_USE_TLS=true``: STARTTLS required
  (Node's ``String(value).toLowerCase() === 'true'``, so ``True`` counts and ``1`` does not);
* the sender is ``DEFAULT_FROM_EMAIL``, or ``EMAIL_HOST_USER``.

When ``settings.EMAIL_BACKEND`` is not Django's SMTP backend (the test runner's locmem), that
backend is used as configured.

The plain text, subject and HTML are byte-identical to Node's. The logo travels inside the
message as a ``cid:brand-logo`` inline image, as nodemailer sends it.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import struct
import threading
import zlib
from pathlib import Path
from typing import Any, Callable, Iterable

from django.conf import settings

log = logging.getLogger("los.email")

__all__ = [
    "code_block",
    "details",
    "escape_html",
    "item_list",
    "notice",
    "paragraph",
    "render_email",
    "send",
    "send_application_update_email",
    "send_draft_reminder_email",
    "send_otp_email",
    "send_password_link_email",
    "send_stage_documents_email",
    "send_staff_notification_email",
]

# ---------------------------------------------------------------------------
# Theme (src/domain/theme.js) and branding (src/domain/branding.js, api/_lib/branding.js)
# ---------------------------------------------------------------------------

DEFAULT_BRAND_NAME = "Loan Origination"
DEFAULT_THEME = {"colour": "#1b4f72", "sidebar": "brand", "radius": "rounded", "font": "inter"}
SIDEBAR_STYLES = ("brand", "neutral")
RADIUS_EMAIL = {"sharp": 3, "rounded": 8, "soft": 14}
FONT_EMAIL = {
    "inter": "Inter,'Helvetica Neue',Helvetica,Arial,sans-serif",
    "manrope": "Manrope,'Helvetica Neue',Helvetica,Arial,sans-serif",
    "plex": "'IBM Plex Sans','Helvetica Neue',Helvetica,Arial,sans-serif",
    "serif": "'Source Serif 4',Georgia,'Times New Roman',serif",
    "system": "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif",
}
_HEX_COLOUR = re.compile(r"#[0-9a-f]{6}\Z", re.I)
PDF_IMAGE_TYPES = ("image/png", "image/jpeg")
BUNDLED_LOGO = Path(settings.BASE_DIR).parent / "frontend" / "src" / "assets" / "Icon.png"
LOCAL_BLOB_URL_PREFIX = "/local-blob/"


def _js_string(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        from .json import js_number

        return js_number(value)
    return str(value)


def _truthy(value: Any) -> bool:
    from .security._js import js_truthy

    return js_truthy(value)


def is_hex_colour(value: Any) -> bool:
    return bool(_HEX_COLOUR.match(_js_string(value) if _truthy(value) else ""))


def normalise_theme(value: Any = None) -> dict:
    """``normaliseTheme``: a saved theme with gaps filled from the defaults."""
    value = value if isinstance(value, dict) else {}
    colour = value.get("colour")
    sidebar, radius, font = value.get("sidebar"), value.get("radius"), value.get("font")
    return {
        "colour": colour.lower() if isinstance(colour, str) and is_hex_colour(colour) else DEFAULT_THEME["colour"],
        "sidebar": sidebar if isinstance(sidebar, str) and sidebar in SIDEBAR_STYLES else DEFAULT_THEME["sidebar"],
        "radius": radius if isinstance(radius, str) and radius in RADIUS_EMAIL else DEFAULT_THEME["radius"],
        "font": font if isinstance(font, str) and font in FONT_EMAIL else DEFAULT_THEME["font"],
    }


def _luminance(hex_colour: str) -> float:
    value = int(hex_colour[1:], 16)
    linear = []
    for channel in ((value >> 16) & 255, (value >> 8) & 255, value & 255):
        c = channel / 255
        linear.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def takes_white_text(hex_colour: str) -> bool:
    return (1.05 / (_luminance(hex_colour) + 0.05)) >= 3


def get_branding() -> dict:
    """``getBranding()``: name, logo (or None), contacts and the normalised theme."""
    from .settings_store import get_setting

    stored = get_setting("branding")
    stored = stored if isinstance(stored, dict) else {}
    rest = {k: v for k, v in stored.items() if k not in ("name", "logo", "address", "phone", "email", "website")}
    name = _js_string(stored.get("name")).strip() if _truthy(stored.get("name")) else ""
    logo = stored.get("logo")
    return {
        "name": name or DEFAULT_BRAND_NAME,
        "logo": logo if isinstance(logo, dict) and _truthy(logo.get("pathname")) else None,
        "address": stored.get("address"),
        "phone": stored.get("phone"),
        "email": stored.get("email"),
        "website": stored.get("website"),
        **normalise_theme(rest),
    }


def brand_name() -> str:
    """``brandName()``: never raises."""
    try:
        return get_branding().get("name") or DEFAULT_BRAND_NAME
    except Exception:  # noqa: BLE001
        return DEFAULT_BRAND_NAME


def _blob_dir() -> Path:
    return Path(getattr(settings, "LOCAL_BLOB_DIR", Path(settings.BASE_DIR).parent / ".local-blob"))


def _blob_pathname(ref: dict) -> str:
    if ref.get("pathname"):
        return ref["pathname"]
    url = _js_string(ref.get("url") or "")
    if url.startswith(LOCAL_BLOB_URL_PREFIX):
        return url[len(LOCAL_BLOB_URL_PREFIX):]
    from urllib.parse import unquote, urlparse

    try:
        parsed = urlparse(url)
        if not parsed.scheme:
            return url
        return unquote(parsed.path[1:])
    except ValueError:
        return url


def _read_blob(ref: dict) -> bytes | None:
    from configuration.blob import read_blob
    found = read_blob(ref)
    return found["data"] if found else None


def get_letterhead_logo(branding: dict) -> dict | None:
    """The logo part of ``getLetterhead()``: the uploaded PNG/JPEG, or the bundled one."""
    logo = branding.get("logo")
    if logo and logo.get("contentType") in PDF_IMAGE_TYPES:
        try:
            data = _read_blob(logo)
        except Exception:  # noqa: BLE001 - readBlob(...).catch(() => null)
            data = None
        return {"bytes": data, "contentType": logo["contentType"]} if data is not None else None
    if not logo:
        try:
            return {"bytes": BUNDLED_LOGO.read_bytes(), "contentType": "image/png"}
        except OSError:
            return None
    return None


# ---------------------------------------------------------------------------
# PNG transparency (api/_lib/imageAlpha.js)
# ---------------------------------------------------------------------------

_PNG_SIGNATURE = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def _read_png(data: bytes):
    if not isinstance(data, (bytes, bytearray)) or len(data) < 33 or data[:8] != _PNG_SIGNATURE:
        return None
    header = None
    transparency = None
    chunks = []
    offset = 8
    while offset + 8 <= len(data):
        length = struct.unpack(">I", data[offset:offset + 4])[0]
        kind = data[offset + 4:offset + 8].decode("latin1")
        chunk = data[offset + 8:offset + 8 + length]
        if kind == "IHDR":
            header = {
                "width": struct.unpack(">I", chunk[0:4])[0],
                "height": struct.unpack(">I", chunk[4:8])[0],
                "depth": chunk[8],
                "colourType": chunk[9],
                "interlace": chunk[12],
            }
        elif kind == "tRNS":
            transparency = chunk
        elif kind == "IDAT":
            chunks.append(chunk)
        elif kind == "IEND":
            break
        offset += 12 + length
    if not header:
        return None
    return {**header, "transparency": transparency, "data": b"".join(chunks)}


def _paeth(left, up, up_left):
    estimate = left + up - up_left
    a, b, c = abs(estimate - left), abs(estimate - up), abs(estimate - up_left)
    return left if a <= b and a <= c else up if b <= c else up_left


def _edge_alphas(png) -> list:
    width, height, channels = png["width"], png["height"], _CHANNELS[png["colourType"]]
    stride = width * channels
    raw = zlib.decompress(png["data"])
    rows = []
    previous = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        filt = raw[start]
        line = bytearray(raw[start + 1:start + 1 + stride])
        line.extend(b"\0" * (stride - len(line)))
        for x in range(stride):
            left = line[x - channels] if x >= channels else 0
            up = previous[x]
            up_left = previous[x - channels] if x >= channels else 0
            add = left if filt == 1 else up if filt == 2 else (left + up) >> 1 if filt == 3 else _paeth(left, up, up_left) if filt == 4 else 0
            line[x] = (line[x] + add) & 255
        rows.append(line)
        previous = line

    def alpha_at(x, y):
        return rows[y][x * channels + channels - 1]

    alphas = []
    for x in range(width):
        alphas += [alpha_at(x, 0), alpha_at(x, height - 1)]
    for y in range(height):
        alphas += [alpha_at(0, y), alpha_at(width - 1, y)]
    return alphas


def has_transparent_background(data: bytes, content_type: str = "image/png") -> bool:
    if content_type != "image/png":
        return False
    try:
        png = _read_png(data)
        if not png or png["interlace"]:
            return bool(png and png["transparency"] is not None)
        if png["colourType"] in (3, 0, 2):
            return png["transparency"] is not None
        if png["depth"] != 8:
            return False
        alphas = _edge_alphas(png)
        see_through = len([alpha for alpha in alphas if alpha < 250])
        return see_through / len(alphas) > 0.05
    except Exception:  # noqa: BLE001 - unreadable is opaque
        return False


# Immutable per logo fingerprint (a property of the bytes), as Node's Map.
_transparency: dict[str, bool] = {}
_transparency_lock = threading.Lock()


def _is_transparent(logo: dict) -> bool:
    key = hashlib.sha1(logo["bytes"]).hexdigest()
    with _transparency_lock:
        if key not in _transparency:
            _transparency[key] = has_transparent_background(logo["bytes"], logo["contentType"])
        return _transparency[key]


# ---------------------------------------------------------------------------
# The layout (api/_lib/emailLayout.js)
# ---------------------------------------------------------------------------

LOGO_CID = "brand-logo"
_HTML_ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}


def escape_html(value: Any) -> str:
    text = "" if value is None else _js_string(value)
    return re.sub(r"[&<>\"']", lambda m: _HTML_ESCAPES[m.group(0)], text)


def _js_round(value: float) -> int:
    return math.floor(value + 0.5)


def _mixed(hex_colour: str, amount: float) -> str:
    value = int(hex_colour[1:], 16)
    toward = 255 if amount >= 0 else 0
    share = abs(amount)
    channels = [_js_round(c + (toward - c) * share) for c in ((value >> 16) & 255, (value >> 8) & 255, value & 255)]
    return "#" + "".join(f"{c:02x}" for c in channels)


def palette_of(theme: dict) -> dict:
    t = normalise_theme(theme)
    colour = t["colour"]
    white = takes_white_text(colour)
    return {
        "colour": colour,
        "radius": RADIUS_EMAIL[t["radius"]],
        "font": FONT_EMAIL[t["font"]],
        "ink": _mixed(colour, -0.25),
        "soft": _mixed(colour, 0.35),
        "page": _mixed(colour, 0.88),
        "panel": _mixed(colour, 0.94),
        "line": _mixed(colour, 0.75),
        "onBrand": _mixed(colour, 0.9) if white else _mixed(colour, -0.7),
        "accent": _mixed(colour, 0.14 if white else -0.12),
    }


Block = Callable[[dict], str]


def paragraph(text: Any, *, muted: bool = False) -> Block:
    return lambda p: f'<p style="margin:0 0 16px;font-size:16px;line-height:1.6;color:{p["soft"] if muted else p["ink"]}">{escape_html(text)}</p>'


def code_block(code: Any, *, expires: str = "Expires in 10 minutes") -> Block:
    def render(p):
        return f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:8px 0 22px">
    <tr><td class="tile" align="center" style="background:{p['panel']};border:1px solid {p['line']};border-radius:{p['radius']}px;padding:24px 16px">
      <div class="code" style="font-family:'SFMono-Regular',Menlo,Consolas,monospace;font-size:36px;font-weight:700;letter-spacing:12px;color:{p['ink']};user-select:all;-webkit-user-select:all">{escape_html(code)}</div>
      <div style="margin-top:10px;font-size:12px;letter-spacing:0.5px;text-transform:uppercase;color:{p['soft']}">{escape_html(expires)}</div>
    </td></tr>
  </table>"""

    return render


def item_list(items: Iterable[dict]) -> Block:
    items = list(items)

    def render(p):
        badge_radius = max(2, _js_round(p["radius"] / 2))
        rows = "".join(
            f"""<tr><td style="padding:14px 18px;{f"border-top:1px solid {p['line']};" if index else ""}">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
            <td style="font-size:15px;color:{p['ink']}"><span style="display:inline-block;width:7px;height:7px;background:{p['colour']};margin-right:12px;vertical-align:middle"></span>{escape_html(item.get('label'))}</td>
            {f'<td align="right" style="white-space:nowrap"><span style="display:inline-block;padding:4px 10px;border-radius:{badge_radius}px;background:{p["colour"]};color:{p["onBrand"]};font-size:11px;font-weight:700;letter-spacing:0.6px;text-transform:uppercase">{escape_html(item.get("badge"))}</span></td>' if item.get('badge') else ""}
          </tr></table>
        </td></tr>"""
            for index, item in enumerate(items)
        )
        return f"""<table role="presentation" class="list" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 22px;background:{p['panel']};border:1px solid {p['line']};border-radius:{p['radius']}px;border-collapse:separate">
    {rows}
  </table>"""

    return render


def details(rows: Iterable) -> Block:
    rows = list(rows)

    def render(p):
        body = "".join(
            f"""<tr>
          <td style="padding:12px 18px;{f"border-top:1px solid {p['line']};" if index else ""}font-size:13px;color:{p['soft']};width:40%">{escape_html(label)}</td>
          <td style="padding:12px 18px;{f"border-top:1px solid {p['line']};" if index else ""}font-size:14px;color:{p['ink']};font-weight:700">{escape_html(value)}</td>
        </tr>"""
            for index, (label, value) in enumerate(rows)
        )
        return f"""<table role="presentation" class="panel" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 22px;background:{p['panel']};border:1px solid {p['line']};border-radius:{p['radius']}px">
    {body}
  </table>"""

    return render


def notice(text: Any, *, tone: str = "info") -> Block:
    def render(p):
        edge = "#d97706" if tone == "warning" else p["colour"]
        return f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 22px">
    <tr><td class="notice" style="background:{p['panel']};border-left:4px solid {edge};padding:14px 16px;font-size:14px;line-height:1.55;color:{p['ink']}">{escape_html(text)}</td></tr>
  </table>"""

    return render


def _button(action: dict, p: dict) -> str:
    url, label = action.get("url"), action.get("label")
    return f"""<table role="presentation" cellpadding="0" cellspacing="0" style="margin:10px 0 6px">
    <tr><td class="button" align="center" bgcolor="{p['colour']}" style="background:{p['colour']};border-radius:{p['radius']}px">
      <a href="{escape_html(url)}" target="_blank" style="display:inline-block;padding:15px 30px;font-family:{p['font']};font-size:15px;font-weight:700;letter-spacing:0.3px;color:{p['onBrand']};text-decoration:none">{escape_html(label)}&nbsp;&nbsp;&rarr;</a>
    </td></tr>
  </table>
  <p class="muted" style="margin:14px 0 0;font-size:12px;line-height:1.5;color:{p['soft']}">Button not working? Copy this link into your browser:<br><a href="{escape_html(url)}" style="color:{p['soft']};text-decoration:underline;word-break:break-all">{escape_html(url)}</a></p>"""


_STYLE = """<style>
  .button:hover { filter: brightness(1.15); }
  a:hover { opacity: 0.85; }
  @media (max-width: 620px) {
    .header { padding: 28px 22px 22px !important; }
    .brand { font-size: 30px !important; }
    .shape { display: none !important; }
    .content { padding: 32px 22px 8px !important; }
    .closing { padding: 26px 22px 8px !important; }
    .footer { padding: 30px 22px 36px !important; }
    .code { font-size: 28px !important; letter-spacing: 8px !important; }
  }
  @media (prefers-color-scheme: dark) {
    .page, .content, .closing, .footer { background: #0b1220 !important; }
    .content p, .content td, .content h1, .closing p, .footer p, .footer td { color: #e2e8f0 !important; }
    .panel, .tile, .list, .notice { background: #111a2e !important; border-color: #24324d !important; }
    .panel td, .list td { border-color: #24324d !important; }
    .code { color: #f8fafc !important; }
    .muted, .muted a, .footer a { color: #94a3b8 !important; }
    .rule { border-color: #24324d !important; }
  }
</style>"""


def render_email(*, title: str, preheader: str = "", eyebrow: str = "", blocks: Iterable = (), action: dict | None = None, footnote: str = "", sign_off: bool = True) -> dict:
    """``renderEmail``: ``{"html": str, "attachments": [{filename, content, contentType, cid}]}``."""
    try:
        branding = get_branding()
    except Exception:  # noqa: BLE001 - getBranding().catch(() => ({}))
        branding = {}
    try:
        logo = get_letterhead_logo(branding) if branding else get_letterhead_logo(get_branding())
    except Exception:  # noqa: BLE001 - getLetterhead().catch(() => null)
        logo = None
    brand = branding.get("name") or "Loan Origination"
    palette = palette_of(branding if branding.get("colour") else DEFAULT_THEME)
    p = palette
    body = "\n".join(block(palette) if callable(block) else block for block in blocks)
    contacts = [c for c in (branding.get("email"), branding.get("phone"), branding.get("website")) if _truthy(c)]
    website_raw = branding.get("website")
    website = None
    if _truthy(website_raw):
        text = _js_string(website_raw)
        website = text if re.match(r"https?://", text, re.I) else f"https://{text}"
    see_through = _is_transparent(logo) if logo else False

    def logo_image(size, radius):
        if not logo:
            return ""
        tile = "" if see_through else f"border-radius:{radius}px;background:#ffffff;padding:{_js_round(size / 12)}px;"
        return f'<img src="cid:{LOGO_CID}" alt="" width="{size}" height="{size}" style="display:block;width:{size}px;height:{size}px;object-fit:contain;{tile}">'

    header_logo = f'<td width="90" style="vertical-align:middle;padding-right:18px">{logo_image(72, 12)}</td>' if logo else ""
    closing = (
        f"""<!-- Signed off like a letter -->
        <tr><td class="closing" style="background:{p['page']};padding:30px 40px 8px">
          <p style="margin:0 0 10px;font-size:16px;color:{p['ink']}">Kind regards,</p>
          <p style="margin:0;font-size:20px;font-weight:700;color:{p['ink']}">The {escape_html(brand)} team</p>
        </td></tr>"""
        if sign_off
        else ""
    )
    footer_logo = f'<td style="padding-right:12px;vertical-align:middle">{logo_image(40, 6)}</td>' if logo else ""
    address = f'<p style="margin:0 0 4px;font-size:13px;color:{p["ink"]}">{escape_html(branding.get("address"))}</p>' if _truthy(branding.get("address")) else ""
    contact_lines = "".join(f'<p style="margin:0 0 4px;font-size:13px;color:{p["ink"]}">{escape_html(c)}</p>' for c in contacts)
    links = ""
    if _truthy(branding.get("email")) or website:
        parts = []
        if _truthy(branding.get("email")):
            parts.append(f'<a href="mailto:{escape_html(branding.get("email"))}" style="color:{p["ink"]};text-decoration:underline">Contact us</a>')
        if website:
            parts.append(f'<a href="{escape_html(website)}" style="color:{p["ink"]};text-decoration:underline">Visit our website</a>')
        links = f'<p style="margin:18px 0 0;font-size:13px;color:{p["ink"]}">{" &nbsp;|&nbsp; ".join(parts)}</p>'
    button = _button(action, palette) if action else ""
    foot = f'<p class="muted" style="margin:22px 0 0;font-size:13px;line-height:1.55;color:{p["soft"]}">{escape_html(footnote)}</p>' if footnote else ""

    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{escape_html(title)}</title>
{_STYLE}
</head>
<body style="margin:0;padding:0;background:{p['page']}">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent">{escape_html(preheader or title)}&#8203;&nbsp;&#8203;&nbsp;&#8203;&nbsp;</div>
  <table role="presentation" class="page" width="100%" cellpadding="0" cellspacing="0" style="background:{p['page']};font-family:{p['font']}">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:640px">

        <!-- Header: the brand colour, logo and name, the subject at its foot -->
        <tr><td class="header" bgcolor="{p['colour']}" style="background:{p['colour']};padding:36px 40px 26px">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
            {header_logo}
            <td style="vertical-align:middle">
              <div class="brand" style="font-size:40px;line-height:1.02;font-weight:800;letter-spacing:-1px;color:{p['onBrand']}">{escape_html(brand)}</div>
            </td>
            <td class="shape" width="70" align="right" style="vertical-align:top">
              <div style="width:56px;height:56px;background:{p['accent']};border-radius:12px;transform:rotate(45deg);margin:4px 6px 0 0"></div>
            </td>
          </tr></table>
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:34px"><tr>
            <td class="shape" style="vertical-align:bottom"><div style="width:120px;height:4px;background:{p['accent']}"></div></td>
            <td align="right" style="vertical-align:bottom;font-size:17px;font-weight:300;letter-spacing:0.2px;color:{p['onBrand']}">{escape_html(eyebrow or title)}</td>
          </tr></table>
        </td></tr>

        <!-- The message -->
        <tr><td class="content" style="background:{p['page']};padding:44px 40px 8px">
          <h1 style="margin:0 0 20px;font-size:22px;line-height:1.3;font-weight:700;color:{p['ink']}">{escape_html(title)}</h1>
          {body}
          {button}
          {foot}
        </td></tr>

        {closing}

        <!-- Footer: the logo and name, then how to reach the lender -->
        <tr><td class="footer" align="center" style="background:{p['page']};padding:36px 40px 44px">
          <table role="presentation" width="75%" cellpadding="0" cellspacing="0"><tr><td class="rule" style="border-top:1px solid {p['line']};font-size:0;line-height:0">&nbsp;</td></tr></table>
          <table role="presentation" cellpadding="0" cellspacing="0" style="margin:30px auto 26px"><tr>
            {footer_logo}
            <td style="vertical-align:middle;font-size:26px;font-weight:800;letter-spacing:-0.6px;color:{p['ink']}">{escape_html(brand)}</td>
          </tr></table>
          <p style="margin:0 0 4px;font-size:14px;font-weight:700;color:{p['ink']}">{escape_html(brand)}</p>
          {address}
          {contact_lines}
          {links}
          <p class="muted" style="margin:16px 0 0;font-size:12px;color:{p['soft']}">This is an automated message about your account. Replies to it may not be read.</p>
        </td></tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""

    attachments = []
    if logo:
        attachments.append(
            {
                "filename": "logo.jpg" if logo["contentType"] == "image/jpeg" else "logo.png",
                "content": logo["bytes"],
                "contentType": logo["contentType"],
                "cid": LOGO_CID,
            }
        )
    return {"html": html, "attachments": attachments}


# ---------------------------------------------------------------------------
# Sending (nodemailer's createTransport with Node's environment)
# ---------------------------------------------------------------------------


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _is_true(value: str) -> bool:
    return str(value).lower() == "true"


def from_email() -> str:
    return _env("DEFAULT_FROM_EMAIL") or _env("EMAIL_HOST_USER")


def _connection():
    from django.core.mail import get_connection

    backend = getattr(settings, "EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
    if backend != "django.core.mail.backends.smtp.EmailBackend":
        return get_connection()
    use_ssl = _is_true(_env("EMAIL_USE_SSL"))
    use_tls = not use_ssl and _is_true(_env("EMAIL_USE_TLS"))
    try:
        port = int(float(_env("EMAIL_PORT") or 587))
    except ValueError:
        port = 587
    return get_connection(
        backend,
        host=_env("EMAIL_HOST") or "localhost",
        port=port,
        username=_env("EMAIL_HOST_USER") or None,
        password=_env("EMAIL_HOST_PASSWORD") or None,
        use_ssl=use_ssl,
        use_tls=use_tls,
        timeout=60,
        fail_silently=False,
    )


def send(*, to: str, subject: str, text: str, attachments: Iterable[dict] = (), **layout) -> None:
    """Node's ``send``: the plain text, the branded HTML and its inline logo. Raises on failure."""
    from email.mime.base import MIMEBase

    from django.core.mail import EmailMultiAlternatives

    rendered = render_email(**{"title": subject, **layout})
    message = EmailMultiAlternatives(subject=subject, body=text, from_email=from_email(), to=[to], connection=_connection())
    message.attach_alternative(rendered["html"], "text/html")
    for attachment in list(attachments):
        message.attach(attachment["filename"], attachment["content"], attachment.get("contentType"))
    inline = rendered["attachments"]
    if inline:
        message.mixed_subtype = "related"
        for item in inline:
            maintype, _, subtype = item["contentType"].partition("/")
            part = MIMEBase(maintype, subtype)
            part.set_payload(item["content"])
            from email import encoders

            encoders.encode_base64(part)
            part.add_header("Content-ID", f"<{item['cid']}>")
            part.add_header("Content-Disposition", "inline", filename=item["filename"])
            message.attach(part)
    message.send(fail_silently=False)


# ---------------------------------------------------------------------------
# The messages (api/_lib/email.js)
# ---------------------------------------------------------------------------

DO_NOT_SHARE = "If you didn’t ask for this code, ignore this email and don’t share the code with anyone. We will never ask you for it by phone."


def send_otp_email(email: str, code: str, *, purpose: str = "resume", agent_name: str = "") -> None:
    if purpose == "start":
        return send(
            to=email,
            subject="Your code to start your loan application",
            text=f"Your code to start your loan application is {code}. It expires in 10 minutes. If you did not start an application, someone may be trying to use your email: do not share this code.",
            preheader=f"{code} is your verification code",
            eyebrow="Verification code",
            title="Confirm it’s you",
            blocks=[paragraph("Enter this code on the application form to confirm this is your email address."), code_block(code), notice(DO_NOT_SHARE, tone="warning")],
        )
    if purpose == "sign":
        return send(
            to=email,
            subject="Your code to sign your loan documents",
            text=f"Your code to sign your loan documents is {code}. It expires in 10 minutes. If you did not ask for it, do not share it with anyone.",
            preheader=f"{code} is your signing code",
            eyebrow="Signing code",
            title="Confirm your signature",
            blocks=[paragraph("Enter this code on the signing page to confirm it’s you signing your loan documents."), code_block(code), notice(DO_NOT_SHARE, tone="warning")],
        )
    if purpose == "offer":
        who = agent_name or "our staff member"
        return send(
            to=email,
            subject="Accept your loan offer",
            text=f"To accept your loan offer with {who}, read them this code: {code}. It expires in 10 minutes. You can also accept it yourself at any time by signing in to your applications.",
            preheader=f"Read {code} to {who} to accept your offer",
            eyebrow="Accepting in person",
            title="Accept your loan offer",
            blocks=[paragraph(f"To accept your loan offer with {who}, read them this code."), code_block(code), paragraph("You can also accept it yourself at any time by signing in to your applications.", muted=True)],
        )
    if purpose == "consent":
        brand = brand_name()
        who = f"{agent_name}, a {brand} agent," if agent_name else f"A {brand} agent"
        return send(
            to=email,
            subject="Confirm your loan application",
            text=f"{who} is completing a loan application with you. If you agree to it being submitted, read this code to them: {code}. It expires in 10 minutes. If you are not applying for a loan, do not share it.",
            preheader="Read this code to your agent to submit your application",
            eyebrow="Your consent",
            title="Confirm your loan application",
            blocks=[
                paragraph(f"{who} is completing a loan application with you. If you agree to it being submitted, read this code to them."),
                code_block(code),
                notice("If you are not applying for a loan, don’t share this code with anyone.", tone="warning"),
            ],
        )
    if purpose == "login":
        return send(
            to=email,
            subject="Your code to sign in to your applications",
            text=f"Your code to sign in to your loan applications is {code}. It expires in 10 minutes. If you did not ask for it, do not share it with anyone.",
            preheader=f"{code} is your sign-in code",
            eyebrow="Sign-in code",
            title="Sign in to your applications",
            blocks=[paragraph("Enter this code to sign in and see your loan applications."), code_block(code), notice(DO_NOT_SHARE, tone="warning")],
        )
    return send(
        to=email,
        subject="Your loan application resume code",
        text=f"Your verification code is {code}. It expires in 10 minutes.",
        preheader=f"{code} is your code to continue your application",
        eyebrow="Verification code",
        title="Continue your application",
        blocks=[paragraph("Enter this code to pick up your loan application where you left off."), code_block(code), notice(DO_NOT_SHARE, tone="warning")],
    )


def send_password_link_email(email: str, *, name: Any, url: str, purpose: str, invited_by: Any = None, role_label: Any = None) -> None:
    """Staff account links: ``invite`` (7 days) or ``reset`` (1 hour)."""
    is_invite = purpose == "invite"
    subject = "You’ve been invited to the loan workspace" if is_invite else "Reset your loan workspace password"
    name_text = _js_string(name) if name is not None else "undefined"
    role_text = _js_string(role_label) if role_label is not None else "undefined"
    intro = (
        f"{_js_string(invited_by) if _truthy(invited_by) else 'An administrator'} has invited you to the loan workspace as {role_text}."
        if is_invite
        else "We received a request to reset your password. If it wasn’t you, you can ignore this email."
    )
    action = "Set your password" if is_invite else "Choose a new password"
    expiry = "This link expires in 7 days." if is_invite else "This link expires in 1 hour."
    send(
        to=email,
        subject=subject,
        text=f"Hello {name_text},\n\n{intro}\n\n{action}: {url}\n\n{expiry}",
        preheader=intro,
        eyebrow="Invitation" if is_invite else "Password reset",
        title=f"Welcome, {name_text}" if is_invite else "Reset your password",
        blocks=[
            paragraph(f"Hello {name_text},"),
            paragraph(intro),
            *([details([["Your role", role_label if _truthy(role_label) else "Staff"]])] if is_invite else []),
        ],
        action={"label": action, "url": url},
        footnote=expiry,
    )


def send_application_update_email(email: str, *, reference: Any, headline: Any, body: Any, url: str) -> None:
    send(
        to=email,
        subject=f"{_js_string(headline)} — application {_js_string(reference)}",
        text=f"{_js_string(body)}\n\nSee your application: {url}\n\nReference: {_js_string(reference)}",
        preheader=body,
        eyebrow="Application update",
        title=headline,
        blocks=[paragraph(body), details([["Reference", reference]])],
        action={"label": "See your application", "url": url},
        footnote="For your security, the details are only shown once you sign in.",
    )


def send_stage_documents_email(email: str, *, reference: Any, documents: list, url: str, attachments: list = ()) -> None:
    """``documents``: [{label, sign}]; ``attachments``: [{filename, content, contentType}]."""
    attachments = list(attachments)
    to_sign = any(document.get("sign") for document in documents)
    subject = f"Documents to sign for {_js_string(reference)}" if to_sign else f"Documents for {_js_string(reference)}"
    lead = (
        "We have attached documents for your loan application. Please read them, then sign online, or print, sign and upload a scan or photo of each one marked to sign."
        if to_sign
        else "We have attached documents for your loan application. Please read them and keep them for your records."
    )
    lines = [f"{_js_string(document.get('label'))}{' (to sign)' if document.get('sign') else ''}" for document in documents]
    action = "Sign your documents" if to_sign else "See your application"
    count = len(documents)
    send(
        to=email,
        subject=subject,
        text=f"{lead}\n\n" + "\n".join(f"- {line}" for line in lines) + f"\n\n{action}: {url}\n\nReference: {_js_string(reference)}",
        preheader=f"{count} {'document' if count == 1 else 'documents'} ready for your signature" if to_sign else "Your loan documents",
        eyebrow="Action needed" if to_sign else "Your documents",
        title="Your documents are ready to sign" if to_sign else "Your loan documents",
        blocks=[
            paragraph(lead),
            item_list([{"label": document.get("label"), "badge": "To sign" if document.get("sign") else "To keep"} for document in documents]),
            details([["Reference", reference], ["Attached", f"{len(attachments)} PDF{'' if len(attachments) == 1 else 's'}"]]),
        ],
        action={"label": action, "url": url},
        footnote="Signing online takes a minute: you draw or type your signature and confirm it with a code we email you.",
        attachments=attachments,
    )


def send_staff_notification_email(email: str, *, name: Any, title: Any, body: Any = None, url: str) -> None:
    """A staff notification: what happened, and a link to it in the workspace."""
    name_text = _js_string(name) if name is not None else "undefined"
    title_text = _js_string(title)
    body_part = f"\n{_js_string(body)}" if _truthy(body) else ""
    send(
        to=email,
        subject=title_text,
        text=f"Hello {name_text},\n\n{title_text}{body_part}\n\nOpen: {url}\n\nYou can turn these emails off from your profile in the workspace.",
        preheader=body if _truthy(body) else title,
        eyebrow="Workspace notification",
        title=title_text,
        blocks=[paragraph(f"Hello {name_text},"), *([paragraph(body)] if _truthy(body) else [])],
        action={"label": "Open in the workspace", "url": url},
        footnote="You can turn these emails off from your profile in the workspace.",
    )


def send_draft_reminder_email(email: str, *, name: Any, product: Any, url: str, staff_name: Any = None) -> None:
    greeting = f"Hello {_js_string(name)}," if _truthy(name) else "Hello,"
    brand = brand_name()
    lead = f"You started a {_js_string(product)} application with {brand} and haven’t finished it yet. Everything you entered is saved."
    how = "Open the link, choose “Resume an application”, and we’ll email you a code to pick up where you left off."
    from_line = f"\n\n{_js_string(staff_name)} from the {brand} team is happy to help if you have questions." if _truthy(staff_name) else ""
    send(
        to=email,
        subject="Finish your loan application",
        text=f"{greeting}\n\n{lead}\n\n{how}\n\n{url}{from_line}\n\nUnfinished applications are deleted after 7 days without changes.",
        preheader="Everything you entered is saved. Pick up where you left off.",
        eyebrow="Almost there",
        title="Finish your loan application",
        blocks=[
            paragraph(greeting),
            paragraph(lead),
            item_list([{"label": "Open the link below"}, {"label": "Choose “Resume an application”"}, {"label": "Enter the code we email you"}]),
            *([notice(f"{_js_string(staff_name)} from the {brand} team is happy to help if you have questions.")] if _truthy(staff_name) else []),
        ],
        action={"label": "Finish my application", "url": url},
        footnote="Unfinished applications are deleted after 7 days without changes.",
    )
