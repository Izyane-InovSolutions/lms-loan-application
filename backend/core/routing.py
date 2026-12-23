"""Node's router (api/_lib/http.js createRouter), so modules declare routes the way Node does.

HOW A MODULE DECLARES ITS ROUTES
--------------------------------
In `<module>/routes.py`:

    from core.http import body, fail
    from core.rbac import require_user

    def list_users(request):                      # GET /api/v1/users
        user = require_user(request, permission="users.view")
        return {"users": [...]}                   # any JSON value → 200 (core.json.dumps)

    def update_user(request, id):                 # path params arrive as keyword arguments
        data = body(request)                      # the parsed JSON body (server.js)
        tab = request.search_params.get("tab")    # URLSearchParams: first value, or None
        ...
        return None                               # None → 200 {"ok": true}, as Node

    ROUTES = [
        ("GET", "/users", list_users),
        ("PATCH", "/users/:id", update_user),
    ]

then add `"<module>.routes.ROUTES"` to `settings.LOS_V1_ROUTES` **at the module's place in
Node's order** (the comment there lists it). The router concatenates the lists in that order.

A view may also return an `HttpResponse` (files, redirects, 304s) or a DRF `Response`; it
fails with `core.http.fail(...)`, and sets headers/cookies that survive a failure with
`core.http.set_header` / `add_cookie`. Decorate views with drf-spectacular's
`@extend_schema(...)` for the docs: each route becomes a documented APIView.

WHAT THE ROUTER DOES (exactly as http.js)
-----------------------------------------
- patterns are relative to /api/v1, `:name` matches one segment (`[^/]+`), a trailing
  slash is optional and never redirects;
- every route whose pattern matches the path is a candidate (across patterns, in
  declaration order): none → 404 not_found; none with this method → 405 with
  `Allow` = the candidates' methods, de-duplicated, in declaration order;
- then the same-origin check on anything but GET/HEAD;
- params are decoded with decodeURIComponent (a malformed escape is a 500, as in Node);
- before routing, the hooks in `settings.LOS_V1_BEFORE` run (Node: refreshCrb), errors ignored.

Standalone endpoints (`/api/otp/*`, `/api/draft*`, `/api/ai/*`, `/api/cron/*`) are listed in
`settings.LOS_STANDALONE_ROUTES` with absolute paths matched exactly (no trailing slash), and
answer a wrong method with `405 {"code": "method_not_allowed", "message": "Method not allowed"}`.
"""

from __future__ import annotations

import functools
import re
from urllib.parse import parse_qsl

from django.conf import settings
from django.http import HttpResponse, HttpResponseBase
from django.utils.module_loading import import_string
from rest_framework.negotiation import BaseContentNegotiation
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .http import HttpError, apply_pending, body, error_response  # noqa: F401 - body re-exported
from .json import NodeJSONRenderer
from .middleware import assert_same_origin

# ---------------------------------------------------------------------------
# JS helpers
# ---------------------------------------------------------------------------


class URIError(ValueError):
    """decodeURIComponent's URIError."""


_PERCENT = re.compile(rb"%([0-9A-Fa-f]{2})")


def decode_uri_component(text: str) -> str:
    """JS decodeURIComponent: strict (a bad escape or bad UTF-8 raises URIError)."""
    if "%" not in text:
        return text
    out = bytearray()
    raw = text.encode("utf-8")
    i = 0
    while i < len(raw):
        if raw[i] == 0x25:  # %
            match = _PERCENT.match(raw, i)
            if not match:
                raise URIError("URI malformed")
            out.append(int(match.group(1), 16))
            i += 3
        else:
            out.append(raw[i])
            i += 1
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        raise URIError("URI malformed") from None


class SearchParams:
    """URLSearchParams over the raw query string: `get` is the first value (Django's QueryDict
    gives the last), `get_all` every value, `has` presence."""

    def __init__(self, query: str):
        self._pairs = parse_qsl(query or "", keep_blank_values=True, errors="replace")

    def get(self, name, default=None):
        for key, value in self._pairs:
            if key == name:
                return value
        return default

    def get_all(self, name):
        return [value for key, value in self._pairs if key == name]

    def has(self, name) -> bool:
        return any(key == name for key, _ in self._pairs)

    def items(self):
        return list(self._pairs)

    def __contains__(self, name):
        return self.has(name)


