"""A signed lender offer document held against the current approval's terms (api/_lib/earlyOffer.js).

The lender's own offer document (Settings → Documents, "This is our offer letter") can go out
before approval. Once it is done and the case waits at the offer on the terms it showed,
whoever holds the case accepts the offer from it (POST /applications/:id/offer/accept-signed):
always by hand, never on its own. When the terms changed, the offer goes ahead as usual.
"""
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from configuration.templates import document_kinds
from core.security._js import js_string
from staff.db import execute, fetch_one, now
from workflow.runtime import case_workflow
from .offer_documents import date_value, offer_terms_of
from .products import obj
from .records import add_event, application_row, find_application
from .stage_documents import stage_documents_of, update_document_meta


def kwacha(value):
    """`K${Number(value).toLocaleString('en-US', { maximumFractionDigits: 2 })}`."""
    rounded = Decimal(repr(float(value))).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    text = format(rounded, ",f")
    return "K" + (text.rstrip("0").rstrip(".") if "." in text else text)


def months(value):
    return f"{js_string(value)} {'month' if value == 1 else 'months'}"


def describe_terms(terms):
    return f"{kwacha(terms['amount'])} over {months(terms['tenure'])} ({kwacha(terms['total'])} to repay)"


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
    reason = None if matches else f"The signed {document['label'].lower()} was for {kwacha(signed_on['amount'])} over {months(signed_on['tenure'])}; the approval is {kwacha(approved['amount'])} over {months(approved['tenure'])}, so the customer accepts the offer letter instead."
    return {"application": application, "state": state, "document": document, "row": row, "signedOn": signed_on, "approved": approved, "matches": matches, "reason": reason}


def accept_through_early_offer(application_id):
    """Accepts the offer through its signed early offer document if every condition holds:
    `{application, target, document}` after the move, else None. A terms mismatch is said
    once per approval (an event), never on every look."""
    from workflow.runtime import system_transition

    check = early_offer_check(application_id)
    if not check:
        return None
    application, state, document, row, signed_on, approved = (check[key] for key in ("application", "state", "document", "row", "signedOn", "approved"))
    if not check["matches"]:
        checked = describe_terms(approved)
        if row and obj(row.get("meta")).get("offerCheck") != checked:
            update_document_meta(row, {"offerCheck": checked})
            signed = f"{kwacha(signed_on['amount'])} over {months(signed_on['tenure'])}" if signed_on.get("older") else describe_terms(signed_on)
            add_event(application_id=application_id, type="document", message=f"The signed {document['label']} was for {signed}; the approval is {checked}, so the offer goes out to accept as usual")
        return None
    with transaction.atomic():
        moved = system_transition(application, state["offer"]["onAccept"], expect_state=state["id"], changes={"accepted_at": now()},
            event={"type": "status", "message": f"Offer accepted: the customer signed the {document['label']} on these terms", "visible_to_customer": True})
        if not moved:
            return None
        notice = f"offer:K{js_string(approved['amount'])}x{js_string(approved['tenure'])}m:total K{js_string(approved['total'])}:document {document.get('signedDocumentId') or document['id']}"
        execute("INSERT INTO consents(application_id,type,granted,notice_version,method,captured_by,ip) VALUES (%s,'offer',true,%s,'early_offer_signed',NULL,NULL)", [application_id, notice])
    return {**moved, "document": document}
