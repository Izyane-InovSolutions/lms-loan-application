"""Document-template administration. PDF rendering routes are added with the PDF port."""
from core.contract import documented
from core.audit import record_audit
from core.http import body, fail
from core.rbac import require_user
from core.security._js import js_string, js_trim, js_truthy
from core.security._js import now_ms
from core.settings_store import get_setting
from staff.inputs import js_slice, text
from staff.roles import js_length
from workflow.definition import obj
from . import templates


@documented("GET", "/api/v1/admin/templates")
def overview(request):
    require_user(request, permission="settings.manage")
    kinds = templates.document_kinds(include_retired=True)
    return {"kinds": {kind["key"]: {"published": templates.describe(templates.published(kind["key"]), kind),
                                  "draft": templates.describe(templates.draft(kind["key"]), kind), "history": templates.history(kind["key"])} for kind in kinds},
            "kindList": kinds, "custom": get_setting("documents")["kinds"],
            "fields": templates.vocabulary()["fields"], "signatureField": templates.vocabulary()["signatureField"]}


def kind_from(key):
    kind = next((kind for kind in templates.document_kinds(include_retired=True) if kind["key"] == key), None)
    if not kind:
        fail(404, "Unknown document.", "not_found")
    return kind


@documented("PUT", "/api/v1/admin/templates/{kind}/draft")
def save_text(request, kind):
    actor = require_user(request, permission="settings.manage")
    meta = kind_from(kind)
    data = obj(body(request))
    title = text(data.get("title"), 200)
    wording = js_slice(js_trim(js_string(data["body"] if js_truthy(data.get("body")) else "")), 50000)
    if js_length(title) < 2:
        fail(400, "Give the document a title.", "invalid_input")
    if js_length(wording) < 20:
        fail(400, "Write the document’s wording.", "invalid_input")
    draft = templates.save_draft(kind, {"source": "text", "title": title, "body": wording}, actor)
    record_audit(request=request, actor=actor, action="template.draft_saved", entity_type="template", entity_id=draft["id"], detail={"kind": kind, "source": "text"})
    return {"draft": templates.describe(draft, meta)}


@documented("DELETE", "/api/v1/admin/templates/{kind}/draft")
def discard(request, kind):
    actor = require_user(request, permission="settings.manage")
    kind_from(kind)
    removed = templates.discard_draft(kind)
    if removed:
        record_audit(request=request, actor=actor, action="template.draft_discarded", entity_type="template", entity_id=removed["id"], detail={"kind": kind})
    return {"ok": True}


def render(template, meta):
    from .rendering import lender_name, render_template
    values = {entry["key"]: entry["sample"] for entry in templates.vocabulary()["fields"]}
    values["lender_name"] = lender_name()
    return render_template(template, values, label=meta["label"], signature=meta["requiresSignature"])


@documented("POST", "/api/v1/admin/templates/{kind}/upload")
def upload(request, kind):
    from .upload import read_single_upload
    from .blob import put_blob
    from .pdf import inspect_pdf
    import re
    actor = require_user(request, permission="settings.manage")
    meta = kind_from(kind)
    uploaded = read_single_upload(request)
    fields, file = uploaded["fields"], uploaded["file"]
    if file["contentType"] != "application/pdf":
        fail(400, "Upload a PDF.", "invalid_file")
    try:
        inspected = inspect_pdf(file["data"])
    except Exception as error:
        fail(400, str(error), "invalid_file")
    stored = put_blob(f'templates/{kind}/{now_ms()}-{file["filename"]}', file["data"], contentType="application/pdf")
    draft = templates.save_draft(kind, {"source": "pdf", "title": text(fields.get("title"), 200) or re.sub(r"\.pdf$", "", file["filename"], flags=re.I),
                                      "pdfPathname": stored["pathname"], "pdfUrl": stored["url"], "pdfFilename": file["filename"], "fields": inspected["fields"]}, actor)
    record_audit(request=request, actor=actor, action="template.draft_saved", entity_type="template", entity_id=draft["id"],
                 detail={"kind": kind, "source": "pdf", "filename": file["filename"], "fields": len(inspected["fields"])})
    return {"draft": templates.describe(draft, meta)}


@documented("POST", "/api/v1/admin/templates/{kind}/publish")
def publish(request, kind):
    actor = require_user(request, permission="settings.manage")
    meta = kind_from(kind)
    draft = templates.draft(kind)
    if not draft:
        fail(400, "There is no draft to publish.", "no_draft")
    try:
        render(draft, meta)
    except Exception as error:
        fail(400, f"This draft can’t be turned into a PDF: {error}", "invalid_template")
    saved = templates.publish_draft(kind, actor)
    record_audit(request=request, actor=actor, action="template.published", entity_type="template", entity_id=saved["id"], detail={"kind": kind, "version": saved["version"]})
    return {"published": templates.describe(saved, meta)}


@documented("GET", "/api/v1/admin/templates/{kind}/preview")
def preview(request, kind):
    from django.http import HttpResponse
    require_user(request, permission="settings.manage")
    meta = kind_from(kind)
    template = templates.draft(kind) if request.search_params.get("version") == "draft" else templates.published(kind)
    if not template:
        fail(404, "There is no draft to preview.", "not_found")
    try:
        rendered = render(template, meta)
    except Exception as error:
        fail(400, str(error), "invalid_template")
    data = rendered["bytes"]
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{kind}-preview.pdf"'
    response["Content-Length"] = len(data)
    return response


ROUTES = [("GET", "/admin/templates", overview), ("PUT", "/admin/templates/:kind/draft", save_text),
          ("POST", "/admin/templates/:kind/upload", upload), ("DELETE", "/admin/templates/:kind/draft", discard),
          ("POST", "/admin/templates/:kind/publish", publish), ("GET", "/admin/templates/:kind/preview", preview)]
