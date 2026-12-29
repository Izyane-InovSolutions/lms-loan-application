"""The parts of src/config/theme.js and src/config/branding.js the emails use."""

from __future__ import annotations

import math
import re
from typing import Any

DEFAULT_BRAND_NAME = "Loan Origination"

DEFAULT_THEME = {"colour": "#1b4f72", "sidebar": "brand", "radius": "rounded", "font": "inter"}

SIDEBAR_STYLES = ("brand", "neutral")

RADIUS_OPTIONS = {
    "sharp": {"label": "Sharp", "value": "0.25rem", "email": 3},
    "rounded": {"label": "Rounded", "value": "0.75rem", "email": 8},
    "soft": {"label": "Soft", "value": "1.1rem", "email": 14},
}

FONT_OPTIONS = {
    "inter": {"email": "Inter,'Helvetica Neue',Helvetica,Arial,sans-serif", "pdf": "sans"},
    "manrope": {"email": "Manrope,'Helvetica Neue',Helvetica,Arial,sans-serif", "pdf": "sans"},
    "plex": {"email": "'IBM Plex Sans','Helvetica Neue',Helvetica,Arial,sans-serif", "pdf": "sans"},
    "serif": {"email": "'Source Serif 4',Georgia,'Times New Roman',serif", "pdf": "serif"},
    "system": {"email": "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif", "pdf": "sans"},
}

_HEX_COLOUR = re.compile(r"#[0-9a-fA-F]{6}\Z")


def js_round(value: float) -> int:
    """Math.round: halves go up."""
    return math.floor(value + 0.5)


def _key(value: Any) -> Any:
    return value if isinstance(value, str) else None


def is_hex_colour(value: Any) -> bool:
    from core.security._js import js_string, js_truthy

    return bool(_HEX_COLOUR.match(js_string(value) if js_truthy(value) else ""))


def normalise_theme(value: Any = None) -> dict:
    value = value if isinstance(value, dict) else {}
    colour = value.get("colour")
    return {
        "colour": colour.lower() if is_hex_colour(colour) and isinstance(colour, str) else DEFAULT_THEME["colour"],
        "sidebar": value.get("sidebar") if _key(value.get("sidebar")) in SIDEBAR_STYLES else DEFAULT_THEME["sidebar"],
        "radius": value.get("radius") if _key(value.get("radius")) in RADIUS_OPTIONS else DEFAULT_THEME["radius"],
        "font": value.get("font") if _key(value.get("font")) in FONT_OPTIONS else DEFAULT_THEME["font"],
    }


def _channels(hex_colour: str) -> list[int]:
    value = int(hex_colour[1:], 16)
    return [(value >> 16) & 255, (value >> 8) & 255, value & 255]


def luminance(hex_colour: str) -> float:
    def linear(channel: int) -> float:
        c = channel / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(c) for c in _channels(hex_colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def takes_white_text(hex_colour: str) -> bool:
    return (1.05 / (luminance(hex_colour) + 0.05)) >= 3


def mixed(hex_colour: str, amount: float) -> str:
    """emailLayout.js `mixed`: toward white (amount > 0) or black (< 0)."""
    toward = 255 if amount >= 0 else 0
    share = abs(amount)
    channels = [js_round(c + (toward - c) * share) for c in _channels(hex_colour)]
    return "#" + "".join(f"{c:02x}" for c in channels)
