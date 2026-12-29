"""Applicant draft/token endpoints, with approved standalone security/error fixes (#4)."""

import logging
import re
import uuid
from contextlib import contextmanager

from accounts.kyc_lib import attach_to_draft, forget_draft_lookup, get_lookup
from accounts.verification import contact_of, redeem_ticket
from configuration.blob import blob_pathname, delete_blobs, delete_blobs_for_draft, put_blob, read_blob, sanitize_pathname
from configuration.upload import MAX_FILE_SIZE, check_upload, formidable_reads, original_filename
from core.contract import documented
from core.http import body, fail
from core.kv import KVBusy, kv
from core.rbac import staff_with
from core.security._js import js_string, js_trim, js_truthy, now_ms
from core.security.tokens import generate_token, normalize_email
from core.settings_store import get_setting
from workflow.definition import obj
from .customer import vocabulary
from .evidence import hash_of
from .loan_policy import FILE_TYPES
from .draft_store import TTL, attribution_for, draft_lock, filing_branch_of, index, resolve_referral, slot_lock, unindex, with_current_documents

FIELDS = ("loanType", "currentStep", "personalData", "businessData", "loanData")
log = logging.getLogger("los.drafts")


def resolve_token_auth(request):
    authorization = request.META.get("HTTP_AUTHORIZATION", "")
    token = js_trim(authorization[7:]) if authorization.startswith("Bearer ") else None
    email = kv.get(f"draftToken:{token}") if token else None
    return {"email": email, "token": token} if email else None


def form_contact(draft):
    return contact_of(draft.get("loanType"), draft.get("businessData") if draft.get("loanType") == "business" else draft.get("personalData"))


def prepare(request, draft):
    data = obj(body(request))
    if not js_truthy(draft.get("attribution")):
        session = staff_with(request, "applications.assist") if js_truthy(data.get("assisted")) else None
        if session:
            draft["attribution"] = {**attribution_for(session, session.get("referralCode")), "startedByStaff": True}
        elif js_truthy(data.get("referralCode")):
            referrer = resolve_referral(data["referralCode"])
            if referrer:
                draft["attribution"] = {**attribution_for(referrer, referrer.get("referralCode")), "startedByStaff": False}
    if not js_truthy(draft.get("contactConsent")) and js_truthy(get_setting("customerOptions").get("helpWithFinishing")):
        draft["contactConsent"] = {"at": now_ms(), "version": vocabulary()["consents"]["draft_contact"]["version"]}
    if not js_truthy(draft.get("id")):
        draft["id"] = str(uuid.uuid4())
    return draft


def verified_from(entry, draft):
    if not entry or form_contact(draft).get(entry.get("channel")) != entry.get("value"):
        return None
    if js_truthy(entry.get("kyc")):
        lookup = entry["kyc"]
        attached = attach_to_draft(draft["id"], lookup.get("reference"), lookup.get("contact"))
        if attached or "kyc" in draft:
            draft["kyc"] = attached or draft.get("kyc")
    return {"channel": entry["channel"], "value": entry["value"], "at": now_ms()}


def with_agent_lookup(request, draft):
    reference = obj(body(request)).get("kycReference")
    if not js_truthy(reference) or not js_truthy(obj(draft.get("attribution")).get("startedByStaff")):
        return
    session = staff_with(request, "applications.assist")
    lookup = get_lookup(reference) if session else None
    if lookup and lookup.get("by") == session["id"]:
        attached = attach_to_draft(draft["id"], reference, "agent")
        if attached or "kyc" in draft:
            draft["kyc"] = attached or draft.get("kyc")


def draft_exists():
    fail(409, "An application is already in progress for this email. Resume it with the code we email to that address.", "draft_exists")


@contextmanager
def locked():
    """A draft lock or transaction that stayed busy past its budget: 503, nothing written."""
    try:
        yield
    except KVBusy:
        log.warning("Draft write gave up waiting for its lock")
        fail(503, "We’re still saving your application. Wait a moment and try again.", "busy")


def require_token(request):
    auth = resolve_token_auth(request)
    if not auth:
        fail(401, "Missing or invalid draft token.", "invalid_token")
    return auth


