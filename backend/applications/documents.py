"""Document slots, requirements and supersession (src/config/applications.js)."""
import datetime as dt
import re

from core.security._js import js_truthy
from .applicant_rules import PASSPORT_DOCUMENT, present_documents
from .products import build_products, defaults, obj

DIRECTOR = re.compile(r"director\.([0-9]+)\.(nrc|passportPhoto)\Z")
COLLATERAL = re.compile(r"collateral\.([0-9]+)(?:\.([0-9]+))?\Z")
VALUATION = re.compile(r"valuation\.([0-9]+)\Z")
REPLACEABLE = ("applicant", "info_response", "staff")


def as_product(product):
    if isinstance(product, str):
        return next((entry for entry in build_products() if entry["id"] == product), build_products()[0])
    return product if js_truthy(product) else build_products()[0]


def is_valuation_slot(slot):
    return bool(VALUATION.fullmatch(slot))


def is_collateral_proof_slot(slot, pledged):
    match = COLLATERAL.fullmatch(slot)
    return bool(match and int(match[1]) < pledged)


def describe_slot(product, slot):
    director, valuation, collateral = DIRECTOR.fullmatch(slot), VALUATION.fullmatch(slot), COLLATERAL.fullmatch(slot)
    if director:
        nrc = director[2] == "nrc"
        return {"slot": slot, "label": f"Director {int(director[1]) + 1} " + ("NRC" if nrc else "passport photo"), "required": True, "docType": "directorNrc" if nrc else "directorPassportPhoto"}
    if valuation:
        return {"slot": slot, "label": f"Collateral {int(valuation[1]) + 1} valuation report", "required": False, "docType": "valuation"}
    if collateral:
        number = "" if collateral[2] is None else f" {int(collateral[2]) + 1}"
        return {"slot": slot, "label": f"Collateral {int(collateral[1]) + 1} proof{number}", "required": False, "docType": "collateral"}
    product = as_product(product)
    if slot == PASSPORT_DOCUMENT["slot"]:
        nrc = next((entry for entry in product["documents"] if entry["slot"] == "nrcCopy"), {})
        return {**PASSPORT_DOCUMENT, "required": js_truthy(nrc.get("required"))}
    own = next((entry for entry in product["documents"] if entry["slot"] == slot), None)
    if own is not None:
        return {"slot": slot, "label": own["label"], "required": js_truthy(own.get("required")), "docType": own["docType"], "description": own.get("description") or ""}
    known = next((entry for entries in defaults()["documentCatalogue"].values() for entry in entries if entry["slot"] == slot), None)
    return {"slot": slot, "label": known["label"] if known else slot, "required": False, "docType": known["docType"] if known else "custom" if slot.startswith("custom.") else slot}


def slot_from_draft_path(path):
    match = re.fullmatch(r"(?:personal|business)\.documents\.(.+)", path)
    if not match:
        return None 
    director = re.fullmatch(r"directorUploads\.([0-9]+)\.(nrc|passportPhoto)", match[1])
    return f"director.{director[1]}.{director[2]}" if director else match[1]


def director_slots(product, data):
    directors = obj(obj(data).get("directorInfo")).get("directors")
    count = len(directors) if as_product(product)["form"] == "business" and isinstance(directors, (list, str)) else 0
    return [f"director.{index}.{slot}" for index in range(count) for slot in ("nrc", "passportPhoto")]


def required_slots(product, data):
    shown = present_documents(as_product(product), data)
    return [entry["slot"] for entry in shown if js_truthy(entry.get("required")) and not js_truthy(entry.get("skipped"))] + director_slots(product, data)


def requestable_slots(product, data):
    product = as_product(product)
    pledged = obj(obj(data).get("collateral")).get("items")
    collateral = [f"collateral.{index}" for index in range(len(pledged))] if isinstance(pledged, list) else []
    passport = [PASSPORT_DOCUMENT["slot"]] if any(entry["slot"] == PASSPORT_DOCUMENT["slot"] for entry in present_documents(product, data)) else []
    return [describe_slot(product, slot) for slot in [entry["slot"] for entry in product["documents"]] + passport + director_slots(product, data) + collateral]


def superseded_documents(documents):
    newest = {}
    def timestamp(value):
        if isinstance(value, dt.datetime):
            return value.timestamp()
        if value is None:
            return 0
        try:
            return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except (ValueError, AttributeError):
            return float("nan")
    for document in documents:
        if (document.get("source") or "applicant") not in REPLACEABLE:
            continue
        seen = newest.get(document.get("slot"))
        if seen is None or timestamp(document.get("createdAt")) >= timestamp(seen.get("createdAt")):
            newest[document.get("slot")] = document
    return {document["id"]: newest[document.get("slot")]["id"] for document in documents if document.get("slot") in newest and newest[document.get("slot")] is not document and (document.get("source") or "applicant") in REPLACEABLE}


def current_documents(documents):
    replaced = superseded_documents(documents)
    return [document for document in documents if document["id"] not in replaced]
