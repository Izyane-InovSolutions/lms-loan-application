"""The one look every email shares: a port of api/_lib/emailLayout.js, byte for byte.

A block is HTML, or a function of the palette that returns HTML. `render_email` returns
`{"html", "attachments"}`; the attachment is the inline logo (`cid:brand-logo`).
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable

from core.security._js import js_string

from .branding import get_branding, is_transparent, letterhead_logo
from .theme import DEFAULT_THEME, FONT_OPTIONS, RADIUS_OPTIONS, js_round, mixed, normalise_theme, takes_white_text

log = logging.getLogger("los.email")

LOGO_CID = "brand-logo"
_HTML_ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}
_HTML_SPECIAL = re.compile(r"[&<>\"']")


def escape_html(value: Any) -> str:
    text = "" if value is None else js_string(value)
    return _HTML_SPECIAL.sub(lambda m: _HTML_ESCAPES[m.group(0)], text)


def palette_of(theme: dict) -> dict:
    normal = normalise_theme(theme)
    colour = normal["colour"]
    white = takes_white_text(colour)
    return {
        "colour": colour,
        "radius": RADIUS_OPTIONS[normal["radius"]]["email"],
        "font": FONT_OPTIONS[normal["font"]]["email"],
        "ink": mixed(colour, -0.25),
        "soft": mixed(colour, 0.35),
        "page": mixed(colour, 0.88),
        "panel": mixed(colour, 0.94),
        "line": mixed(colour, 0.75),
        "onBrand": mixed(colour, 0.9) if white else mixed(colour, -0.7),
        "accent": mixed(colour, 0.14 if white else -0.12),
    }


# ---------------------------------------------------------------------------
# Pieces a message is made of
# ---------------------------------------------------------------------------

Block = Callable[[dict], str]


def paragraph(text: str, *, muted: bool = False) -> Block:
    return lambda p: f'<p style="margin:0 0 16px;font-size:16px;line-height:1.6;color:{p["soft"] if muted else p["ink"]}">{escape_html(text)}</p>'


def code_block(code: str, *, expires: str = "Expires in 10 minutes") -> Block:
    return lambda p: f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:8px 0 22px">
    <tr><td class="tile" align="center" style="background:{p["panel"]};border:1px solid {p["line"]};border-radius:{p["radius"]}px;padding:24px 16px">
      <div class="code" style="font-family:'SFMono-Regular',Menlo,Consolas,monospace;font-size:36px;font-weight:700;letter-spacing:12px;color:{p["ink"]};user-select:all;-webkit-user-select:all">{escape_html(code)}</div>
      <div style="margin-top:10px;font-size:12px;letter-spacing:0.5px;text-transform:uppercase;color:{p["soft"]}">{escape_html(expires)}</div>
    </td></tr>
  </table>"""


def item_list(items: list[dict]) -> Block:
    def render(p: dict) -> str:
        rows = []
        for index, item in enumerate(items):
            border = f"border-top:1px solid {p['line']};" if index else ""
            badge = (
                f'<td align="right" style="white-space:nowrap"><span style="display:inline-block;padding:4px 10px;border-radius:{max(2, js_round(p["radius"] / 2))}px;background:{p["colour"]};color:{p["onBrand"]};font-size:11px;font-weight:700;letter-spacing:0.6px;text-transform:uppercase">{escape_html(item.get("badge"))}</span></td>'
                if item.get("badge")
                else ""
            )
            rows.append(
                f"""<tr><td style="padding:14px 18px;{border}">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
            <td style="font-size:15px;color:{p["ink"]}"><span style="display:inline-block;width:7px;height:7px;background:{p["colour"]};margin-right:12px;vertical-align:middle"></span>{escape_html(item.get("label"))}</td>
            {badge}
          </tr></table>
        </td></tr>"""
            )
        return f"""<table role="presentation" class="list" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 22px;background:{p["panel"]};border:1px solid {p["line"]};border-radius:{p["radius"]}px;border-collapse:separate">
    {"".join(rows)}
  </table>"""

    return render


def details(rows: list) -> Block:
    def render(p: dict) -> str:
        cells = []
        for index, (label, value) in enumerate(rows):
            border = f"border-top:1px solid {p['line']};" if index else ""
            cells.append(
                f"""<tr>
          <td style="padding:12px 18px;{border}font-size:13px;color:{p["soft"]};width:40%">{escape_html(label)}</td>
          <td style="padding:12px 18px;{border}font-size:14px;color:{p["ink"]};font-weight:700">{escape_html(value)}</td>
        </tr>"""
            )
        return f"""<table role="presentation" class="panel" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 22px;background:{p["panel"]};border:1px solid {p["line"]};border-radius:{p["radius"]}px">
    {"".join(cells)}
  </table>"""

    return render


