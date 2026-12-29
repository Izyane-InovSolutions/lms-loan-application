"""Reading request input as Node does (api/_lib/http.js `text` and `email`, `req.body?.x`)."""

from __future__ import annotations

import re
from typing import Any

from core.http import body as request_body
from core.security._js import js_string, js_trim

_WS = "\t\n\v\f\r    -     　﻿"
EMAIL_PATTERN = re.compile(rf"[^{_WS}@]+@[^{_WS}@]+\.[^{_WS}@]+\Z")


def field(request, name: str) -> Any:
    """`req.body?.name`: None when the body is not an object or lacks the key."""
    data = request_body(request)
    return data.get(name) if isinstance(data, dict) else None


def js_slice(value: str, limit: int) -> str:
    """`value.slice(0, limit)` counted in UTF-16 units."""
    units = value.encode("utf-16-le", errors="surrogatepass")
    if len(units) <= limit * 2:
        return value
    return units[: limit * 2].decode("utf-16-le", errors="surrogatepass")


def text(value: Any, limit: int = 500) -> str:
    """`String(value ?? '').trim().slice(0, limit)`."""
    return js_slice(js_trim(js_string("" if value is None else value)), limit)


def email(value: Any) -> str | None:
    """http.js `email`: trimmed, capped at 254, lower-cased, `x@y.z`, else None."""
    normalized = text(value, 254).lower()
    return normalized if EMAIL_PATTERN.match(normalized) else None
