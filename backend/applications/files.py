"""Private draft and application files, served with Node's safe media headers."""
import re
from django.http import HttpResponse
from configuration.blob import read_blob
from core.contract import documented
from core.http import fail
from core.audit import record_audit
from core.rbac import require_user
from core.roles import is_staff_role
from core.security._js import iso_string
from staff.db import fetch_one, is_uuid, now
from core.kv import kv
from core.security._js import js_string
from .draft_public import resolve_token_auth
from .products import obj
from .offer_documents import offer_documents_of
from .records import application_row, find_visible_application
from .stage_documents import customer_may_see, find_stage_document, update_document_meta


def send_file(*, data, content_type=None, filename=None):
    media = (content_type or "").split(";")[0].strip().lower()
    inline = media in ("application/pdf", "image/jpeg", "image/png", "image/webp", "image/gif")
    name = re.sub(r'["\\\r\n]', "", js_string(filename or "document"))
    response = HttpResponse(data, content_type=media if inline else "application/octet-stream")
    response["Content-Disposition"] = f'{'inline' if inline else 'attachment'}; filename="{name}"'
    response["Content-Length"] = str(len(data))
    response["Cache-Control"] = "private, no-store"
    return response


@documented("GET", "/api/v1/drafts/file")
def draft_file(request):
    auth = resolve_token_auth(request)
    if not auth:
        fail(401, "Missing or invalid draft token.", "invalid_token")
    draft = kv.get(f"draft:{auth['email']}")
    ref = obj(obj(draft).get("documents")).get(request.search_params.get("path"))
    if not ref:
        fail(404, "File not found in this draft.", "not_found")
    stored = read_blob(ref)
    if not stored:
        fail(410, "This file is no longer in storage.", "gone")
    return send_file(data=stored["data"], content_type=ref.get("contentType") or stored["contentType"], filename=ref.get("filename"))


def customer_offer_documents(application):
    docs = offer_documents_of(application["id"]) if application["status"] in ("approved", "accepted", "disbursed") else {}
    return [{"id": row["id"], "kind": kind, "label": row["label"], "signed": bool(obj(row.get("meta")).get("signed"))}
            for kind in ("offer_letter", "loan_agreement") if kind in docs for row in [docs[kind].get("signed") or docs[kind].get("unsigned")] if row]


@documented("GET", "/api/v1/applications/{id}/documents/{documentId}")
def get_document(request, id, documentId):
    viewer = require_user(request)
    application = find_visible_application(viewer, id)
    document = application_row(fetch_one("SELECT * FROM application_documents WHERE id=%s AND application_id=%s LIMIT 1", [documentId, application["id"]])) if is_uuid(documentId) else None
    if not document:
        fail(404, "Document not found.", "not_found")
    staff = is_staff_role(viewer["role"])
    if not staff and document["source"] == "system" and not any(offer["id"] == documentId for offer in customer_offer_documents(application)) and not customer_may_see(application, document):
        fail(404, "Document not found.", "not_found")
    stored = read_blob(document)
    if not stored:
        fail(410, "This file is no longer in storage.", "gone")
    if staff:
        record_audit(request=request, actor=viewer, action="application.document_viewed", entity_type="application", entity_id=id, detail={"document": document["label"]})
    elif document["source"] == "system" and obj(document.get("meta")).get("stage") and not obj(document.get("meta")).get("viewedAt"):
        found = find_stage_document(id, documentId)
        if found:
            update_document_meta(found["row"], {"viewedAt": iso_string(now())})
    return send_file(data=stored["data"], content_type=document.get("contentType") or stored["contentType"], filename=document.get("filename"))


ROUTES = [("GET", "/drafts/file", draft_file), ("GET", "/applications/:id/documents/:documentId", get_document)]
