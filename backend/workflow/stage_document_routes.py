"""Documents sent to the applicant at a workflow stage (api/_handlers/stageDocuments.js).

The applicant signs each online or uploads a signed copy; staff send them again, and mark
one received once a signed copy is checked or a paper one handed in (cases.work).
"""
from core.after import enqueue
from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.json import dumps
from core.rbac import require_user
from core.security._js import iso_string, now_ms
from staff.db import fetch_one, now
from staff.inputs import text
from staff.links import app_origin
from staff.notify import credit_staff_ids
from applications.cases import load_case
from applications.preapproval import assert_not_held
from applications.records import add_event, find_visible_application
from applications.signing import parse_signature, sign_stage_document
from applications.stage_documents import find_stage_document, issue_stage_documents, slot_for, update_document_meta
from applications.tasks import notify_staff
from configuration.blob import put_blob
from configuration.upload import read_single_upload

SIGNED_COPY_SOURCE = "signed_copy"
# Nothing more is collected on a case that has ended this way.
CLOSED_STATUSES = ["declined", "withdrawn", "expired"]
# A scan or a photo of the signed page.
SIGNED_COPY_TYPES = ["application/pdf", "image/jpeg", "image/png"]


def open_document_for(application, document_id):
    """The document the path names, for the customer to act on: theirs, still open, and not the offer's."""
    found = find_stage_document(application["id"], document_id)
    if not found:
        fail(404, "Document not found.", "not_found")
    if found["document"]["offer"]:
        fail(409, "You sign this when you accept your offer.", "invalid_state")
    if application["status"] in CLOSED_STATUSES:
        fail(409, "This application is closed.", "invalid_state")
    if found["document"]["done"]:
        fail(409, "We already have this document signed.", "already_done")
    return found


def tell_staff(request, application, title, message):
    """Tells whoever works the case that the applicant sent something back."""
    recipients = [application["assignedOfficer"]] if application.get("assignedOfficer") else credit_staff_ids(branch_id=application.get("branchId"))
    enqueue(notify_staff, recipients, {"type": "customer_replied", "title": title, "body": message, "application_id": application["id"]}, app_origin(request))


# ---------------------------------------------------------------------------
# The applicant
# ---------------------------------------------------------------------------


@documented("POST", "/api/v1/me/applications/{id}/stage-documents/{documentId}/sign")
def sign_document(request, id, documentId):
    """Signs one document online: a drawn or typed signature (the customer signed in with an
    emailed code, which signing records)."""
    viewer = require_user(request, roles=["customer"])
    application = find_visible_application(viewer, id)
    found = open_document_for(application, documentId)
    row, document = found["row"], found["document"]
    if not document["requiresSignature"]:
        fail(409, "This document doesn’t need your signature.", "invalid_state")
    value = body(request)
    if value.get("agreed") is not True:
        fail(400, f"Confirm that you have read the {document['label'].lower()}.", "agreement_required")
    signature = parse_signature(value.get("signature"))
    signed = sign_stage_document(application=application, original=row, signature=signature, request=request)
    add_event(application_id=application["id"], actor=viewer, type="document", message=f"{document['label']} signed by {signed['signerName']}", visible_to_customer=True)
    record_audit(request=request, actor=viewer, action="application.document_signed", entity_type="application", entity_id=application["id"], detail={"reference": application["reference"], "kind": document["kind"], "signature": signed["id"]})
    tell_staff(request, application, f"{application['reference']}: {document['label'].lower()} signed", "Signed online by the applicant.")
    return {"ok": True}


