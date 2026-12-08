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
