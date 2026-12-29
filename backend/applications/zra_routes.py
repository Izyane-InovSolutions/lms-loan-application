"""ZRA HTTP endpoints (api/_handlers/zra.js): the local UAT tools and the applicant look-up.

* `/zra/docs`, `/zra/assets/{asset}`, `/zra/openapi.json`, `/zra/authenticate` and
  `/zra/lookup` exist only behind the local UAT gate (`uat_enabled`): ZRA_UAT_MODE and
  ZRA_UAT_SMOKE_ENABLED are "true", the environment is development or test, it is not Vercel,
  and the TCP peer is loopback. Otherwise every one answers the router's own 404.
* `/zra/application-lookup` also needs ZRA_APPLICATION_LOOKUP_ENABLED=true (or the open UAT gate).

The ZRA client, its encrypted token store and request pacing are the shared
`applications.zra` service. As in Node, the UAT client built by `/zra/authenticate` is kept in
this process's memory; credentials and tokens are never returned or audited.
"""
from __future__ import annotations

import base64
import secrets
import threading
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.kv import kv
from core.security._js import js_trim
from core.security.ratelimit import ip_of, rate_key, under_limit
from .zra import ZraClient, ZraError, get_config

RATE_KEY = "los:zra:uat-lookup-rate"
RATE_SECONDS = 2
APPLICATION_LOOKUP_LIMIT = 5
APPLICATION_LOOKUP_WINDOW_SECONDS = 15 * 60
LOOKUP_TYPES = ("TPIN", "NRC", "PASSPORT", "BRN")
LOOPBACK = ("127.0.0.1", "::1", "::ffff:127.0.0.1")

SWAGGER_ASSETS = {
    "swagger-ui.css": "text/css; charset=utf-8",
    "swagger-ui-bundle.js": "application/javascript; charset=utf-8",
    "swagger-ui-standalone-preset.js": "application/javascript; charset=utf-8",
    "favicon-16x16.png": "image/png",
    "favicon-32x32.png": "image/png",
}

# Node's module-level `uatClient`: one per process (the UAT stack runs one process).
_uat_lock = threading.Lock()
_uat = {"client": None}


def _setting(name, default=""):
    return getattr(settings, name, default)


def is_loopback(request) -> bool:
    """The TCP peer itself (Node's req.socket.remoteAddress), never a forwarded header."""
    return getattr(request, "META", {}).get("REMOTE_ADDR") in LOOPBACK


def uat_enabled(request) -> bool:
    return (
        _setting("ZRA_UAT_MODE") is True
        and _setting("ZRA_UAT_SMOKE_ENABLED") is True
        and _setting("ZRA_NODE_ENV") in ("development", "test")
        and _setting("ZRA_VERCEL_ENV") != "production"
        and not _setting("ZRA_VERCEL")
        and is_loopback(request)
    )


def require_uat(request) -> None:
    if not uat_enabled(request):
        fail(404, "Not found.", "not_found")


def zra_status(error: ZraError, *, lookup: bool) -> int:
    """api/_handlers/zra.js's status for a ZraError (a look-up also maps invalid input to 400)."""
    if error.code in ("zra_not_configured", "zra_token_store_failed", "zra_rate_gate_failed", "zra_auth_busy"):
        return 503
    if error.code == "zra_timeout":
        return 504
    if error.code == "zra_rate_limited":
        return 429
    if lookup and error.code == "zra_invalid_lookup":
        return 400
    return 502


def _field(value, name):
    return value.get(name) if isinstance(value, dict) else None


def _js_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def lookup_input(value):
    kind, given = _field(value, "lookupType"), _field(value, "lookupValue")
    lookup_type = js_trim(kind).upper() if isinstance(kind, str) else ""
    lookup_value = js_trim(given) if isinstance(given, str) else ""
    valid = lookup_type in LOOKUP_TYPES and bool(lookup_value) and _js_length(lookup_value) <= 100
    return lookup_type, lookup_value, valid


def configured_client():
    return ZraClient(get_config()["config"])


