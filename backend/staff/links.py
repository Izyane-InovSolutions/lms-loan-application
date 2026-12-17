"""Where emailed links point (api/_lib/http.js appOrigin / secretLinkOrigin)."""

from __future__ import annotations

import os

from django.conf import settings

from core.http import HttpError


def configured_origin() -> str | None:
    """APP_URL without trailing slashes (Vercel's own URLs no longer apply: self-hosted only)."""
    configured = getattr(settings, "APP_URL", "") or os.environ.get("APP_URL", "")
    configured = configured.rstrip("/")
    return configured or None


def _header(request, name: str) -> str | None:
    meta = getattr(getattr(request, "_request", request), "META", {})
    return meta.get("HTTP_" + name.upper().replace("-", "_"))


def app_origin(request) -> str:
    """Origin used in emailed links: APP_URL, else the request's (forwarded) host."""
    configured = configured_origin()
    if configured:
        return configured
    host = _header(request, "x-forwarded-host") or _header(request, "host")
    proto = _header(request, "x-forwarded-proto") or "http"
    return f"{proto}://{host}"


def secret_link_origin(request) -> str:
    """The origin for links that carry a secret: never the Host header in production."""
    configured = configured_origin()
    if configured:
        return configured
    if getattr(settings, "IS_PRODUCTION", False):
        raise HttpError(500, "Set APP_URL to this site’s address before it can email password links.", "app_url_missing")
    return app_origin(request)
