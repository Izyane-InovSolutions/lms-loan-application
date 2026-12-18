"""Customer application summaries (api/_handlers/applications.js myApplications)."""
import functools
import json
import logging
from pathlib import Path

from core.contract import documented
from core.json import camelize
from core.rbac import require_user
from core.security._js import js_string, js_truthy
from core.settings_store import get_setting
from staff.db import fetch_all
from staff.views.users import js_to_number
from integrations.effective import products_in_force
from .lms import get_lms
from .terms import summarize_terms
from .products import build_products

log = logging.getLogger(__name__)
_MISSING = object()


@functools.lru_cache(maxsize=1)
def vocabulary():
    return json.loads(Path(__file__).with_name("vocabulary.json").read_text(encoding="utf-8"))


def product_names(stored):
    """The name projection of buildProducts; retired products still name old cases."""
    return {product["id"]: product.get("name") for product in build_products(stored)}


def names_in_force():
    return {product["id"]: product.get("name") for product in products_in_force()}


def summary(application, names):
    status = vocabulary()["statuses"].get(application["status"], {})
    terms = application.get("terms")
    term_summary = summarize_terms(terms) if js_truthy(terms) else None
    frequency = terms.get("frequency") if isinstance(terms, dict) else None
    product = names.get(application.get("productId"), _MISSING)
    if product is _MISSING:
        product = names.get(application.get("loanType"), vocabulary()["products"][0]["name"])
    result = {key: application.get(key) for key in ("id", "reference", "loanType", "amount", "tenure", "totalRepayable", "monthlyInstalment", "status", "submittedAt", "decidedAt")}
    result.update({"productName": product, "repaymentFrequency": frequency if application.get("approvedAmount") is not None and js_truthy(frequency) else "monthly",
                   "infoRequest": application.get("infoRequest") if application["status"] == "info_requested" else None,
                   "offer": None, "canWithdraw": application["status"] in vocabulary()["withdrawable"]})
    if "customer" in status:
        result["statusLabel"] = status["customer"]
    if application["status"] == "approved" and js_truthy(application.get("offerExpiresAt")):
        result["statusDetail"] = "Review and accept your offer to go ahead."
        result["offer"] = {"amount": application["approvedAmount"] if application.get("approvedAmount") is not None else application.get("amount"),
                           "tenure": application["approvedTenure"] if application.get("approvedTenure") is not None else application.get("tenure"),
                           "monthlyInstalment": application.get("monthlyInstalment"), "totalRepayable": application.get("totalRepayable"), "expiresAt": application["offerExpiresAt"]}
        if term_summary is not None:
            result["offer"].update({"frequency": frequency, "totalCharges": term_summary["totalCharges"], "netDisbursed": term_summary["netDisbursed"]})
    elif "customerDetail" in status:
        result["statusDetail"] = status["customerDetail"]
    return result


def legacy_applications(email, known):
    lms = get_lms()
    if lms is None:
        return []
    try:
        rows = lms.list_by_email(email)
        answer = []
        for row in rows:
            if row.get("name") in known:
                continue
            result = {"loanType": "business" if "business" in js_string(row.get("application_type") or "").lower() else "personal",
                      "amount": js_to_number(row.get("amount")) or None, "tenure": js_to_number(row.get("tenure")) or None,
                      "status": row.get("loan_application_status") or row.get("status") or "Submitted", "submittedAt": row.get("application_date") or row.get("creation") or None}
            if "name" in row:
                result["reference"] = row["name"]
            answer.append(result)
        return answer
    except Exception as error:
        log.warning("[lms] could not list legacy applications: %s", error)
        return []


@documented("GET", "/api/v1/me/applications")
def list_mine(request):
    viewer = require_user(request, roles=["customer"])
    rows = [camelize(row) for row in fetch_all("SELECT * FROM applications WHERE customer_id = %s OR applicant_email = %s ORDER BY submitted_at DESC", [viewer["id"], viewer["email"]])]
    known = {row["lmsReference"] for row in rows if js_truthy(row.get("lmsReference"))}
    names = names_in_force()
    return {"applications": [summary(row, names) for row in rows], "earlier": legacy_applications(viewer["email"], known)}


@documented("GET", "/api/v1/me/applications/{id}")
def read_mine(request, id):
    from .records import application_row, find_visible_application
    from .files import customer_offer_documents
    from .stage_documents import is_offer_document, stage_documents_of
    from .early_offer import early_offer_check
    from staff.db import fetch_one
    from workflow.runtime import case_workflow
    from workflow.definition import state_documents
    viewer = require_user(request, roles=["customer"])
    application = find_visible_application(viewer, id)
    rows = fetch_all('SELECT id,at,type,to_status AS "toStatus",message,detail FROM application_events WHERE application_id=%s AND visible_to_customer=true ORDER BY id DESC', [application["id"]])
    events = [{**{key: value for key, value in event.items() if key != "detail"}, "message": (event.get("detail") or {}).get("customerMessage") or event["message"]} for event in rows]
    documents = fetch_all('SELECT id,label,filename,created_at AS "createdAt",source FROM application_documents WHERE application_id=%s ORDER BY created_at ASC', [application["id"]])
    offer_documents = customer_offer_documents(application)
    decision = fetch_one("SELECT conditions FROM appraisals WHERE application_id=%s AND verdict='approve' ORDER BY created_at DESC LIMIT 1", [application["id"]])
    result = summary(application, names_in_force())
    if result["offer"]:
        result["offer"].update({"conditions": (decision or {}).get("conditions") or None, "requireSignature": get_setting("offers")["requireSignature"]})
        flow, state = (case_workflow(application)[key] for key in ("flow", "state"))
        early = early_offer_check(application["id"])
        result["offer"]["byStaff"] = state["type"] == "offer" and (not any(is_offer_document(entry["kind"]) for entry in state_documents(state, flow["definition"])) or bool(early and early["matches"]))
    keys = ("id", "kind", "label", "stageLabel", "required", "requiresSignature", "status", "done", "sentAt", "signedDocumentId", "uploadedAt", "receivedAt")
    stage_documents = [{key: document[key] for key in keys} for document in stage_documents_of(application["id"]) if not document["offer"]]
    return {"application": result, "events": events, "documents": [document for document in documents if document["source"] != "system"], "offerDocuments": offer_documents, "stageDocuments": stage_documents}


ROUTES = [("GET", "/me/applications", list_mine), ("GET", "/me/applications/:id", read_mine)]