def notice(text: str, *, tone: str = "info") -> Block:
    def render(p: dict) -> str:
        edge = "#d97706" if tone == "warning" else p["colour"]
        return f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 22px">
    <tr><td class="notice" style="background:{p["panel"]};border-left:4px solid {edge};padding:14px 16px;font-size:14px;line-height:1.55;color:{p["ink"]}">{escape_html(text)}</td></tr>
  </table>"""

    return render


def _button(action: dict, p: dict) -> str:
    url = escape_html(action["url"])
    return f"""<table role="presentation" cellpadding="0" cellspacing="0" style="margin:10px 0 6px">
    <tr><td class="button" align="center" bgcolor="{p["colour"]}" style="background:{p["colour"]};border-radius:{p["radius"]}px">
      <a href="{url}" target="_blank" style="display:inline-block;padding:15px 30px;font-family:{p["font"]};font-size:15px;font-weight:700;letter-spacing:0.3px;color:{p["onBrand"]};text-decoration:none">{escape_html(action["label"])}&nbsp;&nbsp;&rarr;</a>
    </td></tr>
  </table>
  <p class="muted" style="margin:14px 0 0;font-size:12px;line-height:1.5;color:{p["soft"]}">Button not working? Copy this link into your browser:<br><a href="{url}" style="color:{p["soft"]};text-decoration:underline;word-break:break-all">{url}</a></p>"""


# ---------------------------------------------------------------------------
# The whole message
# ---------------------------------------------------------------------------


def render_email(*, title: str, preheader: str = "", eyebrow: str = "", blocks=(), action: dict | None = None, footnote: str = "", sign_off: bool = True) -> dict:
    try:
        branding = get_branding()
    except Exception:  # noqa: BLE001 - getBranding().catch(() => ({}))
        branding = {}
    try:
        logo = letterhead_logo(branding) if branding else None
    except Exception:  # noqa: BLE001 - getLetterhead().catch(() => null)
        logo = None
    brand = branding.get("name") or "Loan Origination"
    p = palette_of(branding if branding.get("colour") else DEFAULT_THEME)
    body = "\n".join(block(p) if callable(block) else block for block in blocks)
    contacts = [value for value in (branding.get("email"), branding.get("phone"), branding.get("website")) if value]
    website_value = branding.get("website")
    website = (website_value if re.match(r"https?://", str(website_value), re.I) else f"https://{website_value}") if website_value else None
    see_through = is_transparent(logo) if logo else False

    def logo_image(size: int, radius: int) -> str:
        if not logo:
            return ""
        tile = "" if see_through else f"border-radius:{radius}px;background:#ffffff;padding:{js_round(size / 12)}px;"
        return f'<img src="cid:{LOGO_CID}" alt="" width="{size}" height="{size}" style="display:block;width:{size}px;height:{size}px;object-fit:contain;{tile}">'

    header_logo = f'<td width="90" style="vertical-align:middle;padding-right:18px">{logo_image(72, 12)}</td>' if logo else ""
    action_html = _button(action, p) if action else ""
    footnote_html = f'<p class="muted" style="margin:22px 0 0;font-size:13px;line-height:1.55;color:{p["soft"]}">{escape_html(footnote)}</p>' if footnote else ""
    closing = (
        f"""<!-- Signed off like a letter -->
        <tr><td class="closing" style="background:{p["page"]};padding:30px 40px 8px">
          <p style="margin:0 0 10px;font-size:16px;color:{p["ink"]}">Kind regards,</p>
          <p style="margin:0;font-size:20px;font-weight:700;color:{p["ink"]}">The {escape_html(brand)} team</p>
        </td></tr>"""
        if sign_off
        else ""
    )
    footer_logo = f'<td style="padding-right:12px;vertical-align:middle">{logo_image(40, 6)}</td>' if logo else ""
    address = f'<p style="margin:0 0 4px;font-size:13px;color:{p["ink"]}">{escape_html(branding.get("address"))}</p>' if branding.get("address") else ""
    contact_lines = "".join(f'<p style="margin:0 0 4px;font-size:13px;color:{p["ink"]}">{escape_html(contact)}</p>' for contact in contacts)
    links = []
    if branding.get("email"):
        links.append(f'<a href="mailto:{escape_html(branding["email"])}" style="color:{p["ink"]};text-decoration:underline">Contact us</a>')
    if website:
        links.append(f'<a href="{escape_html(website)}" style="color:{p["ink"]};text-decoration:underline">Visit our website</a>')
    links_html = f'<p style="margin:18px 0 0;font-size:13px;color:{p["ink"]}">{" &nbsp;|&nbsp; ".join(links)}</p>' if (branding.get("email") or website) else ""

    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{escape_html(title)}</title>
<style>
  .button:hover {{ filter: brightness(1.15); }}
  a:hover {{ opacity: 0.85; }}
  @media (max-width: 620px) {{
    .header {{ padding: 28px 22px 22px !important; }}
    .brand {{ font-size: 30px !important; }}
    .shape {{ display: none !important; }}
    .content {{ padding: 32px 22px 8px !important; }}
    .closing {{ padding: 26px 22px 8px !important; }}
    .footer {{ padding: 30px 22px 36px !important; }}
    .code {{ font-size: 28px !important; letter-spacing: 8px !important; }}
  }}
  @media (prefers-color-scheme: dark) {{
    .page, .content, .closing, .footer {{ background: #0b1220 !important; }}
    .content p, .content td, .content h1, .closing p, .footer p, .footer td {{ color: #e2e8f0 !important; }}
    .panel, .tile, .list, .notice {{ background: #111a2e !important; border-color: #24324d !important; }}
    .panel td, .list td {{ border-color: #24324d !important; }}
    .code {{ color: #f8fafc !important; }}
    .muted, .muted a, .footer a {{ color: #94a3b8 !important; }}
    .rule {{ border-color: #24324d !important; }}
  }}
</style>
</head>
<body style="margin:0;padding:0;background:{p["page"]}">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent">{escape_html(preheader or title)}&#8203;&nbsp;&#8203;&nbsp;&#8203;&nbsp;</div>
  <table role="presentation" class="page" width="100%" cellpadding="0" cellspacing="0" style="background:{p["page"]};font-family:{p["font"]}">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:640px">

        <!-- Header: the brand colour, logo and name, the subject at its foot -->
        <tr><td class="header" bgcolor="{p["colour"]}" style="background:{p["colour"]};padding:36px 40px 26px">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
            {header_logo}
            <td style="vertical-align:middle">
              <div class="brand" style="font-size:40px;line-height:1.02;font-weight:800;letter-spacing:-1px;color:{p["onBrand"]}">{escape_html(brand)}</div>
            </td>
            <td class="shape" width="70" align="right" style="vertical-align:top">
              <div style="width:56px;height:56px;background:{p["accent"]};border-radius:12px;transform:rotate(45deg);margin:4px 6px 0 0"></div>
            </td>
          </tr></table>
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:34px"><tr>
            <td class="shape" style="vertical-align:bottom"><div style="width:120px;height:4px;background:{p["accent"]}"></div></td>
            <td align="right" style="vertical-align:bottom;font-size:17px;font-weight:300;letter-spacing:0.2px;color:{p["onBrand"]}">{escape_html(eyebrow or title)}</td>
          </tr></table>
        </td></tr>

        <!-- The message -->
        <tr><td class="content" style="background:{p["page"]};padding:44px 40px 8px">
          <h1 style="margin:0 0 20px;font-size:22px;line-height:1.3;font-weight:700;color:{p["ink"]}">{escape_html(title)}</h1>
          {body}
          {action_html}
          {footnote_html}
        </td></tr>

        {closing}

        <!-- Footer: the logo and name, then how to reach the lender -->
        <tr><td class="footer" align="center" style="background:{p["page"]};padding:36px 40px 44px">
          <table role="presentation" width="75%" cellpadding="0" cellspacing="0"><tr><td class="rule" style="border-top:1px solid {p["line"]};font-size:0;line-height:0">&nbsp;</td></tr></table>
          <table role="presentation" cellpadding="0" cellspacing="0" style="margin:30px auto 26px"><tr>
            {footer_logo}
            <td style="vertical-align:middle;font-size:26px;font-weight:800;letter-spacing:-0.6px;color:{p["ink"]}">{escape_html(brand)}</td>
          </tr></table>
          <p style="margin:0 0 4px;font-size:14px;font-weight:700;color:{p["ink"]}">{escape_html(brand)}</p>
          {address}
          {contact_lines}
          {links_html}
          <p class="muted" style="margin:16px 0 0;font-size:12px;color:{p["soft"]}">This is an automated message about your account. Replies to it may not be read.</p>
        </td></tr>

      </table>
    </td></tr>
  </table>
</body>
</html>"""

    attachments = (
        [{"filename": "logo.jpg" if logo["contentType"] == "image/jpeg" else "logo.png", "content": logo["bytes"], "contentType": logo["contentType"], "cid": LOGO_CID}]
        if logo
        else []
    )
    return {"html": html, "attachments": attachments}
