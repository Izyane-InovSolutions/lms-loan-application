"""Server-level behaviour of server.js and the v1 router (api/_lib/http.js):

- SecurityHeadersMiddleware: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, HSTS
  when APP_URL is https (every response), and `Cache-Control: no-store` on API responses unless
  the view set its own;
- JsonBodyMiddleware: every non-multipart POST/PUT/PATCH/DELETE body on an API path is parsed as
  JSON whatever its Content-Type, before routing (so bad JSON is a 400 even on an unknown route);
- ApiExceptionMiddleware: an exception outside a DRF view still gets Node's JSON 500;
- ProbeMiddleware: tells the activation check which backend serves an address;
- SameOriginMiddleware: the same-origin check for API views that don't go through core.routing
  (routed views check it themselves, after the route and method match, in Node's order).
"""

from __future__ import annotations

import hashlib
import hmac
import re
from urllib.parse import urlsplit

from django.conf import settings

from .http import HttpError, error_body, error_response, server_error
from .json import json_response, loads

V1_PREFIX = "/api/v1/"
# server.js's fixed routes. Keep-or-fix #4: Django gives the otp/draft/ai ones no-store, the
# same-origin check and an error `code`; the cron route keeps Node's behaviour.
STANDALONE_PATHS = (
    "/api/otp/request",
    "/api/otp/verify",
    "/api/otp/verify-email",
    "/api/draft",
    "/api/draft/documents",
    "/api/ai/analyze-document",
    "/api/ai/prescreen",
    "/api/cron/purge-expired-drafts",
)
FIXED_PATHS = tuple(p for p in STANDALONE_PATHS if not p.startswith("/api/cron/"))
MAX_JSON_BYTES = 6 * 1024 * 1024
BODY_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def is_v1(path: str) -> bool:
    return path.startswith(V1_PREFIX)


def is_api(path: str) -> bool:
    """Paths server.js hands to an API handler (anything else under /api/ is a plain 404)."""
    return is_v1(path) or path in STANDALONE_PATHS


def is_fixed(path: str) -> bool:
    """The standalone endpoints keep-or-fix #4 brings in line with the v1 router."""
    return path in FIXED_PATHS


def security_headers() -> dict:
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "SAMEORIGIN",
        "Referrer-Policy": "strict-origin-when-cross-origin",
    }
    if str(getattr(settings, "APP_URL", "") or "").startswith("https://"):
        headers["Strict-Transport-Security"] = "max-age=31536000"
    return headers


PROBE_HEADER = "X-LOS-Probe"


def probe_signature(nonce: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"los-probe:{nonce}".encode(), hashlib.sha256).hexdigest()


