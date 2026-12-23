"""OpenAPI components shared by every endpoint (backend/contract/openapi.base.yaml). Plain data,
imported by settings, so nothing Django-related is imported here."""

# Copied from backend/contract/openapi.base.yaml so the Django schema has the same shapes.
ERROR_SCHEMA = {
    "type": "object",
    "required": ["code", "message"],
    "additionalProperties": True,
    "properties": {
        "code": {
            "type": "string",
            "nullable": True,
            "description": "Stable machine-readable reason, e.g. `unauthenticated`, `forbidden`, `not_found`, `stale`.",
        },
        "message": {"type": "string", "description": "Human-readable message shown to the user."},
    },
}
OK_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean", "enum": [True]}}}

SECURITY_SCHEMES = {
    "sessionCookie": {
        "type": "apiKey",
        "in": "cookie",
        "name": "los_session",
        "description": "Session cookie set by POST /api/v1/auth/login (staff) or the customer sign-in. HttpOnly, SameSite=Lax.",
    },
    "draftToken": {
        "type": "http",
        "scheme": "bearer",
        "description": "`Authorization: Bearer <draft token>` from POST /api/otp/verify, for the applicant's saved draft (/api/draft*, /api/ai/*).",
    },
    "cronBearer": {
        "type": "http",
        "scheme": "bearer",
        "description": "`Authorization: Bearer <CRON_SECRET>`, for the scheduled maintenance endpoint only. Blocked from outside by nginx/Caddy.",
    },
}


def _error_response(description):
    return {"description": description, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}


RESPONSES = {
    "BadRequest": _error_response("The input is not valid."),
    "Unauthenticated": _error_response("Not signed in (`code: unauthenticated`)."),
    "Forbidden": _error_response("Signed in but not allowed (`forbidden`, `two_factor_setup_required`, `cross_origin`)."),
    "NotFound": _error_response("Not found (`not_found`)."),
    "Conflict": _error_response("Changed by someone else, or not allowed in the current state (`stale`, …)."),
    "TooManyRequests": _error_response("Rate limited (`rate_limited`)."),
    "ServerError": _error_response("Unexpected failure (`server_error`)."),
}

APPEND_COMPONENTS = {
    "schemas": {"Error": ERROR_SCHEMA, "Ok": OK_SCHEMA},
    "securitySchemes": SECURITY_SCHEMES,
    "responses": RESPONSES,
}