def raw_path(request) -> str:
    """The path as the client sent it (still percent-encoded), like `new URL(req.url).pathname`."""
    uri = request.META.get("REQUEST_URI") or request.META.get("RAW_URI")
    if uri:
        path = uri.split("?", 1)[0].split("#", 1)[0]
        if path.startswith(("http://", "https://")):
            path = "/" + path.split("/", 3)[3] if path.count("/") >= 3 else "/"
        return path or "/"
    # No raw URI (Django's test client): re-encode the decoded path, leaving `%` as sent.
    from urllib.parse import quote

    return quote(request.path, safe="/%:@!$&'()*+,;=~-._")




# ---------------------------------------------------------------------------
# One APIView per route
# ---------------------------------------------------------------------------


class _FixedNegotiation(BaseContentNegotiation):
    """Node ignores Accept: always JSON, never a 406."""

    def select_parser(self, request, parsers):
        for parser in parsers:
            if request.content_type and request.content_type.startswith(parser.media_type.split("*")[0].rstrip("/")):
                return parser
        return None

    def select_renderer(self, request, renderers, format_suffix=None):
        return renderers[0], renderers[0].media_type


class RouteView(APIView):
    """Base for the generated per-route views: lazy sign-in (only when a view asks), no
    `Allow`/`Vary` on success, Node's JSON, Node's error shape."""

    renderer_classes = [NodeJSONRenderer]
    parser_classes = [MultiPartParser, FormParser]
    content_negotiation_class = _FixedNegotiation
    permission_classes = []
    throttle_classes = []
    los_handler = None

    @property
    def default_response_headers(self):
        return {}

    def perform_authentication(self, request):
        # Node reads the session only when a handler calls requireUser/getSessionUser.
        return None

    def run(self, request, *args, **kwargs):
        result = type(self).los_handler(request, *args, **kwargs)
        if isinstance(result, (HttpResponseBase, Response)):
            return result
        return Response({"ok": True} if result is None else result, status=200)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        return apply_pending(request, response)


def _route_view(method: str, handler, name: str):
    def call(self, request, *args, **kwargs):
        return self.run(request, *args, **kwargs)

    # extend_schema on the handler stores its schema in handler.kwargs; carry it over.
    functools.update_wrapper(call, handler)
    attrs = {
        "los_handler": staticmethod(handler),
        method.lower(): call,
        "http_method_names": [method.lower()],
        "__doc__": handler.__doc__,
        "__module__": handler.__module__,
    }
    cls = type(f"{name}View", (RouteView,), attrs)
    return cls.as_view()


# ---------------------------------------------------------------------------
# The router
# ---------------------------------------------------------------------------


def compile_pattern(pattern: str, *, exact: bool = False):
    keys = []
    segments = []
    for segment in pattern.split("/"):
        if segment.startswith(":"):
            keys.append(segment[1:])
            segments.append("([^/]+)")
        else:
            segments.append(re.escape(segment))
    source = "/".join(segments)
    return re.compile(f"^{source}$" if exact else f"^{source}/?$"), keys


def openapi_path(prefix: str, pattern: str) -> str:
    return prefix + re.sub(r":([A-Za-z_][A-Za-z0-9_]*)", r"{\1}", pattern)


class Route:
    def __init__(self, method, pattern, handler, *, prefix, exact):
        self.method = method.upper()
        self.pattern = pattern
        self.handler = handler
        self.regex, self.keys = compile_pattern(pattern, exact=exact)
        self.path = openapi_path(prefix, pattern)
        name = re.sub(r"\W+", "_", f"{self.method}_{pattern}").strip("_").title().replace("_", "")
        self.view = _route_view(self.method, handler, name)