OPEN_API = {
    "openapi": "3.0.3",
    "info": {
        "title": "ZRA UAT Taxpayer Lookup",
        "version": "1.0.0",
        "description": "UAT-only proxy through the loan system backend. ZRA credentials and tokens are never sent to Swagger or the browser.",
    },
    "tags": [{"name": "ZRA Integration", "description": "Authenticate the backend to ZRA, then test taxpayer lookups with an approved UAT identifier."}],
    "servers": [{"url": "/api/v1"}],
    "components": {
        "schemas": {
            "LookupRequest": {
                "type": "object",
                "required": ["lookupType", "lookupValue"],
                "additionalProperties": False,
                "properties": {
                    "lookupType": {"type": "string", "enum": ["TPIN", "NRC", "PASSPORT", "BRN"]},
                    "lookupValue": {"type": "string", "minLength": 1, "maxLength": 100, "description": "Use a ZRA-approved UAT test identifier."},
                },
            },
            "ApplicationLookupRequest": {
                "type": "object",
                "required": ["lookupType", "lookupValue", "consent"],
                "additionalProperties": False,
                "properties": {
                    "lookupType": {"type": "string", "enum": ["NRC", "TPIN", "PASSPORT", "BRN"]},
                    "lookupValue": {"type": "string", "minLength": 1, "maxLength": 100},
                    "consent": {"type": "boolean", "enum": [True], "description": "Applicant consent to verify this identifier with ZRA."},
                },
            },
            "LookupResponse": {
                "type": "object",
                "required": ["found"],
                "properties": {
                    "found": {"type": "boolean"},
                    "taxpayer": {
                        "type": "object",
                        "properties": {
                            "tpin": {"type": "string"},
                            "name": {"type": "string"},
                            "idType": {"type": "string", "nullable": True},
                            "idNumber": {"type": "string", "nullable": True},
                            "brn": {"type": "string", "nullable": True},
                        },
                    },
                },
            },
            "Error": {
                "type": "object",
                "properties": {"code": {"type": "string"}, "message": {"type": "string"}},
            },
            "ZraAuthenticationRequest": {
                "type": "object",
                "required": ["baseUrl", "apiKey", "username", "password"],
                "additionalProperties": False,
                "properties": {
                    "baseUrl": {"type": "string", "format": "uri", "example": "https://zws.zra.org.zm", "description": "HTTPS origin only. Must be reachable from this machine over the approved ZRA network/VPN."},
                    "apiKey": {"type": "string", "writeOnly": True},
                    "username": {"type": "string", "writeOnly": True},
                    "password": {"type": "string", "format": "password", "writeOnly": True},
                },
            },
        },
    },
    "paths": {
        "/zra/authenticate": {
            "post": {
                "tags": ["ZRA Integration"],
                "operationId": "zraAuthenticate",
                "summary": "Authenticate the backend with ZRA",
                "description": "Enter the ZRA UAT HTTPS base URL, API key, username, and password here. The request is accepted only from local loopback during development. The backend uses the credentials to authenticate, returns no secrets or tokens, and keeps the configured client in memory for subsequent UAT lookup tests. Do not use real applicant identifiers.",
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ZraAuthenticationRequest"}}},
                },
                # JavaScript orders integer-like keys numerically: 502 before 503, as Node sends it.
                "responses": {
                    "200": {
                        "description": "ZRA authentication succeeded.",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "authenticated": {"type": "boolean", "example": True},
                                        "message": {"type": "string", "example": "Authenticated with ZRA."},
                                    },
                                },
                            },
                        },
                    },
                    "404": {"description": "UAT operation is disabled or not running on local loopback."},
                    "502": {"description": "ZRA rejected credentials or could not be reached."},
                    "503": {"description": "ZRA configuration or encrypted token storage is unavailable."},
                },
            },
        },
        "/zra/lookup": {
            "post": {
                "tags": ["ZRA Integration"],
                "operationId": "zraUatTaxpayerLookup",
                "summary": "Look up a taxpayer in ZRA UAT",
                "description": "Local development only, served to loopback clients while both UAT flags are enabled. No LOS login is required. Call POST /zra/authenticate first; this request then uses the stored backend token. Use an approved UAT test identifier only.",
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/LookupRequest"}}},
                },
                "responses": {
                    "200": {"description": "Lookup completed; found=false means ZRA did not find the taxpayer.", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/LookupResponse"}}}},
                    "400": {"description": "Invalid lookup input.", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}},
                    "404": {"description": "UAT lookup is disabled or the request is not from local development."},
                    "429": {"description": "Rate limit reached; wait two seconds before retrying."},
                    "502": {"description": "ZRA rejected the request or returned an upstream error."},
                    "503": {"description": "ZRA is not configured."},
                    "504": {"description": "ZRA request timed out."},
                },
            },
        },
        "/zra/application-lookup": {
            "post": {
                "tags": ["ZRA Integration"],
                "operationId": "zraApplicantLookup",
                "summary": "Verify an applicant identifier with ZRA",
                "description": "Accepts NRC, TPIN, passport, or BRN after applicant consent. In local loopback UAT, authenticate first with POST /zra/authenticate and this route reuses that in-memory client; otherwise it uses the encrypted database or server environment configuration. The backend manages ZRA tokens; never send credentials or tokens from the frontend. A found taxpayer includes TPIN and full name for application form population.",
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ApplicationLookupRequest"}}},
                },
                "responses": {
                    "200": {"description": "Lookup completed; found=false means the identifier was not found.", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/LookupResponse"}}}},
                    "400": {"description": "Invalid lookup input or required consent was not provided.", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}},
                    "404": {"description": "Application lookup is disabled."},
                    "429": {"description": "Lookup rate limit reached."},
                    "502": {"description": "ZRA rejected the request or returned an upstream error."},
                    "503": {"description": "ZRA configuration or secure token storage is unavailable."},
                    "504": {"description": "ZRA request timed out."},
                },
            },
        },
    },
}

DOCS_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ZRA UAT Lookup API</title>
  <link rel="stylesheet" href="/api/v1/zra/assets/swagger-ui.css">
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="/api/v1/zra/assets/swagger-ui-bundle.js" nonce="{nonce}"></script>
  <script nonce="{nonce}">
    window.onload = () => SwaggerUIBundle({
      url: '/api/v1/zra/openapi.json',
      dom_id: '#swagger-ui',
      persistAuthorization: false,
      requestInterceptor: (request) => { request.credentials = 'same-origin'; return request; },
    });
  </script>
