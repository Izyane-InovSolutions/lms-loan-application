"""Staff and applicant supporting-document uploads, with server-owned analysis."""
from ai.documents import analyze_case_upload
from configuration.blob import put_blob
from configuration.upload import read_single_upload
from core.audit import record_audit
from core.contract import documented
from core.http import fail
from core.json import dumps
from core.rbac import require_user
from core.security._js import now_ms
from core.settings_store import get_setting
from staff.db import fetch_one
from staff.inputs import text
from applications.cases import load_case
from applications.documents import requestable_slots
from applications.prescreen import run_prescreen
from applications.products import build_products, obj, product_for
from applications.records import add_event, find_visible_application
from .customer_routes import assert_awaiting_customer


def upload_slot(application, slot, allowed=None):
    if not slot or allowed is not None and slot not in allowed:
        return None
    product = product_for(application, build_products(get_setting("products")))
    return next((entry for entry in requestable_slots(product, application.get("data")) if entry["slot"] == slot), None)


def file_document(request, application, viewer, *, customer):
    uploaded = read_single_upload(request)
    fields, file = uploaded["fields"], uploaded["file"]
    allowed = [entry["slot"] for entry in obj(application.get("infoRequest")).get("documents") or []] if customer else None
    slot = upload_slot(application, text(fields.get("slot"), 60), allowed)
    label = obj(slot).get("label") or text(fields.get("label"), 120) or file["filename"]
    expected = {"label": slot["label"], "description": slot.get("description")} if slot and slot["docType"] == "custom" else None
    analysis = analyze_case_upload(doc_type=slot["docType"], file=file, quota_key=application["applicantEmail"] if customer else f"staff:{viewer['id']}", request=request, expected=expected) if slot else None
    prefix = "response" if customer else "extra"
    stored = put_blob(f"applications/{application['id']}/{prefix}-{file['filename']}", file["data"], contentType=file["contentType"])
    document = fetch_one("""INSERT INTO application_documents(application_id,slot,doc_type,label,pathname,url,filename,content_type,size,source,ai_analysis,uploaded_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s) RETURNING id,slot,label,filename""", [application["id"], slot["slot"] if slot else f"{prefix}.{now_ms()}", slot["docType"] if slot else "other", label, stored["pathname"], stored["url"], file["filename"], file["contentType"], file["size"], "info_response" if customer else "staff", dumps(analysis), viewer["id"]])
    return document, slot, analysis


@documented("POST", "/api/v1/applications/{id}/documents")
def add_staff_document(request, id):
    viewer = require_user(request, permission="applications.note")
    seen = find_visible_application(viewer, id)
    application = seen if seen.get("sourcedBy") == viewer["id"] else find_visible_application(viewer, id, change=True)
    document, slot, analysis = file_document(request, application, viewer, customer=False)
    label = document["label"]
    add_event(application_id=id, actor=viewer, type="document", message=f"Added a new copy of the {label.lower()}, replacing the earlier one" if slot else f"Added a document: {label}")
    record_audit(request=request, actor=viewer, action="application.document_added", entity_type="application", entity_id=id, detail={"label": label, **({"slot": slot["slot"]} if slot else {})})
    if slot:
        run_prescreen(id, actor=viewer)
    return load_case(id, viewer)


@documented("POST", "/api/v1/me/applications/{id}/documents")
def add_customer_document(request, id):
    viewer = require_user(request, roles=["customer"])
    application = find_visible_application(viewer, id)
    assert_awaiting_customer(application)
    document, slot, analysis = file_document(request, application, viewer, customer=True)
    check = {"checked": True, "matchesExpectedType": analysis["matchesExpectedType"], "detectedType": analysis["detectedType"], "issues": [issue["message"] for issue in analysis["issues"]]} if analysis else {"checked": False}
    return {"document": {**document, "check": check}}


ROUTES = [("POST", "/applications/:id/documents", add_staff_document), ("POST", "/me/applications/:id/documents", add_customer_document)]
