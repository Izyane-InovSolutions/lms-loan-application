"""The visitor's address: a port of ``clientIp`` in ``api/_lib/http.js:39-43``.

* ``CLIENT_IP_HEADER`` set (e.g. ``cf-connecting-ip`` behind Cloudflare): the first
  comma-separated entry of that header only; ``X-Forwarded-For`` is then ignored.
* otherwise: the first entry of ``X-Forwarded-For`` (right behind Caddy or the nginx config in
  ``deploy/``, which replace that header).
* either way, an empty result falls back to the socket address (``REMOTE_ADDR``), then None.

Never use ``REMOTE_ADDR`` alone behind the proxy. One unavoidable difference: on a socket
fallback Node may report an IPv4-mapped address (``::ffff:127.0.0.1``) where WSGI gives
``127.0.0.1``; deployments always sit behind a proxy that sets the header.
"""

from __future__ import annotations

from typing import Any

from ._js import js_trim

__all__ = ["client_ip", "header"]


def _meta(request: Any) -> dict:
    return getattr(request, "META", None) or {}


def header(request: Any, name: str) -> str:
    """A request header by its lower-case name, ``''`` when absent (``req.headers[name] || ''``)."""
    key = name.upper().replace("-", "_")
    meta = _meta(request)
    if key in ("CONTENT_TYPE", "CONTENT_LENGTH"):
        return str(meta.get(key) or "")
    return str(meta.get(f"HTTP_{key}") or "")


def client_ip(request: Any) -> str | None:
    """The client address for rate limits, sessions and the audit log, or None."""
    from django.conf import settings

    trusted = js_trim(str(getattr(settings, "CLIENT_IP_HEADER", "") or "")).lower()
    source = header(request, trusted) if trusted else header(request, "x-forwarded-for")
    first = js_trim(source.split(",")[0])
    return first or _meta(request).get("REMOTE_ADDR") or None
