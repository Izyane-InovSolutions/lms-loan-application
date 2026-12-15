"""Offer conditions as the approver's checklist (src/domain/conditions.js)."""
import re
from core.security._js import js_string, js_truthy
from staff.inputs import js_slice
from .products import obj


def parse_conditions(value):
    lines = [re.sub(r"^\s*(?:[-*•]|[0-9]+[.)])\s*", "", line).strip() for line in re.split(r"\n|;\s+", js_string(value if js_truthy(value) else ""))]
    lines = [line for line in lines if len(line.encode("utf-16-le")) // 2 >= 3][:20]
    return [{"id": f"c{index + 1}", "text": js_slice(line, 300), "met": False, "note": None, "by": None, "byName": None, "at": None} for index, line in enumerate(lines)]


def conditions_of(application):
    value = obj(obj(application).get("checks")).get("conditions")
    return value if isinstance(value, list) else []


def open_conditions(application):
    return [condition for condition in conditions_of(application) if not js_truthy(condition.get("met"))]