class ProbeMiddleware:
    """Answers "does this deployment serve this address?" (applications/activation.py). Only a request
    with a nonce in X-LOS-Probe is touched: it gets the nonce signed with the deployment's own key and
    goes no further, so no view runs. Every other request and response is exactly what it was."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        nonce = request.META.get("HTTP_X_LOS_PROBE")
        if nonce is None or not is_api(request.path) or not re.fullmatch(r"[0-9a-f]{32}", nonce):
            return self.get_response(request)
        from django.http import HttpResponse

        return HttpResponse(status=204, headers={PROBE_HEADER: probe_signature(nonce), "Cache-Control": "no-store"})


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        # A view that sets its own value replaces these (server.js sets them first).
        for name, value in security_headers().items():
            if name not in response:
                response[name] = value
        path = request.path
        if (is_v1(path) or is_fixed(path)) and "Cache-Control" not in response and not getattr(response, "los_raw", False):
            response["Cache-Control"] = "no-store"
        # Node sends Content-Length on every buffered response. Without it a WSGI server must
        # chunk the body, and waitress then closes the connection after every response, so
        # each request costs the client a new TCP connection (and a TIME_WAIT port).
        if not response.streaming and "Content-Length" not in response and response.status_code >= 200 and response.status_code not in (204, 304):
            response["Content-Length"] = str(len(response.content))
        return response


def _too_large(path):
    # Owner-approved #14: parser errors use the API error shape and never cache.
    return error_response(413, "The request is too large.", "too_large", headers={"Cache-Control": "no-store"})


def _invalid_json(path):
    return error_response(400, "Invalid JSON body.", "invalid_json", headers={"Cache-Control": "no-store"})


class JsonBodyMiddleware:
    """server.js: read and JSON.parse the body; empty means {}. Sets `request.los_body`."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if is_api(path) and request.method in BODY_METHODS and "multipart/form-data" not in request.META.get("CONTENT_TYPE", ""):
            try:
                length = int(request.META.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = 0
            if length > MAX_JSON_BYTES:
                return _too_large(path)
            raw = request.body
            if len(raw) > MAX_JSON_BYTES:
                return _too_large(path)
            text = raw.decode("utf-8", "replace")
            try:
                request.los_body = loads(text) if text else {}
            except ValueError:
                return _invalid_json(path)
        return self.get_response(request)


class ApiExceptionMiddleware:
    """An exception raised outside DRF on an API path (Node's catch-alls)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        path = request.path
        if isinstance(exception, HttpError):
            return error_response(exception.status, exception.message, exception.code, exception.extra, exception.headers)
        if is_v1(path):
            return server_error(request, exception)
        if is_fixed(path):
            return json_response(error_body("Something went wrong on our side.", "server_error"), status=500)
        if path in STANDALONE_PATHS:
            return json_response({"message": "Something went wrong on our side."}, status=500)
        return None


# ---------------------------------------------------------------------------
# Same-origin check (api/_lib/http.js assertSameOrigin)
# ---------------------------------------------------------------------------

_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
_DEFAULT_PORTS = {"http": "80", "https": "443", "ws": "80", "wss": "443", "ftp": "21"}
_SPECIAL = set(_DEFAULT_PORTS) | {"file"}


def url_host(value: str) -> str:
    """`new URL(value).host` (WHATWG): lower-cased for special schemes, default port dropped.
    Raises ValueError where `new URL` throws."""
    value = value.strip(" \t\n\r\x00\x0b\x0c").replace("\t", "").replace("\n", "").replace("\r", "")
    if not _SCHEME.match(value):
        raise ValueError("not an absolute URL")
    scheme = value.split(":", 1)[0].lower()
    rest = value[len(scheme) + 1 :]
    if scheme in _SPECIAL:
        rest = rest.replace("\\", "/")
        if not rest.startswith("//"):
            # http:example.com parses as http://example.com for special schemes.
            rest = "//" + rest.lstrip("/")
    elif not rest.startswith("//"):
        return ""
    parts = urlsplit(f"{scheme}:{rest}")
    netloc = parts.netloc.rsplit("@", 1)[-1]
    if netloc.startswith("["):
        end = netloc.find("]")
        if end == -1:
            raise ValueError("bad IPv6 host")
        host, port_part = netloc[: end + 1], netloc[end + 1 :]
        if port_part and not port_part.startswith(":"):
            raise ValueError("bad port")
        port = port_part[1:] if port_part else ""
    else:
        host, _, port = netloc.partition(":")
    if scheme in _SPECIAL:
        host = host.lower()
        if not host and scheme != "file":
            raise ValueError("empty host")
        if re.search(r"[\s#%/:<>?@\[\\\]^|]", "" if host.startswith("[") else host):
            raise ValueError("forbidden host code point")
    if port:
        if not port.isdigit() or int(port) > 65535:
            raise ValueError("bad port")
        port = str(int(port))
        if _DEFAULT_PORTS.get(scheme) == port:
            port = ""
    return f"{host}:{port}" if port else host


def request_host(request):
    """`req.headers['x-forwarded-host'] || req.headers.host`, raw."""
    return request.META.get("HTTP_X_FORWARDED_HOST") or request.META.get("HTTP_HOST") or None


def assert_same_origin(request) -> None:
    """403 cross_origin when Origin is set and its host differs from X-Forwarded-Host/Host."""
    origin = request.META.get("HTTP_ORIGIN")
    if not origin:
        return
    try:
        origin_host = url_host(origin)
    except ValueError:
        raise HttpError(403, "Cross-origin requests are not allowed.", "cross_origin") from None
    if origin_host != request_host(request):
        raise HttpError(403, "Cross-origin requests are not allowed.", "cross_origin")


class SameOriginMiddleware:
    """For API views not built with core.routing (which checks in Node's order itself)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if getattr(view_func, "los_routed", False):
            return None
        if request.method in ("GET", "HEAD") or not (is_v1(request.path) or is_fixed(request.path)):
            return None
        try:
            assert_same_origin(request)
        except HttpError as error:
            return error_response(error.status, error.message, error.code)
        return None
