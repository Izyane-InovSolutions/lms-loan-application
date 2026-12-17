"""Generated stage documents, signatures, receipt state and applicant delivery."""
import logging
import re

from django.db import connection, transaction

from accounts.emails import send_stage_documents_email
from configuration.blob import read_blob
from configuration.rendering import render_template
from configuration.templates import document_kinds, published
from core.audit import record_audit
from core.json import dumps
from core.security._js import iso_string, js_truthy
from staff.db import fetch_all, fetch_one, now
from workflow.definition import state_by_id, state_documents
from workflow.versions import get_workflow_version
from .offer_documents import ensure_offer_documents, insert_document, merge_values_for, offer_terms_of, terms_match
from .products import obj
from .records import add_event, application_row, find_application

log = logging.getLogger(__name__)


def is_offer_document(kind):
    return kind == "offer_letter"


def slot_for(kind):
    return ("offer." if is_offer_document(kind) else "stage.") + kind


def rows_of(application_id):
    return [application_row(row) for row in fetch_all("SELECT * FROM application_documents WHERE application_id=%s AND source IN ('system','signed_copy') ORDER BY created_at ASC", [application_id])]


def issued_among(rows):
    latest = {}
    for row in rows:
        meta = obj(row.get("meta"))
        if row["source"] == "system" and not meta.get("signed") and is_offer_document(meta.get("kind")):
            latest[meta["kind"]] = row
    return [row for row in rows if row["source"] == "system" and not obj(row.get("meta")).get("signed") and obj(row.get("meta")).get("kind") and (latest.get(row["meta"]["kind"]) is row if is_offer_document(row["meta"]["kind"]) else row["meta"].get("stage"))]


def describe(issued, rows):
    meta = obj(issued.get("meta"))
    signed = next((row for row in rows if obj(row.get("meta")).get("signed") and row["meta"].get("signedFrom") == issued["id"]), None)
    upload = next((row for row in reversed(rows) if row["source"] == "signed_copy" and obj(row.get("meta")).get("uploadFor") == issued["id"]), None)
    status = "received" if meta.get("receivedAt") else "signed" if signed else "uploaded" if upload else "viewed" if meta.get("viewedAt") else "sent" if meta.get("sentAt") else "ready"
    return {"id": issued["id"], "kind": meta["kind"], "label": issued["label"], "filename": issued["filename"], "stage": meta.get("stage") or None, "stageLabel": meta.get("stageLabel") or None,
        "required": js_truthy(meta.get("required")), "offer": is_offer_document(meta["kind"]), "requiresSignature": is_offer_document(meta["kind"]) or js_truthy(meta.get("requiresSignature")), "status": status, "done": status in ("received", "signed"),
        "terms": meta.get("terms") or None, "createdAt": issued["createdAt"], "sentAt": meta.get("sentAt") or None, "viewedAt": meta.get("viewedAt") or None,
        "signedDocumentId": signed["id"] if signed else None, "signedAt": signed["createdAt"] if signed else None, "uploadedDocumentId": upload["id"] if upload else None, "uploadedAt": upload["createdAt"] if upload else None,
        "receivedAt": meta.get("receivedAt") or None, "receivedByName": meta.get("receivedByName") or None, "receivedNote": meta.get("receivedNote") or None}


def stage_documents_of(application_id):
    rows = rows_of(application_id)
    return [describe(row, rows) for row in issued_among(rows)]


def find_stage_document(application_id, document_id):
    rows = rows_of(application_id)
    issued = next((row for row in issued_among(rows) if row["id"] == document_id), None)
    return {"row": issued, "document": describe(issued, rows)} if issued else None


def update_document_meta(row, changes):
    return application_row(fetch_one("UPDATE application_documents SET meta=%s::jsonb WHERE id=%s RETURNING *", [dumps({**obj(row.get("meta")), **changes}), row["id"]]))


def signed_earlier(documents, kind, application, state_id):
    return next((document for document in reversed(documents) if document["kind"] == kind and not document["offer"] and document["stage"] != state_id and document["done"] and terms_match({"terms": document["terms"]}, application)), None)


def outstanding_documents(application, state, kinds=None, definition=None):
    required = [entry for entry in state_documents(state, definition) if entry["required"]]
    if not required:
        return []
    documents = stage_documents_of(application["id"])
    return [next((document["label"] for document in documents if document["kind"] == entry["kind"]), next((kind["label"] for kind in kinds or [] if kind["key"] == entry["kind"]), entry["kind"])) for entry in required
        if not any(document["kind"] == entry["kind"] and (document["offer"] or document["stage"] == state["id"]) and document["done"] for document in documents) and not signed_earlier(documents, entry["kind"], application, state["id"])]


def customer_may_see(application, document):
    return document["source"] != "system" or any(not entry["offer"] and document["id"] in (entry["id"], entry["signedDocumentId"]) for entry in stage_documents_of(application["id"]))


def issue_stage_documents(application_id, *, origin="", actor=None, request=None, resend=False):
    # Serialize generation across web/Celery processes; lock releases on crash/rollback.
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ["los:stage-documents:" + application_id])
        return issue(application_id, origin=origin, actor=actor, request=request, resend=resend)


