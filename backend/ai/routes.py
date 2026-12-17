"""Standalone AI handlers with approved same-origin/no-store/error-code fix #4."""
import logging

from core.contract import documented
from core.http import body, fail
from core.kv import kv
from core.security._js import js_string, now_ms
from configuration.upload import MAX_FILE_SIZE, formidable_reads, original_filename, sniff_type
from core.settings_store import get_setting
from applications.products import build_products, obj
from .content import vocabulary
from .documents import analyze_document
from .engine import can_read_mime_type, get_provider, get_providers, insights_enabled
from .errors import AiUnavailableError, AiUnsupportedInputError, classify_failure
from .quota import consume_quota
from .review import prescreen_application

log = logging.getLogger(__name__)


def token_email(request):
    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.startswith("Bearer ") else None
    email = kv.get(f"draftToken:{token}") if token else None
    if not email:
        fail(401, "Missing or invalid draft token.", "invalid_token")
    return email


@documented("POST", "/api/ai/analyze-document")
def analyze(request):
    email = token_email(request)
    providers = get_providers()
    if not providers:
        fail(503, str(AiUnavailableError()), "ai_unavailable")
    content_type = request.META.get("CONTENT_TYPE", "")
    if "application/json" in content_type.lower():
        fail(400, "Could not read the uploaded file.", "bad_upload")  # approved #11
    try:
        raw = request.body
        if "multipart/form-data" in content_type.lower() and not formidable_reads(request):
            fail(400, "Could not read the uploaded file.", "bad_request")
        filename = original_filename(raw, content_type)
        files, fields = request.FILES, request.POST
        every = [file for name in files for file in files.getlist(name)]
    except Exception:
        fail(400, "Could not read the uploaded file.", "bad_request")
    if sum(file.size for file in every) > MAX_FILE_SIZE:
        fail(413, "That file is too large to check.", "file_too_large")
    if any(file.size == 0 for file in every):
        fail(400, "Could not read the uploaded file.", "bad_request")
    uploaded = files.getlist("file")[0] if files.getlist("file") else None
    kind = fields.getlist("docType")[0] if fields.getlist("docType") else None
    field_key = (fields.getlist("fieldKey")[0] if fields.getlist("fieldKey") else "")[:100]
    if uploaded is None or kind not in vocabulary()["documents"]:
        fail(400, "A known docType and a file are required.", "invalid_input")
    try:
        data = uploaded.read()
        mime = sniff_type(data)
        if not mime:
            return {"status": "skipped", "reason": "This file is not a PDF or a photo."}
        if not can_read_mime_type(mime):
            return {"status": "skipped", "reason": f"{providers[0].model} cannot read {mime or 'this file type'}."}
        if not consume_quota(email, request):
            fail(429, "Daily document check limit reached.", "quota_exceeded")
        expected = None
        if kind == "custom":
            product_id = (fields.getlist("productId")[0] if fields.getlist("productId") else "")[:40]
            product = next((entry for entry in build_products(get_setting("products")) if entry["id"] == product_id), None)
            expected = next((entry for entry in product["documents"] if entry["slot"] == field_key and entry["docType"] == "custom"), None) if product else None
            if expected is None:
                return {"status": "skipped", "reason": "This document isn’t one the product asks for."}
        analysis = analyze_document(doc_type=kind, file={"mimeType": mime, "data": data}, expected=expected)
        if field_key:
            kv.set(f"aiAnalysis:{email}:{field_key}", {"analysis": analysis, "docType": kind, "filename": filename or uploaded.name, "size": uploaded.size, "at": now_ms()}, ex=604800)
        return {"status": "analyzed", "analysis": analysis}
    except AiUnsupportedInputError as error:
        return {"status": "skipped", "reason": str(error)}
    except Exception as error:
        from core.http import HttpError
        if isinstance(error, HttpError):
            raise
        failure = classify_failure(error)
        log.warning("[ai] document analysis failed for %s: %s", kind, failure["code"])
        fail(failure["status"], failure["message"], failure["code"])


@documented("POST", "/api/ai/prescreen")
def prescreen(request):
    email = token_email(request)
    if not insights_enabled():
        fail(503, "AI insights are switched off.", "ai_insights_off")
    if not get_provider():
        fail(503, str(AiUnavailableError()), "ai_unavailable")
    value = obj(body(request))
    from core.security._js import js_truthy
    if value.get("loanType") not in ("personal", "business") or not js_truthy(value.get("loan")):
        fail(400, "loanType and loan are required.", "invalid_input")
    if not consume_quota(email, request):
        fail(429, "Daily prescreen limit reached.", "quota_exceeded")
    try:
        return {"prescreen": prescreen_application(loan_type=value["loanType"], applicant=value.get("applicant"), loan=value["loan"], documents=value.get("documents"))}
    except Exception as error:
        failure = classify_failure(error)
        log.warning("[ai] prescreen failed: %s", failure["code"])
        fail(failure["status"], failure["message"], failure["code"])


ROUTES = [("POST", "/api/ai/analyze-document", analyze), ("POST", "/api/ai/prescreen", prescreen)]