@documented("POST", "/api/draft")
def start(request):
    auth = resolve_token_auth(request)
    data = obj(body(request))
    email = normalize_email(data.get("email"))
    if not email:
        fail(400, "A valid email address is required.", "invalid_input")
    existing = kv.get(f"draft:{email}")
    ticket = redeem_ticket(data["verificationTicket"]) if js_truthy(data.get("verificationTicket")) else None
    if existing:
        held = kv.get(f'draft:{auth["email"]}') if auth else None
        confirmed = ticket and form_contact(existing).get(ticket.get("channel")) == ticket.get("value")
        if (not obj(held).get("id") or held["id"] != existing.get("id")) and not confirmed:
            draft_exists()
    draft = prepare(request, {**(existing if existing is not None else {"documents": {}}), **{key: data[key] for key in FIELDS if key in data}, "savedAt": now_ms()})
    if not js_truthy(draft.get("verified")):
        verified = verified_from(ticket, draft)
        if verified:
            draft["verified"] = verified
        elif not js_truthy(obj(draft.get("attribution")).get("startedByStaff")) and get_setting("customerOptions").get("verifyAtStart") is not False:
            fail(401, "Confirm your email address or phone number with the code we send you before your application is saved.", "verification_required")
    with_agent_lookup(request, draft)
    key = f"draft:{email}"
    if existing:
        with locked():
            with draft_lock(email):
                draft = kv.transaction([key], lambda read: {key: with_current_documents(draft, read(key))}, ex=TTL)[key]
                index(draft, email)
    elif not kv.set(key, draft, ex=TTL, nx=True):
        draft_exists()
    else:
        index(draft, email)
    token = generate_token()
    kv.set(f"draftToken:{token}", email, ex=TTL)
    return {"draftToken": token, "draft": draft, "filingBranch": filing_branch_of(draft)}


@documented("PUT", "/api/draft")
def save(request):
    auth = require_token(request)
    data = obj(body(request))
    existing = kv.get(f'draft:{auth["email"]}') or {"documents": {}}
    draft = prepare(request, {**existing, **{key: data[key] for key in FIELDS if key in data}, "savedAt": now_ms()})
    if js_truthy(data.get("verificationTicket")):
        verified = verified_from(redeem_ticket(data["verificationTicket"]), draft)
        if not verified:
            fail(400, "That confirmation has expired, or was for other contact details. Ask for a new code.", "invalid_ticket")
        draft["verified"] = verified
    with_agent_lookup(request, draft)
    personal = data.get("loanType") == "personal"
    form = obj(data.get("personalData" if personal else "businessData"))
    details = obj(form.get("personalInfo" if personal else "directorInfo"))
    next_email = normalize_email(details.get("email" if personal else "applicantEmail")) or auth["email"]
    candidates = list(dict.fromkeys([*(existing.get("aliases") or []), auth["email"], next_email]))[-5:]

    def writes(read):
        current = with_current_documents(draft, read(f'draft:{auth["email"]}'))
        taken = set()
        for key in candidates:
            holder = read(f"draft:{key}")
            if obj(holder).get("id") and holder["id"] != current["id"]:
                taken.add(key)
        if next_email in taken:
            fail(409, "Another application is already in progress for this email. Use a different email, or resume that application instead.", "email_in_use")
        current["aliases"] = [key for key in candidates if key not in taken]
        return {f"draft:{key}": current for key in current["aliases"]}

    with locked():
        with draft_lock(auth["email"]):
            draft = next(iter(kv.transaction([f'draft:{auth["email"]}', *(f"draft:{key}" for key in candidates)], writes, ex=TTL).values()))
            kv.set(f'draftToken:{auth["token"]}', next_email, ex=TTL)
            index(draft, next_email)
    return {"draft": draft, "filingBranch": filing_branch_of(draft)}


@documented("GET", "/api/draft")
def read(request):
    auth = require_token(request)
    draft = kv.get(f'draft:{auth["email"]}')
    if not draft:
        fail(404, "Draft not found.", "not_found")
    return {"draft": draft, "filingBranch": filing_branch_of(draft)}


