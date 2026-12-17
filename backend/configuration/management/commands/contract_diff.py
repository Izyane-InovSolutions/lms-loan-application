"""Compares the schema Django serves (drf-spectacular) with the reviewed contract
(contract/openapi.node.yaml), operation by operation, and fails on any difference that is not
an approved annotation.

    python manage.py contract_diff            # report; exit 1 on an unapproved difference
    python manage.py contract_diff --json     # the same, machine-readable

Checked for every operation: that it exists on both sides (169), and its operationId, tags,
parameters, request body, responses (status codes, headers, content schemas) and security.
Operations Node never had are compared in the same way, with contract/openapi.django.yaml.
Every component the operations reference must equal the contract's. The only differences
allowed are text the Django port appends to a description to state an approved fix (#4, #13,
#15, #16) or something it adds to a Node operation ("Django addition:"), which are listed as
annotations.
"""
import json
import re

from django.core.management.base import BaseCommand, CommandError

from core.contract import additions, contract
from core.schema import RouteSchemaGenerator

METHODS = ("get", "put", "post", "delete", "patch", "head", "options", "trace")
COMPARED = ("operationId", "tags", "parameters", "requestBody", "responses", "security", "deprecated")
FIX_MARKERS = ("Django fix #", "Django addition:", "Django keep-or-fix #", "keep-or-fix #4", "approved fix #")


def operations(schema):
    found = {}
    for path, item in (schema.get("paths") or {}).items():
        shared = item.get("parameters") or []
        for method in METHODS:
            if method in item:
                operation = dict(item[method])
                if shared:
                    own = {(p.get("name"), p.get("in")) for p in operation.get("parameters", [])}
                    operation["parameters"] = [p for p in shared if (p.get("name"), p.get("in")) not in own] + operation.get("parameters", [])
                found[(method.upper(), path)] = operation
    return found


def normalise(value, components=None):
    """Equal when OpenAPI means the same: `$ref`s to shared responses and parameters resolved,
    parameters and enums order-insensitive, `required: false` dropped (the default), and no
    `security` the same as `security: []` (neither document declares a global requirement).
    Description text is compared separately (see `descriptions`)."""
    components = components or {}
    if isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str) and ref.startswith(("#/components/responses/", "#/components/parameters/")):
            section, name = ref.split("/")[2:4]
            target = components.get(section, {}).get(name)
            if target is not None:
                return normalise(target, components)
        out = {}
        for key, entry in value.items():
            if key == "description" and isinstance(entry, str):
                continue
            if key == "required" and entry is False:
                continue
            if key == "enum" and isinstance(entry, list):
                out[key] = sorted(entry, key=json.dumps)
                continue
            out[key] = normalise(entry, components)
        return out
    if isinstance(value, list):
        items = [normalise(entry, components) for entry in value]
        if all(isinstance(entry, dict) and "name" in entry and "in" in entry for entry in items):
            return sorted(items, key=lambda entry: (entry["in"], entry["name"]))
        return items
    return value


STANDALONE = ("/api/otp/", "/api/draft", "/api/ai/")
# Operations whose responses an approved fix changes as a whole (the contract keeps Node's).
APPROVED_OPERATIONS = {("GET", "/api/v1/branding"): "#17"}
ERROR_REF = {"$ref": "#/components/schemas/Error"}


def without_approved(path, status, response, original):
    """`response` with what an approved fix adds taken out, and the fix's number (or None).

    #14: malformed or oversized JSON is `{code, message}` with Cache-Control: no-store on every
    route that reads a body, so 400/413 gain that header, a 413 is `Error`, and a 400 that had its
    own schema becomes `anyOf: [that schema, Error]`. #4: a cross-origin write to a standalone
    endpoint is refused with 403 `cross_origin`."""
    if status == "403" and original is None and path.startswith(STANDALONE):
        return None, "#4"
    if status not in ("400", "413"):
        return response, None
    if not isinstance(response, dict):
        return response, None
    headers = dict(response.get("headers") or {})
    if "Cache-Control" not in headers:
        return response, None
    if original is None:
        return None, "#14"
    headers.pop("Cache-Control")
    trimmed = {key: entry for key, entry in response.items() if key != "headers"}
    if headers:
        trimmed["headers"] = headers
    schema = ((trimmed.get("content") or {}).get("application/json") or {}).get("schema")
    theirs = (((original.get("content") or {}) if isinstance(original, dict) else {}).get("application/json") or {}).get("schema")
    if theirs is not None and schema is not None and schema != theirs:
        if (isinstance(schema, dict) and schema.get("anyOf") == [theirs, ERROR_REF]) or (status == "413" and schema == ERROR_REF):
            trimmed = {**trimmed, "content": {**trimmed["content"], "application/json": {**trimmed["content"]["application/json"], "schema": theirs}}}
    return trimmed, "#14"


def descriptions(value, at=""):
    """Every description string under `value`, keyed by its location."""
    found = {}
    if isinstance(value, dict):
        for key, entry in value.items():
            if key == "description" and isinstance(entry, str):
                found[at or "."] = entry
            else:
                found.update(descriptions(entry, f"{at}/{key}"))
    elif isinstance(value, list):
        for index, entry in enumerate(value):
            found.update(descriptions(entry, f"{at}/{index}"))
    return found