</body>
</html>"""


@documented("GET", "/api/v1/zra/docs")
def swagger_docs(request):
    require_uat(request)
    nonce = base64.b64encode(secrets.token_bytes(18)).decode()
    response = HttpResponse(DOCS_PAGE.replace("{nonce}", nonce).encode(), content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-store"
    response["Content-Security-Policy"] = f"default-src 'none'; script-src 'self' 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
    return response


@documented("GET", "/api/v1/zra/assets/{asset}")
def swagger_asset(request, asset):
    require_uat(request)
    content_type = SWAGGER_ASSETS.get(asset)
    if not content_type:
        fail(404, "Not found.", "not_found")
    try:
        contents = (Path(_setting("ZRA_SWAGGER_UI_DIR")) / asset).read_bytes()
    except OSError:
        fail(404, "Not found.", "not_found")
    response = HttpResponse(contents, content_type=content_type)
    response["Cache-Control"] = "no-store"
    return response


@documented("GET", "/api/v1/zra/openapi.json")
def open_api_document(request):
    require_uat(request)
    return OPEN_API


@documented("POST", "/api/v1/zra/authenticate")
def authenticate(request):
    require_uat(request)
    value = body(request)

    def given(name, trim):
        field = _field(value, name)
        return (js_trim(field) if trim else field) if isinstance(field, str) else ""

    config = {"baseUrl": given("baseUrl", True), "apiKey": given("apiKey", False), "username": given("username", True), "password": given("password", False)}
    if not config["baseUrl"] or not js_trim(config["apiKey"]) or not config["username"] or not config["password"]:
        fail(400, "Enter the HTTPS base URL, API key, username, and password.", "invalid_input")
    with _uat_lock:
        _uat["client"] = None
    try:
        client = ZraClient(config)
        result = client.authenticate()
    except ZraError as error:
        fail(zra_status(error, lookup=False), str(error), error.code)
    with _uat_lock:
        _uat["client"] = client
    record_audit(request=request, actor=None, action="zra.uat_authenticated", entity_type="integration", entity_id="zra", detail={"authenticated": result["authenticated"]})
    return {"authenticated": True, "message": "Authenticated with ZRA."}


@documented("POST", "/api/v1/zra/lookup")
def lookup(request):
    require_uat(request)
    lookup_type, lookup_value, valid = lookup_input(body(request))
    if not valid:
        fail(400, "Provide a supported lookup type and a value of no more than 100 characters.", "invalid_input")
    if kv.set(RATE_KEY, "1", nx=True, ex=RATE_SECONDS) is None:
        fail(429, "Wait two seconds before making another ZRA lookup.", "zra_rate_limited")
    try:
        with _uat_lock:
            if not _uat["client"]:
                _uat["client"] = configured_client()
            client = _uat["client"]
        result = client.lookup(lookup_type, lookup_value)
    except ZraError as error:
        fail(zra_status(error, lookup=True), str(error), error.code)
    record_audit(request=request, actor=None, action="zra.uat_lookup", entity_type="integration", entity_id="zra", detail={"lookupType": lookup_type, "found": result["found"]})
    return result


@documented("POST", "/api/v1/zra/application-lookup")
def application_lookup(request):
    local_uat = uat_enabled(request)
    if _setting("ZRA_APPLICATION_LOOKUP_ENABLED") is not True and not local_uat:
        fail(404, "ZRA application lookup is not enabled.", "not_found")
    value = body(request)
    if _field(value, "consent") is not True:
        fail(400, "Consent is required before sending an identifier to ZRA.", "zra_consent_required")
    lookup_type, lookup_value, valid = lookup_input(value)
    if not valid:
        fail(400, "Provide NRC, TPIN, passport, or BRN and a value of no more than 100 characters.", "invalid_input")
    if not under_limit(rate_key("zra-applicant", ip_of(request)), APPLICATION_LOOKUP_LIMIT, APPLICATION_LOOKUP_WINDOW_SECONDS):
        fail(429, "Too many ZRA lookups from this connection. Try again later.", "zra_rate_limited")
    try:
        with _uat_lock:
            uat_client = _uat["client"]
        client = uat_client if local_uat and uat_client else configured_client()
        result = client.lookup(lookup_type, lookup_value)
    except ZraError as error:
        fail(zra_status(error, lookup=True), str(error), error.code)
    record_audit(request=request, actor=None, action="zra.applicant_lookup", entity_type="integration", entity_id="zra", detail={"lookupType": lookup_type, "found": result["found"], "consented": True})
    return result


ROUTES = [
    ("GET", "/zra/docs", swagger_docs),
    ("GET", "/zra/assets/:asset", swagger_asset),
    ("GET", "/zra/openapi.json", open_api_document),
    ("POST", "/zra/authenticate", authenticate),
    ("POST", "/zra/lookup", lookup),
    ("POST", "/zra/application-lookup", application_lookup),
]
