"""Node's input helpers (api/_lib/http.js `text` and `email`), with JS string semantics."""

from __future__ import annotations

import re
from typing import Any

from core.security._js import js_string, js_trim

_WS = "\t\n\v\f\r    -     　﻿"
_EMAIL = re.compile(rf"[^{_WS}@]+@[^{_WS}@]+\.[^{_WS}@]+\Z")


def js_slice(value: str, limit: int) -> str:
    """``value.slice(0, limit)`` in UTF-16 code units. A surrogate pair cut in half leaves a lone
    surrogate, which node-postgres stores as U+FFFD; the same is returned here."""
    units = value.encode("utf-16-le", errors="surrogatepass")
    if len(units) <= limit * 2:
        return value
    cut = units[: limit * 2].decode("utf-16-le", errors="surrogatepass")
    if cut and "\ud800" <= cut[-1] <= "\udbff":
        cut = cut[:-1] + "�"
    return cut


def text(value: Any, max_length: int = 500) -> str:
    """``String(value ?? '').trim().slice(0, max)``: never rejects."""
    return js_slice(js_trim("" if value is None else js_string(value)), max_length)


def email(value: Any) -> str | None:
    """``text(value, 254).toLowerCase()`` when it looks like ``x@y.z``, else None."""
    normalized = text(value, 254).lower()
    return normalized if _EMAIL.match(normalized) else None


def ilike_pattern(search: str) -> str:
    r"""``%search%`` with ``%``, ``_`` and ``\`` escaped (Postgres' default ILIKE escape)."""
    return "%" + re.sub(r"[%_\\]", lambda match: "\\" + match[0], search) + "%"
