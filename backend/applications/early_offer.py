"""A signed lender offer document held against the current approval's terms."""
from configuration.templates import document_kinds
from staff.db import fetch_one, now
from workflow.runtime import case_workflow
from .eligibility import format_number
from .offer_documents import date_value, offer_terms_of
from .products import obj
from .records import application_row, find_application
from .stage_documents import stage_documents_of


def early_offer_check(application_id):
    kind = next((kind for kind in document_kinds() if kind.get("acceptsOffer")), None)
    if not kind:
        return None
    application = find_application(application_id)
    if not application or application["status"] != "approved" or application.get("offerExpiresAt") and date_value(application["offerExpiresAt"]) < now():
        return None
    state = case_workflow(application)["state"]
    if not state or state["type"] != "offer" or not obj(state.get("offer")).get("onAccept"):
        return None
    document = next((entry for entry in reversed(stage_documents_of(application_id)) if entry["kind"] == kind["key"] and entry["done"]), None)
    if not document:
        return None
    row = application_row(fetch_one("SELECT * FROM application_documents WHERE id=%s LIMIT 1", [document["id"]]))
    approved = offer_terms_of(application)
    signed_on = obj(obj(row).get("meta")).get("terms") or {"amount": application["amount"], "tenure": application["tenure"], "total": approved["total"], "older": True}
    matches = signed_on["amount"] == approved["amount"] and signed_on["tenure"] == approved["tenure"]
    def months(value):
        return f"{value:g} {'month' if value == 1 else 'months'}"
    reason = None if matches else f"The signed {document['label'].lower()} was for K{format_number(signed_on['amount'])} over {months(signed_on['tenure'])}; the approval is K{format_number(approved['amount'])} over {months(approved['tenure'])}, so the customer accepts the offer letter instead."
    return {"application": application, "state": state, "document": document, "row": row, "signedOn": signed_on, "approved": approved, "matches": matches, "reason": reason}
