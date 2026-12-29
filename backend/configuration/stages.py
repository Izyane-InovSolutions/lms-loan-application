"""Validation of legacy stage settings (api/_lib/stages.js)."""
import re
import unicodedata

from core.roles import list_roles
from core.security._js import js_string, js_truthy
from staff.inputs import text
from staff.roles import js_length
from workflow.definition import array, obj

PHASES = ("review", "approval", "closing")
STATUSES = ("submitted", "in_review", "info_requested", "pending_approval", "approved", "accepted", "disbursed", "declined", "withdrawn", "expired")


def slug(value):
    normalized = unicodedata.normalize("NFKD", js_string(value if js_truthy(value) else "").lower())
    return re.sub(r"[^a-z0-9]+", "_", normalized).strip("_")[:40]


def unique_key(wanted, taken, fallback):
    base = slug(wanted) or fallback
    key, n = base, 2
    while key in taken:
        key = f"{base}_{n}"
        n += 1
    taken.add(key)
    return key


def validate(value):
    roles = {role["key"] for role in list_roles()}
    labels = {status: text(obj(value.get("labels")).get(status), 40) for status in STATUSES}
    raw_checks = array(value.get("checklist"))
    if len(raw_checks) > 20:
        raise ValueError("The checklist can have at most 20 items.")
    check_keys, checklist = set(), []
    for index, check in enumerate(raw_checks):
        check = obj(check)
        label = text(check.get("label"), 80)
        if js_length(label) < 2:
            raise ValueError(f"Checklist item {index + 1} needs a name.")
        if js_truthy(check.get("key")) and slug(check["key"]) not in check_keys:
            key = slug(check["key"])
            check_keys.add(key)
        else:
            key = unique_key(label, check_keys, "check")
        checklist.append({"key": key, "label": label, "hint": text(check.get("hint"), 200), "requiredToApprove": js_truthy(check.get("requiredToApprove"))})
    stage_ids, phases = set(), {}
    for phase in PHASES:
        raw = array(value.get(phase))
        if len(raw) > 10:
            raise ValueError("Each part of the flow can have at most 10 stages.")
        phases[phase] = []
        for index, stage in enumerate(raw):
            stage = obj(stage)
            label = text(stage.get("label"), 60)
            if js_length(label) < 2:
                raise ValueError(f"Stage {index + 1} needs a name.")
            if js_truthy(stage.get("id")) and slug(stage["id"]) not in stage_ids:
                id = slug(stage["id"])
                stage_ids.add(id)
            else:
                id = unique_key(label, stage_ids, "stage")
            products = [entry for entry in array(stage.get("products")) if entry in ("personal", "business")]
            phases[phase].append({"id": id, "label": label, "description": text(stage.get("description"), 300),
                                  "roles": list(dict.fromkeys(entry for entry in array(stage.get("roles")) if isinstance(entry, str) and entry in roles)),
                                  "checks": list(dict.fromkeys(entry for entry in array(stage.get("checks")) if isinstance(entry, str) and entry in check_keys)),
                                  "products": [] if len(products) == 2 else list(dict.fromkeys(products)),
                                  "differentPerson": phase == "approval" and stage.get("differentPerson") is not False})
    return {"labels": labels, "checklist": checklist, **phases}
