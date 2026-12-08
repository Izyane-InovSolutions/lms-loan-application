"""Legal, valuation and underwriting completeness shared with the case workflow."""
import re

from core.security._js import js_truthy
from staff.views.users import js_to_number
from .collateral import collateral_items, item_label
from .documents import requestable_slots, superseded_documents
from .products import obj

LEGAL_CHECKS = [("title_authenticity", "Title authenticity"), ("ownership", "Ownership verification"), ("encumbrance", "Existing encumbrance check"), ("litigation", "Litigation check"), ("regulatory", "Regulatory check"), ("search_report", "Search report verification")]
LEGAL_DOCUMENT_SLOTS = [("title_deed", "Title deed / ownership document", True), ("search_report", "Search report", True), ("legal_opinion", "Legal opinion", False)]
PROOF = re.compile(r"collateral\.([0-9]+)(?:\.[0-9]+)?\Z")


def reviewable_documents(documents):
    replaced = superseded_documents(documents)
    return [document for document in documents if PROOF.fullmatch(document["slot"]) and document["source"] != "system" and document["id"] not in replaced and not document.get("supersededBy")]


def proofs_of_item(documents, index):
    return [document for document in reviewable_documents(documents) if int(PROOF.fullmatch(document["slot"])[1]) == index]


def legal_outstanding(application, documents, catalog):
    checks = obj(obj(application).get("verifications"))
    entries = [{"label": f"Collateral {index + 1}: {item_label(item, catalog)}", "check": obj(checks.get("collateral")).get(str(index))} for index, item in enumerate(collateral_items(obj(application).get("data")))]
    entries += [{"label": document["label"], "check": obj(checks.get("documents")).get(document["id"])} for document in reviewable_documents(documents)]
    return {"unchecked": [entry["label"] for entry in entries if not js_truthy(entry["check"])], "issues": [{"label": entry["label"], "note": obj(entry["check"]).get("note")} for entry in entries if obj(entry["check"]).get("status") == "issue"]}


def describe_outstanding(outstanding):
    unchecked, issues, parts = outstanding["unchecked"], outstanding["issues"], []
    if issues:
        parts.append(("an issue is" if len(issues) == 1 else f"{len(issues)} issues are") + " recorded (" + ", ".join(issue["label"] for issue in issues) + ")")
    if unchecked:
        parts.append(("1 item isn’t" if len(unchecked) == 1 else f"{len(unchecked)} items aren’t") + " verified yet (" + ", ".join(unchecked) + ")")
    return ", and ".join(parts)


def valuation_hold(application, catalog, settings=None):
    if obj(settings).get("requireValuation") is False:
        return None
    unvalued = [f"Collateral {index + 1}: {item_label(item, catalog)}" for index, item in enumerate(collateral_items(obj(application).get("data"))) if not js_to_number(obj(obj(obj(application).get("valuations")).get(str(index))).get("marketValue")) > 0]
    return ("a valuation of" if len(unvalued) == 1 else "valuations of") + " " + ", ".join(unvalued) if unvalued else None


def approval_hold(application, documents, catalog, settings=None):
    parts = [valuation_hold(application, catalog, settings)]
    if obj(settings).get("requireLegalReview") is not False:
        outstanding = legal_outstanding(application, documents, catalog)
        if outstanding["unchecked"] or outstanding["issues"]:
            parts.append("legal sign-off: " + describe_outstanding(outstanding))
    return "; and ".join(filter(None, parts)) or None


def legal_documents_of(record):
    return {**{key: {"label": label, "required": required, "documentId": None} for key, label, required in LEGAL_DOCUMENT_SLOTS}, **obj(obj(record).get("documents"))}


def required_documents_for(application, documents, product):
    required = {entry["slot"] for entry in requestable_slots(product, obj(application).get("data")) if entry.get("required") and not re.match(r"^(collateral|valuation|legal)\.", entry["slot"])}
    replaced = superseded_documents(documents)
    return [document for document in documents if document["slot"] in required and document["source"] != "system" and document["id"] not in replaced and not document.get("supersededBy")]


def valuation_of(application, item, index, catalog):
    valuation = obj(obj(application.get("valuations")).get(str(index)))
    positive = js_to_number(valuation.get("marketValue")) > 0
    earlier = positive and js_truthy(valuation.get("valuedOn")) and not js_truthy(valuation.get("method")) and not js_truthy(valuation.get("reportId"))
    missing = [] if earlier else [text for condition, text in ((not js_truthy(valuation.get("reportId")), "the valuation report"), (not positive, "the market value"), (not js_truthy(valuation.get("valuedOn")), "the valuation date")) if condition]
    return {"index": index, "label": f"Collateral {index + 1}: {item_label(item, catalog)}", "complete": not missing, "missing": missing, **({"earlier": True} if earlier else {})}


def legal_of(application, item, index, catalog, documents):
    verifications = obj(application.get("verifications"))
    record = obj(obj(verifications.get("legal")).get(str(index)))
    missing = [document["label"] for document in legal_documents_of(record).values() if document.get("required") and not document.get("documentId")]
    missing += [label for key, label in LEGAL_CHECKS if not obj(obj(record.get("checks")).get(key)).get("done")]
    earlier = bool(missing) and obj(obj(verifications.get("collateral")).get(str(index))).get("status") == "verified" and not any(obj(obj(verifications.get("documents")).get(document["id"])).get("status") == "issue" for document in proofs_of_item(documents, index))
    return {"index": index, "label": f"Collateral {index + 1}: {item_label(item, catalog)}", "complete": earlier or not missing, "missing": [] if earlier else missing, **({"earlier": True} if earlier else {})}


def asset_hold_parts(sections, settings, only=None):
    parts = []
    for section, option, label, excluded in (("valuation", "requireValuation", "valuation", "legal"), ("legal", "requireLegalReview", "legal verification", "valuation")):
        if obj(settings).get(option) is not False and only != excluded:
            parts += [f"{entry['label']} {label} ({', '.join(entry['missing'])})" for entry in sections[section] if not entry["complete"]]
    return parts


def asset_hold(application, catalog, settings=None, *, only=None, documents=None):
    items = collateral_items(application.get("data"))
    sections = {"valuation": [valuation_of(application, item, index, catalog) for index, item in enumerate(items)], "legal": [legal_of(application, item, index, catalog, documents or []) for index, item in enumerate(items)]}
    return "; ".join(asset_hold_parts(sections, settings, only)) or None


def underwriting_status(application, documents, product, catalog, settings=None):
    items, checks = collateral_items(application.get("data")), obj(obj(application.get("verifications")).get("documents"))
    valuation = [valuation_of(application, item, index, catalog) for index, item in enumerate(items)]
    legal = [legal_of(application, item, index, catalog, documents) for index, item in enumerate(items)]
    verified = [{"id": document["id"], "label": document["label"], "status": obj(checks.get(document["id"])).get("status") if obj(checks.get(document["id"])).get("status") in ("verified", "issue") else "unchecked"} for document in required_documents_for(application, documents, product)]
    parts = asset_hold_parts({"valuation": valuation, "legal": legal}, settings)
    unverified = [document for document in verified if document["status"] != "verified"]
    if unverified:
        parts.append("verification of " + ", ".join(document["label"] + (" (issue found)" if document["status"] == "issue" else "") for document in unverified))
    return {"valuation": valuation, "legal": legal, "documents": verified, "complete": not parts, "hold": "; ".join(parts) or None}