@documented("DELETE", "/api/draft")
def clear(request):
    auth = require_token(request)
    draft = kv.get(f'draft:{auth["email"]}')
    if draft:
        delete_blobs_for_draft(draft)
        forget_draft_lookup(draft.get("id"))
    for key in dict.fromkeys([*(obj(draft).get("aliases") or []), auth["email"]]):
        kv.delete(f"draft:{key}")
    kv.delete(f'draftToken:{auth["token"]}')
    unindex(obj(draft).get("id"))
    return {"message": "Draft cleared."}


@documented("POST", "/api/draft/documents")
def upload(request):
    auth = require_token(request)
    content_type = request.META.get("CONTENT_TYPE", "")
    if "multipart/form-data" not in content_type.lower():
        fail(400, "Could not read the uploaded file.", "bad_upload")
    if not formidable_reads(request):
        fail(400, "Could not read the uploaded file.", "bad_upload")
    try:
        filename = original_filename(request.body, content_type)
        files, fields = request.FILES, request.POST
        every = [file for name in files for file in files.getlist(name)]
    except Exception:
        fail(400, "Could not read the uploaded file.", "bad_upload")
    if sum(file.size for file in every) > MAX_FILE_SIZE:
        fail(413, "That file is too large. Upload a file of 4 MB or less.", "file_too_large")
    if any(file.size == 0 for file in every):
        fail(400, "Could not read the uploaded file.", "bad_upload")
    field = fields.getlist("fieldKey")[0] if fields.getlist("fieldKey") else None
    file = files.getlist("file")[0] if files.getlist("file") else None
    if not field or file is None:
        fail(400, "fieldKey and file are required.", "invalid_input")
    draft = kv.get(f'draft:{auth["email"]}')
    if not draft:
        fail(404, "Draft not found.", "not_found")
    data = file.read()
    slot = re.match(r"^(?:personal|business)\.documents\.(.+)$", field)
    slot = slot[1] if slot else ""
    loan_paper = re.fullmatch(r"(?:buyout|npa)\.[0-9]{1,2}\.[a-z0-9]{1,20}", slot)  # for a loan being settled or a reported account (purpose_submission.py)
    photos = loan_paper or field.endswith("passportPhoto") or slot.startswith("custom.") or re.fullmatch(r"collateral\.[0-9]+(?:\.[0-9]+)?", slot)
    detected = check_upload(data, allowed=list(FILE_TYPES) if loan_paper else None if photos else ["application/pdf"])
    email, key = auth["email"], f'draft:{auth["email"]}'
    pathname = f"drafts/{email}/{field}-{filename}"
    with locked():
        # One upload per slot at a time, so the stored file and its record come from the same one.
        with slot_lock(email, field):
            previous = obj(obj(kv.get(key)).get("documents")).get(field)
            # Same slot and filename: the file is replaced in place, so keep the old one to put back.
            replaced = isinstance(previous, dict) and blob_pathname(previous) == sanitize_pathname(pathname)
            backup = read_blob(previous) if replaced else None
            stored = put_blob(pathname, data, contentType=detected)
            ref = {**stored, "filename": filename, "contentType": detected, "size": file.size, "uploadedAt": now_ms(), **({"sha256": hash_of(data)} if loan_paper else {})}

            def register(read):
                current = read(key)
                if not current:
                    fail(404, "Draft not found.", "not_found")
                return {key: {**current, "documents": {**obj(current.get("documents")), field: ref}, "savedAt": now_ms()}}

            try:
                with draft_lock(email):
                    draft = kv.transaction([key], register, ex=TTL)[key]
                    index(draft, email)
            except BaseException:
                # Not recorded (the draft was cleared, or the store stayed busy): the slot keeps
                # its previous file, and a new file nothing points at is removed.
                try:
                    if backup:
                        put_blob(pathname, backup["data"], contentType=backup["contentType"])
                    elif not replaced:
                        delete_blobs([stored])
                except Exception:
                    log.warning("Could not tidy up an unrecorded upload", exc_info=True)
                raise
    return {"fieldKey": field, **ref}


ROUTES = [("POST", "/api/draft", start), ("PUT", "/api/draft", save), ("GET", "/api/draft", read),
          ("DELETE", "/api/draft", clear), ("POST", "/api/draft/documents", upload)]