@documented("POST", "/api/v1/me/applications/{id}/stage-documents/{documentId}/upload")
def upload_signed_copy(request, id, documentId):
    """A signed copy the applicant printed, signed and scanned (or photographed), for staff to check."""
    viewer = require_user(request, roles=["customer"])
    application = find_visible_application(viewer, id)
    document = open_document_for(application, documentId)["document"]
    if not document["requiresSignature"]:
        fail(409, "This document doesn’t need your signature.", "invalid_state")
    file = read_single_upload(request)["file"]
    if file["contentType"] not in SIGNED_COPY_TYPES:
        fail(400, "Upload the signed copy as a PDF, JPG or PNG.", "unsupported_type")
    slot = f"{slot_for(document['kind'])}.upload"
    stored = put_blob(f"applications/{application['id']}/{slot}-{now_ms()}-{file['filename']}", file["data"], contentType=file["contentType"])
    fetch_one("""INSERT INTO application_documents(application_id,slot,doc_type,label,pathname,url,filename,content_type,size,source,uploaded_by,meta)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) RETURNING id""", [application["id"], f"{slot}.{now_ms()}", f"{document['kind']}_signed_copy", f"{document['label']} (signed copy)",
        stored["pathname"], stored["url"], file["filename"], file["contentType"], file["size"], SIGNED_COPY_SOURCE, viewer["id"], dumps({"kind": document["kind"], "uploadFor": document["id"]})])
    add_event(application_id=application["id"], actor=viewer, type="document", message=f"Sent a signed copy of the {document['label'].lower()}", visible_to_customer=True)
    record_audit(request=request, actor=viewer, action="application.document_uploaded", entity_type="application", entity_id=application["id"], detail={"reference": application["reference"], "kind": document["kind"], "filename": file["filename"]})
    tell_staff(request, application, f"{application['reference']}: signed {document['label'].lower()} to check", "The applicant uploaded a signed copy. Check it and mark it received.")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Staff
# ---------------------------------------------------------------------------


@documented("POST", "/api/v1/applications/{id}/stage-documents/send")
def resend(request, id):
    """Sends the current stage's documents again (making any that are missing): every one
    not yet signed or received."""
    viewer = require_user(request, permission="cases.work")
    application = find_visible_application(viewer, id, change=True)
    assert_not_held(viewer, application)
    if application["status"] in CLOSED_STATUSES:
        fail(409, "This case is closed.", "invalid_state")
    result = issue_stage_documents(application["id"], origin=app_origin(request), actor=viewer, request=request, resend=True)
    if result.get("error"):
        fail(502, result["error"], "email_failed")
    if not result["documents"]:
        fail(409, "This stage doesn’t send the applicant any documents.", "no_documents")
    if not result["sent"]:
        fail(409, "Every document at this stage is already signed or received.", "nothing_to_send")
    return load_case(application["id"], viewer)


@documented("POST", "/api/v1/applications/{id}/stage-documents/{documentId}/received")
def mark_received(request, id, documentId):
    """Records that a document came back signed: an uploaded copy checked, or a paper one handed in."""
    viewer = require_user(request, permission="cases.work")
    application = find_visible_application(viewer, id, change=True)
    assert_not_held(viewer, application)
    found = find_stage_document(application["id"], documentId)
    if not found:
        fail(404, "Document not found.", "not_found")
    document = found["document"]
    if document["done"]:
        fail(409, "This document is already signed online." if document["status"] == "signed" else "This document is already marked received.", "already_done")
    note = text(body(request).get("note"), 300)
    how = "the uploaded copy checked" if document["uploadedDocumentId"] else "a paper copy"
    update_document_meta(found["row"], {"receivedAt": iso_string(now()), "receivedBy": viewer["id"], "receivedByName": viewer["name"], "receivedNote": note or None})
    add_event(application_id=application["id"], actor=viewer, type="document", message=f"{document['label']} received ({how})" + (f": {note}" if note else ""),
        detail={"customerMessage": f"We received your signed {document['label'].lower()}."}, visible_to_customer=True)
    record_audit(request=request, actor=viewer, action="application.document_received", entity_type="application", entity_id=application["id"],
        detail={"reference": application["reference"], "kind": document["kind"], "uploaded": bool(document["uploadedDocumentId"]), "note": note or None})
    return load_case(application["id"], viewer)


ROUTES = [
    ("POST", "/applications/:id/stage-documents/send", resend),
    ("POST", "/applications/:id/stage-documents/:documentId/received", mark_received),
    ("POST", "/me/applications/:id/stage-documents/:documentId/sign", sign_document),
    ("POST", "/me/applications/:id/stage-documents/:documentId/upload", upload_signed_copy),
]
