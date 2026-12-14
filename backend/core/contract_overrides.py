"""Pure OpenAPI overlays for owner-approved differences; shared with the HTTP harness."""
import copy

ERROR = {"$ref": "#/components/schemas/Error"}


def apply_parser_errors(schema, source=None):
    """#14: every API write can fail JSON parsing before its handler runs."""
    source = source or schema
    for path, item in schema.get("paths", {}).items():
        if not path.startswith("/api/"):
            continue
        for method in ("post", "put", "patch", "delete"):
            operation = item.get(method)
            if not operation:
                continue
            responses = operation.setdefault("responses", {})
            for status, code in (("400", "invalid_json"), ("413", "too_large")):
                response = copy.deepcopy(responses.get(status, {}))
                ref = response.get("$ref", "")
                if ref.startswith("#/components/responses/"):
                    name = ref.rsplit("/", 1)[1]
                    response = copy.deepcopy(schema.get("components", {}).get("responses", {}).get(name)
                                             or source.get("components", {}).get("responses", {}).get(name) or {})
                description = response.get("description", "")
                response["description"] = (description + f"\n\nDjango fix #14: parser errors use `{code}` and `Cache-Control: no-store`, superseding Node's parser body/headers.").strip()
                response.setdefault("headers", {})["Cache-Control"] = {"description": "API errors are not cached.", "schema": {"type": "string", "enum": ["no-store"]}}
                media = response.setdefault("content", {}).setdefault("application/json", {})
                original = media.get("schema")
                media["schema"] = copy.deepcopy(ERROR) if not original or original == ERROR or status == "413" else {"anyOf": [original, copy.deepcopy(ERROR)]}
                responses[status] = response
    return schema


def branding_version_operation(operation):
    """#17 (stale branding): GET /api/v1/branding's version, ETag, no-cache and 304."""
    operation["description"] = operation.get("description", "") + "\n\nDjango fix #17 (stale branding): the body adds `version`, a fingerprint of everything else in it; the response carries `ETag: \"<version>\"` and `Cache-Control: no-cache`; a request whose If-None-Match matches gets 304 with no body. The SPA stores the version with its cached branding and sends it back."
    operation["responses"]["200"] = {
        "description": "Public branding, with its content version.",
        "headers": {
            "ETag": {"description": "`\"<version>\"`.", "schema": {"type": "string"}},
            "Cache-Control": {"description": "`no-cache`: always revalidate.", "schema": {"type": "string", "enum": ["no-cache"]}},
        },
        "content": {"application/json": {"schema": {"allOf": [
            {"$ref": "#/components/schemas/BrandingPublic"},
            {"type": "object", "required": ["version"], "properties": {"version": {"type": "string", "description": "16 hex characters; changes whenever the name, logo, contacts or theme do.", "example": "3f9a1c0b7d2e4a55"}}},
        ]}}},
    }
    operation["responses"]["304"] = {
        "description": "Not modified: If-None-Match matched the current ETag (Django fix #17).",
        "headers": {"ETag": {"schema": {"type": "string"}}, "Cache-Control": {"schema": {"type": "string", "enum": ["no-cache"]}}},
    }


DRAFT_WRITES = {("POST", "/api/draft"), ("PUT", "/api/draft"), ("POST", "/api/draft/documents"), ("POST", "/api/otp/verify")}
BUSY = "`busy`: the draft was being written by another request for longer than the wait budget; nothing was changed, retry (Django fix #18)."


def draft_busy_operation(operation):
    """#18 (concurrent uploads): draft writes are serialized, so a write that waits too long is refused with 503 `busy`."""
    operation["description"] = operation.get("description", "") + "\n\nDjango fix #18 (concurrent uploads): every write to a draft record is serialized by a per-draft Redis lock and an optimistic WATCH/MULTI transaction, so simultaneous uploads, autosaves and verification never drop one another's document references; saves keep the documents already stored. A write that cannot get the lock within its wait budget answers 503 `busy` and changes nothing."
    responses = operation.setdefault("responses", {})
    existing = responses.get("503")
    if existing:
        existing["description"] = existing.get("description", "") + f"\n\nOr {BUSY}"
    else:
        responses["503"] = {"description": BUSY, "content": {"application/json": {"schema": copy.deepcopy(ERROR)}}}
