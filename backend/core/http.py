"""Errors that carry a status and a stable `code`, and the error handler (api/_lib/http.js).

    from core.http import fail
    fail(403, "Your role does not have access to this.", "forbidden")

Every error body is `{...extra, "code": code|null, "message": message}`, in that key order,
exactly as http.js writes it. Headers a view set before failing (`set_header`, `add_cookie`)
stay on the error response, as they do on Node's `res`.
"""

from __future__ import annotations

import hashlib
import logging
import re
import traceback

from django.http import Http404
from rest_framework import exceptions as drf_exceptions

from .json import json_response

log = logging.getLogger("los.api")

SERVER_ERROR_MESSAGE = "Something went wrong on our side. Please try again."


class HttpError(Exception):
    def __init__(self, status, message, code=None, extra=None, headers=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.extra = extra or {}
        self.headers = headers or {}


def fail(status, message, code=None, extra=None, *, headers=None):
    """Throws an HttpError (Node's `fail`). `headers` are added to the error response."""
    raise HttpError(status, message, code, extra, headers)


def error_body(message, code=None, extra=None) -> dict:
    """`{ ...extra, code: code || null, message }`: a key in `extra` named code or message keeps
    its position and takes the new value, as in a JS object spread."""
    body = dict(extra or {})
    body["code"] = code or None
    body["message"] = message
    return body


def error_response(status, message, code=None, extra=None, headers=None):
    response = json_response(error_body(message, code, extra), status=status)
    for name, value in (headers or {}).items():
        response[name] = value
    return response


# ---------------------------------------------------------------------------
# Headers and cookies a view sets before it returns or fails (Node's res.setHeader)
# ---------------------------------------------------------------------------


def _raw(request):
    return getattr(request, "_request", request)


def body(request):
    """The JSON body as server.js parsed it (`req.body`): {} when empty, None for GET/HEAD and
    multipart requests (read those with request.FILES / request.POST)."""
    return getattr(_raw(request), "los_body", None)


def set_header(request, name, value) -> None:
    """Sets a response header from inside a view; it is kept on an error response too."""
    raw = _raw(request)
    if not hasattr(raw, "los_headers"):
        raw.los_headers = {}
    raw.los_headers[name] = value


def add_cookie(request, header_value: str) -> None:
    """Adds a raw `Set-Cookie` value (`los_session=…; Path=/; HttpOnly; …`), written byte for
    byte (Django's own set_cookie adds `expires` and reorders attributes)."""
    raw = _raw(request)
    if not hasattr(raw, "los_cookies"):
        raw.los_cookies = []
    raw.los_cookies.append(header_value)


def set_raw_cookie(response, header_value: str) -> None:
    """Writes a raw Set-Cookie header onto a response (several may be added)."""
    from http.cookies import Morsel

    class _RawMorsel(Morsel):
        def __init__(self, raw_value):
            super().__init__()
            name, _, rest = raw_value.partition("=")
            self.set(name.strip(), rest.split(";")[0], rest.split(";")[0])
            self._raw = raw_value

        def OutputString(self, attrs=None):  # noqa: N802 - Morsel API
            return self._raw

        def output(self, attrs=None, header="Set-Cookie:"):
            return f"{header} {self._raw}".strip() if header else self._raw

    # A distinct key per cookie, so two Set-Cookie values for one name both go out.
    response.cookies[f"{header_value.partition('=')[0]}#{len(response.cookies)}"] = _RawMorsel(header_value)


def apply_pending(request, response):
    """Copies headers and cookies set with set_header/add_cookie onto the response."""
    raw = _raw(request)
    for name, value in getattr(raw, "los_headers", {}).items():
        response[name] = value
    for header_value in getattr(raw, "los_cookies", []):
        set_raw_cookie(response, header_value)
    return response


# ---------------------------------------------------------------------------
# Unexpected errors: logged and recorded in error_reports (api/_lib/errors.js)
# ---------------------------------------------------------------------------

MAX_MESSAGE = 500
MAX_STACK = 4000
_UUIDISH = re.compile(r"[0-9a-f-]{36}", re.I)
_NORMALISE = re.compile(r"[0-9a-f]{8,}|\d+", re.I)


def _normalise(message: str) -> str:
    return _NORMALISE.sub("#", str(message))[:200]


def fingerprint(source: str, message: str, route) -> str:
    return hashlib.sha1(f"{source}|{_normalise(message)}|{route or ''}".encode("utf-8")).hexdigest()


def report_error(source, message, stack=None, route=None, detail=None) -> None:
    """reportError: groups identical errors by fingerprint and counts them. Never raises."""
    from django.db import connection

    from .json import dumps

    text = str(message or "Unknown error")[:MAX_MESSAGE]
    stack_text = str(stack)[:MAX_STACK] if stack else None
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                insert into error_reports (fingerprint, source, message, stack, route, detail)
                values (%s, %s, %s, %s, %s, %s::jsonb)
                on conflict (fingerprint) do update set
                  count = error_reports.count + 1,
                  last_seen_at = now(),
                  message = excluded.message,
                  stack = excluded.stack,
                  resolved_at = null
                """,
                [fingerprint(source, text, route), source, text, stack_text, route, dumps(detail or {})],
            )
    except Exception as error:  # noqa: BLE001 - reporting must never fail the request
        log.error("[errors] could not record an error: %s", error)


def route_label(method: str, path: str) -> str:
    """`GET /applications/:id`: the v1-relative path with ids replaced, as http.js does."""
    relative = re.sub(r"^/api/v1", "", path) or "/"
    return f"{method} {_UUIDISH.sub(':id', relative)}"


def server_error(request, error) -> "HttpResponse":  # noqa: F821
    """The router's 500: logged, recorded in error_reports, and Node's body."""
    method = request.method
    path = getattr(request, "los_path", None) or request.path
    relative = re.sub(r"^/api/v1", "", path) or "/"
    cause = getattr(error, "__cause__", None)
    cause_text = f" (cause: {cause})" if cause and str(cause) else ""
    log.error("[api] %s %s failed: %s%s", method, relative, error, cause_text)
    message = str(error) or error.__class__.__name__
    stack = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    report_error("server", message, stack=stack, route=route_label(method, path))
    return error_response(500, SERVER_ERROR_MESSAGE, "server_error")


# ---------------------------------------------------------------------------
# DRF exception handler
# ---------------------------------------------------------------------------


def exception_handler(exc, context):
    """Every exception a DRF view raises, as Node's error shape."""
    request = context.get("request")
    if isinstance(exc, HttpError):
        response = error_response(exc.status, exc.message, exc.code, exc.extra, exc.headers)
    elif isinstance(exc, (Http404, drf_exceptions.NotFound)):
        response = error_response(404, "Not found.", "not_found")
    elif isinstance(exc, drf_exceptions.MethodNotAllowed):
        view = context.get("view")
        allowed = [m for m in getattr(view, "allowed_methods", []) if m != "OPTIONS"]
        response = error_response(405, "Method not allowed.", "method_not_allowed", headers={"Allow": ", ".join(allowed)})
    elif isinstance(exc, drf_exceptions.ParseError):
        response = error_response(400, "Invalid JSON body.", "invalid_json")
    elif isinstance(exc, (drf_exceptions.NotAuthenticated, drf_exceptions.AuthenticationFailed)):
        response = error_response(401, "Please sign in to continue.", "unauthenticated")
    elif isinstance(exc, drf_exceptions.PermissionDenied):
        response = error_response(403, "Your role does not have access to this.", "forbidden")
    elif isinstance(exc, drf_exceptions.ValidationError):
        detail = exc.detail
        while isinstance(detail, (list, dict)) and detail:
            detail = next(iter(detail.values())) if isinstance(detail, dict) else detail[0]
        response = error_response(400, str(detail or "Check the details and try again."), "invalid_input")
    elif isinstance(exc, drf_exceptions.APIException):
        response = error_response(exc.status_code, str(exc.detail), exc.default_code)
    else:
        if request is None:
            return None
        response = server_error(request, exc)
    if request is not None:
        apply_pending(request, response)
    return response