def approved(django_text, contract_text):
    """Text the port appends to a contract description to state an approved fix."""
    if contract_text is None:
        return any(marker in django_text for marker in FIX_MARKERS)
    return django_text.startswith(contract_text) and any(marker in django_text[len(contract_text):] for marker in FIX_MARKERS)


class Command(BaseCommand):
    help = "Diff the served OpenAPI schema against contract/openapi.node.yaml."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="Print the report as JSON.")

    def handle(self, *args, **options):
        served = RouteSchemaGenerator().get_schema(request=None, public=True)
        reference = contract()
        added, ours = operations(additions()), operations(served)
        theirs = {**operations(reference), **added}
        served_components = served.get("components") or {}
        contract_components = {**reference["components"], "schemas": {**reference["components"]["schemas"], **additions()["components"]["schemas"]}}
        report = {"operations": {"contract": len(set(theirs) - set(added)), "django": len(set(ours) - set(added)), "djangoOnly": len(added)}, "missing": sorted(f"{m} {p}" for m, p in set(theirs) - set(ours)),
            "extra": sorted(f"{m} {p}" for m, p in set(ours) - set(theirs)), "different": [], "annotations": [], "components": []}
        for key in sorted(set(ours) & set(theirs)):
            mine, original = ours[key], theirs[key]
            label = f"{key[0]} {key[1]}"
            for field in COMPARED:
                left, right = mine.get(field), original.get(field)
                if field == "security":
                    left, right = left or [], right or []
                if field == "responses":
                    left, right = dict(left or {}), right or {}
                    for status in list(left):
                        original_response = right.get(status)
                        if isinstance(original_response, dict) and "$ref" in original_response:
                            original_response = contract_components.get("responses", {}).get(original_response["$ref"].split("/")[-1])
                        trimmed, fix = without_approved(key[1], status, left[status], original_response)
                        if fix:
                            report["annotations"].append({"operation": label, "at": f"/responses/{status} (approved {fix})"})
                            if trimmed is None:
                                del left[status]
                            else:
                                left[status] = trimmed
                if normalise(left, served_components) != normalise(right, contract_components):
                    if field == "responses" and key in APPROVED_OPERATIONS:
                        report["annotations"].append({"operation": label, "at": f"/responses (approved {APPROVED_OPERATIONS[key]})"})
                        continue
                    report["different"].append({"operation": label, "field": field})
            mine_text, original_text = descriptions({f: mine.get(f) for f in ("description", "summary", "parameters", "requestBody", "responses")}), \
                descriptions({f: original.get(f) for f in ("description", "summary", "parameters", "requestBody", "responses")})
            for where, text in mine_text.items():
                if text == original_text.get(where):
                    continue
                if re.match(r"/responses/(400|413)/headers/Cache-Control$", where) or (where.startswith("/responses/403") and "cross_origin" in text):
                    continue  # the #14 header and the #4 response, counted above
                if key in APPROVED_OPERATIONS and where.startswith("/responses"):
                    continue  # rewritten by the approved fix, counted above
                entry = {"operation": label, "at": where}
                (report["annotations"] if approved(text, original_text.get(where)) else report["different"]).append({**entry, "field": "description"} if not approved(text, original_text.get(where)) else entry)
            for where in set(original_text) - set(mine_text):
                report["different"].append({"operation": label, "field": "description", "at": where})
            if normalise(mine.get("summary")) != normalise(original.get("summary")) and mine.get("summary") != original.get("summary"):
                report["different"].append({"operation": label, "field": "summary"})
        for section, entries in (served.get("components") or {}).items():
            for name, definition in entries.items():
                original = contract_components.get(section, {}).get(name)
                if original is None:
                    report["components"].append(f"{section}/{name}: not in the contract")
                elif normalise(definition) != normalise(original):
                    report["components"].append(f"{section}/{name}: differs")
                else:
                    for where, text in descriptions(definition).items():
                        if text != descriptions(original).get(where) and not approved(text, descriptions(original).get(where)):
                            report["components"].append(f"{section}/{name}{where}: description differs")
        failed = bool(report["missing"] or report["extra"] or report["different"] or report["components"])
        if options["json"]:
            self.stdout.write(json.dumps(report, indent=2))
        else:
            counts = report["operations"]
            self.stdout.write(f"Operations: contract {counts['contract']}, Django {counts['django']}, matched {len(set(ours) & set(theirs) - set(added))}")
            self.stdout.write(f"Django only (contract/openapi.django.yaml): {', '.join(f'{m} {p}' for m, p in sorted(added))}")
            for heading in ("missing", "extra", "different", "components"):
                for entry in report[heading]:
                    self.stdout.write(f"  {heading}: {entry}")
            self.stdout.write(f"Approved annotations (description text stating an approved fix): {len(report['annotations'])}")
            for entry in report["annotations"]:
                self.stdout.write(f"  {entry['operation']} {entry['at']}")
        if failed:
            raise CommandError("The served schema differs from the contract.")
        self.stdout.write(self.style.SUCCESS("The served schema matches the contract."))
