"""Customer-record configuration validation (api/_handlers/settings.js validateKyc)."""
import math
import re

from accounts.kyc_lib import FORM_TARGETS, KYC_ID_TYPES, KYC_PRESET_LABELS, request_url
from core.security._js import js_string, js_truthy
from staff.inputs import js_slice, text
from staff.views.users import js_to_number


def object_value(value):
    return value if isinstance(value, dict) else {}


def lookup_limit(value, fallback):
    if value is None or value == "":
        return fallback
    number = js_to_number(value)
    rounded = math.floor(number + 0.5) if math.isfinite(number) else number
    if not math.isfinite(rounded) or not 1 <= rounded <= 1000:
        raise ValueError("Lookup limits must be between 1 and 1000 an hour.")
    return rounded


def validate(value):
    enabled = js_truthy(value.get("enabled"))
    base = text(value.get("baseUrl"), 500)
    if base:
        request_url({"baseUrl": base}, "", "")
    lookups = {}
    for kind, info in KYC_ID_TYPES.items():
        entry = object_value(object_value(value.get("lookups")).get(kind))
        path = text(entry.get("path"), 500)
        if js_truthy(entry.get("enabled")) and "{id}" not in path:
            raise ValueError(f"The {info['label']} lookup must put {{id}} where the number goes.")
        lookups[kind] = {"enabled": js_truthy(entry.get("enabled")), "method": "POST" if entry.get("method") == "POST" else "GET", "path": path, "body": js_slice(js_string(entry.get("body")) if entry.get("body") is not None else "", 2000)}
    if enabled and not base:
        raise ValueError("Enter the platform’s base URL.")
    if enabled and not any(entry["enabled"] for entry in lookups.values()):
        raise ValueError("Turn on at least one lookup.")

    def mapping(entries, form):
        result = []
        for raw in (entries if isinstance(entries, list) else [])[:60]:
            row = object_value(raw)
            field = js_string(row.get("field")) if js_truthy(row.get("field")) else ""
            path = text(row.get("path"), 200)
            if not field or not path:
                continue
            if field not in FORM_TARGETS[form] and field not in ("contact.mobile", "contact.email"):
                raise ValueError(f"Unknown form field: {field}.")
            tidy = row.get("tidy")
            result.append({"field": field, "path": path, "tidy": tidy if tidy in ("none", "phone", "date", "choice", "upper", "lower") else "none"})
        return result

    other = object_value(value.get("otherContact"))
    policy = other.get("policy") if other.get("policy") in ("none", "fields", "all", "refuse") else "none"
    all_fields = set(FORM_TARGETS["personal"]) | set(FORM_TARGETS["business"])
    fields = other.get("fields") if isinstance(other.get("fields"), list) else []
    timeout = js_to_number(value.get("timeoutSeconds"))
    timeout = timeout if timeout and not math.isnan(timeout) else 10
    timeout = min(max(math.floor(timeout + 0.5) if math.isfinite(timeout) else timeout, 1), 60)
    auth = value.get("authType")
    preset = value.get("preset")
    result = {"enabled": enabled, "preset": preset if isinstance(preset, str) and preset in KYC_PRESET_LABELS else "custom", "baseUrl": base,
              "timeoutSeconds": timeout, "authType": auth if auth in ("none", "apiKey", "bearer", "basic", "oauth") else "none",
              "apiKeyHeader": text(value.get("apiKeyHeader"), 100) or "X-API-Key", "lookups": lookups,
              "mappings": {form: mapping(object_value(value.get("mappings")).get(form), form) for form in ("personal", "business")},
              "limits": {key: lookup_limit(object_value(value.get("limits")).get(key), fallback) for key, fallback in (("perIdPerHour", 5), ("perIpPerHour", 20))},
              "otherContact": {"policy": policy, "fields": [field for field in fields if isinstance(field, str) and field in all_fields] if policy == "fields" else []}}
    for key, limit in (("apiKey", 1000), ("bearerToken", 4000), ("password", 1000), ("clientSecret", 1000)):
        result[key] = None if key in value and value[key] is None else text(value.get(key), limit)
    for key, limit in (("username", 200), ("tokenUrl", 500), ("clientId", 300), ("scope", 300), ("foundPath", 200), ("foundValue", 200), ("recordPath", 200)):
        result[key] = text(value.get(key), limit)
    headers = value.get("headers") if isinstance(value.get("headers"), list) else []
    result["headers"] = [{"name": text(object_value(header).get("name"), 100), "value": text(object_value(header).get("value"), 1000)} for header in headers[:10]]
    result["headers"] = [header for header in result["headers"] if re.fullmatch(r"[A-Za-z0-9-]+", header["name"])]
    return result