def issue(application_id, *, origin, actor, request, resend):
    application = find_application(application_id)
    if not application or not application["workflowVersion"]:
        return {"documents": [], "sent": []}
    flow = get_workflow_version(application["workflowVersion"])
    state = state_by_id(flow["definition"], application["state"])
    entries = state_documents(state, flow["definition"])
    if not entries:
        return {"documents": [], "sent": []}
    kinds, values, made, issued = document_kinds(include_retired=True), None, [], []
    for entry in entries:
        kind = next((kind for kind in kinds if kind["key"] == entry["kind"]), None)
        try:
            if not kind:
                raise ValueError("this document no longer exists in Settings → Documents")
            current = stage_documents_of(application_id)
            if not is_offer_document(kind["key"]) and not any(document["kind"] == kind["key"] and document["stage"] == state["id"] for document in current) and signed_earlier(current, kind["key"], application, state["id"]):
                continue
            own_offer = next((candidate for candidate in kinds if candidate.get("acceptsOffer")), None)
            if is_offer_document(kind["key"]) and own_offer and any(document["kind"] == own_offer["key"] and document["done"] and terms_match({"terms": document["terms"]}, application) for document in current):
                continue
            found = next((document for document in current if document["kind"] == kind["key"] and (document["offer"] or document["stage"] == state["id"])), None)
            if not found and is_offer_document(kind["key"]):
                ensure_offer_documents(application_id)
                found = next((document for document in stage_documents_of(application_id) if document["kind"] == kind["key"]), None)
                if not found:
                    raise ValueError("it is only made once the loan is approved")
            if found:
                row = application_row(fetch_one("SELECT * FROM application_documents WHERE id=%s", [found["id"]]))
                if not obj(row.get("meta")).get("stage"):
                    row = update_document_meta(row, {"stage": state["id"], "stageLabel": state["label"], "required": js_truthy(entry.get("required"))})
            else:
                values = values or merge_values_for(application)
                template = published(kind["key"])
                rendered = render_template(template, values, label=kind["label"], signature=kind.get("requiresSignature"))
                filename = re.sub(r"[^\w]+", "-", kind["label"], flags=re.ASCII).strip("-").lower() + "-" + application["reference"] + ".pdf"
                row = insert_document(application, slot=slot_for(kind["key"]), kind=kind["key"], label=kind["label"], filename=filename, rendered=rendered, meta={"kind": kind["key"], "stage": state["id"], "stageLabel": state["label"], "required": js_truthy(entry.get("required")), "requiresSignature": js_truthy(kind.get("requiresSignature")), "templateVersion": template["version"], "templateSource": template["source"], "signed": False, "terms": offer_terms_of(application)})
                made.append(row)
            issued.append(row)
        except Exception as error:
            log.warning("[stage documents] %s for %s not made", entry["kind"], application["reference"])
            add_event(application_id=application_id, type="document", message=f"The {(kind['label'] if kind else entry['kind']).lower()} could not be made: {error}")
    if made:
        add_event(application_id=application_id, type="document", message="Made for the applicant: " + ", ".join(row["label"] for row in made))
        record_audit(request=request, actor=actor, action="application.documents_generated", entity_type="application", entity_id=application_id, detail={"reference": application["reference"], "documents": [row["meta"]["kind"] for row in made]})
    rows = rows_of(application_id)
    to_send = [row for row in issued if not describe(row, rows)["done" if resend else "sentAt"]]
    if not to_send:
        return {"documents": issued, "sent": []}
    attachments = []
    for row in to_send:
        stored = read_blob(row)
        if stored:
            attachments.append({"filename": row["filename"], "content": stored["data"], "contentType": "application/pdf"})
    listed = [{"label": row["label"], "sign": is_offer_document(row["meta"]["kind"]) or js_truthy(row["meta"].get("requiresSignature"))} for row in to_send]
    try:
        send_stage_documents_email(application["applicantEmail"], reference=application["reference"], documents=listed, url=f"{origin}/my-applications", attachments=attachments)
    except Exception as error:
        add_event(application_id=application_id, type="document", message=f"The documents email could not be sent: {error}")
        return {"documents": issued, "sent": [], "error": "The email could not be sent. Try again in a moment."}
    at = iso_string(now())
    for row in to_send:
        update_document_meta(row, {"sentAt": at, "sentCount": (row["meta"].get("sentCount") or 0) + 1})
    add_event(application_id=application_id, actor=actor, type="document", message=("Sent again" if resend else "Sent") + " to the applicant" + (" to sign" if any(entry["sign"] for entry in listed) else "") + ": " + ", ".join(row["label"] for row in to_send), visible_to_customer=True)
    record_audit(request=request, actor=actor, action="application.documents_sent", entity_type="application", entity_id=application_id, detail={"reference": application["reference"], "documents": [row["meta"]["kind"] for row in to_send], "resend": resend})
    return {"documents": issued, "sent": to_send}