class Router:
    """`routes`: [(method, pattern, handler)], in Node's order. `prefix`: stripped from the path
    before matching (`/api/v1`). `exact`: no optional trailing slash (the standalone files)."""

    def __init__(self, routes, *, prefix="/api/v1", exact=False, not_allowed_message="Method not allowed.", before=()):
        self.prefix = prefix
        self.exact = exact
        self.not_allowed_message = not_allowed_message
        self.before = list(before)
        self.routes = [Route(m, p, h, prefix=prefix, exact=exact) for m, p, h in routes]

    def relative(self, path: str) -> str:
        if self.prefix and path.startswith(self.prefix):
            return path[len(self.prefix) :] or "/"
        return path or "/"

    def resolve(self, path: str, method: str):
        """(route, params) or raises HttpError 404/405 (with `Allow`)."""
        candidates = [route for route in self.routes if route.regex.match(path)]
        if not candidates:
            raise HttpError(404, "Not found.", "not_found")
        route = next((r for r in candidates if r.method == method), None)
        if route is None:
            allow = ", ".join(dict.fromkeys(r.method for r in candidates))
            raise HttpError(405, self.not_allowed_message, "method_not_allowed", headers={"Allow": allow})
        return route

    def __call__(self, request, *args, **kwargs):
        for hook in self.before:
            try:
                hook()
            except Exception:  # noqa: BLE001 - Node: refreshCrb().catch(() => {})
                pass
        path = self.relative(raw_path(request))
        request.los_path = raw_path(request)
        request.search_params = SearchParams(request.META.get("QUERY_STRING", ""))
        try:
            route = self.resolve(path, request.method)
            if request.method not in ("GET", "HEAD"):
                assert_same_origin(request)
            match = route.regex.match(path)
            params = {key: decode_uri_component(match.group(i + 1)) for i, key in enumerate(route.keys)}
        except HttpError as error:
            return error_response(error.status, error.message, error.code, error.extra, error.headers)
        except URIError as error:
            from .http import server_error

            return server_error(request, error)
        return route.view(request, **params)

    def endpoints(self):
        """(path, path_regex, method, callback) for drf-spectacular. A handler marked
        `los_undocumented` (served for Node compatibility, outside the contract) is left out."""
        return [(route.path, route.regex.pattern, route.method, route.view) for route in self.routes if not getattr(route.handler, "los_undocumented", False)]


def _load(dotted_lists):
    routes = []
    for dotted in dotted_lists:
        routes.extend(import_string(dotted))
    return routes


@functools.lru_cache(maxsize=1)
def v1_router() -> Router:
    before = [import_string(d) for d in getattr(settings, "LOS_V1_BEFORE", [])]
    return Router(_load(getattr(settings, "LOS_V1_ROUTES", [])), prefix="/api/v1", before=before)


@functools.lru_cache(maxsize=1)
def standalone_router() -> Router:
    return Router(_load(getattr(settings, "LOS_STANDALONE_ROUTES", [])), prefix="", exact=True, not_allowed_message="Method not allowed")


def v1_view(request, *args, **kwargs):
    return v1_router()(request)


def standalone_view(request, *args, **kwargs):
    router = standalone_router()
    path = raw_path(request)
    if path == "/api/draft" and request.method not in ("POST", "PUT", "GET", "DELETE") and any(route.regex.match(path) for route in router.routes):
        # Node authenticates this one endpoint before refusing an unsupported method.
        from applications.draft_public import require_token
        try:
            if request.method not in ("GET", "HEAD"):
                assert_same_origin(request)
            require_token(request)
        except HttpError as error:
            return error_response(error.status, error.message, error.code, error.extra, error.headers)
        return error_response(405, "Method not allowed", "method_not_allowed", headers={"Allow": "POST, PUT, GET, DELETE"})
    if not any(route.regex.match(path) for route in router.routes):
        from .views import plain_not_found

        return plain_not_found(request)
    return router(request)


v1_view.los_routed = True
standalone_view.los_routed = True


def all_endpoints():
    return v1_router().endpoints() + standalone_router().endpoints()


__all__ = ["Router", "SearchParams", "body", "decode_uri_component", "v1_view", "standalone_view", "HttpResponse"]
