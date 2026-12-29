"""Redis drafts' SQL summaries and immutable referral attribution (api/_lib/drafts.js)."""
import logging
import math

from core.kv import kv
from core.roles import role_has, roles_with
from core.security._js import from_epoch_ms, js_string, js_trim, js_truthy, now_ms
from staff.db import execute, fetch_one
from staff.inputs import text
from staff.views.users import js_to_number
from workflow.definition import obj
from .customer import vocabulary

TTL = 7 * 24 * 60 * 60
log = logging.getLogger(__name__)

# Concurrent writes to one draft (uploads finishing together, an autosave during an upload) once
# read the draft, changed their part and wrote it all back, so the last writer erased what the
# others had added. Every read-modify-write of a draft now holds its lock, and commits with a Redis
# transaction that is retried if the draft changed anyway (a writer outside the lock, e.g. Node).
# The key is shared with Node's draft handlers so both can take it during the cut-over.
DRAFT_LOCK_MS, DRAFT_LOCK_WAIT_MS = 10_000, 20_000
# One upload per document slot at a time: the file and its record must come from the same upload.
SLOT_LOCK_MS, SLOT_LOCK_WAIT_MS = 60_000, 60_000


def draft_lock(email):
    return kv.lock(f"draftLock:{email}", ttl_ms=DRAFT_LOCK_MS, wait_ms=DRAFT_LOCK_WAIT_MS)


def slot_lock(email, field):
    return kv.lock(f"draftLock:{email}:{field}", ttl_ms=SLOT_LOCK_MS, wait_ms=SLOT_LOCK_WAIT_MS)


def with_current_documents(draft, current):
    """``draft`` carrying the documents stored now. Only uploads change them, so a writer that
    read the draft earlier (an autosave, a resume) must not write back its older list."""
    if isinstance(current, dict) and "documents" in current:
        return {**draft, "documents": current["documents"]}
    return draft


def applicant_from_data(loan_type, data):
    data = obj(data)
    personal = loan_type == "personal"
    info = obj(data.get("personalInfo" if personal else "directorInfo"))
    names = ("firstName", "middleName", "surname") if personal else ("applicantFirstName", "applicantMiddleName", "applicantLastName")
    return {"name": js_trim(" ".join(js_string(info[key]) for key in names if js_truthy(info.get(key)))),
            "email": js_trim(js_string(info.get("email" if personal else "applicantEmail") or "")).lower(),
            "phone": info.get("phone" if personal else "applicantPhone") or None,
            "companyName": None if personal else obj(data.get("businessInfo")).get("companyName") or None}


def summarize(draft, email):
    loan_type = "business" if draft.get("loanType") == "business" else "personal"
    applicant = applicant_from_data(loan_type, draft.get("businessData" if loan_type == "business" else "personalData"))
    attribution, loan, consent = (obj(draft.get(key)) for key in ("attribution", "loanData", "contactConsent"))
    amount, tenure, step = (js_to_number(value) for value in (loan.get("amount"), loan.get("tenure"), draft.get("currentStep")))
    saved_at = draft.get("savedAt") if js_truthy(draft.get("savedAt")) else now_ms()
    return {"id": draft.get("id"), "email": email, "loanType": loan_type, "applicantName": applicant["name"] or None,
            "applicantPhone": applicant["phone"] or None, "companyName": applicant["companyName"] or None,
            "amount": amount if math.isfinite(amount) and amount > 0 else None,
            "tenure": tenure if math.isfinite(tenure) and tenure.is_integer() and tenure > 0 else None,
            "currentStep": max(0, step if js_truthy(step) else 0), "stepCount": len(vocabulary()["stepSlugs"][loan_type]),
            "documentCount": len(obj(draft.get("documents"))), "channel": attribution.get("channel") or "self",
            "sourcedBy": attribution.get("sourcedBy") or None, "assignedRm": attribution.get("assignedRm") or None,
            "startedByStaff": js_truthy(attribution.get("startedByStaff")), "contactConsentAt": from_epoch_ms(consent["at"]) if js_truthy(consent.get("at")) else None,
            "contactConsentVersion": consent.get("version") or None,
            "lastSavedAt": from_epoch_ms(saved_at), "expiresAt": from_epoch_ms(saved_at + TTL * 1000)}


COLUMNS = {"id": "id", "email": "email", "loanType": "loan_type", "applicantName": "applicant_name", "applicantPhone": "applicant_phone",
           "companyName": "company_name", "amount": "amount", "tenure": "tenure", "currentStep": "current_step", "stepCount": "step_count", "documentCount": "document_count",
           "channel": "channel", "sourcedBy": "sourced_by", "assignedRm": "assigned_rm", "startedByStaff": "started_by_staff", "contactConsentAt": "contact_consent_at",
           "contactConsentVersion": "contact_consent_version", "lastSavedAt": "last_saved_at", "expiresAt": "expires_at", "remindedAt": "reminded_at", "createdAt": "created_at", "updatedAt": "updated_at"}


def index(draft, email):
    if not draft.get("id") or not email:
        return
    try:
        row = summarize(draft, email)
        columns = [COLUMNS[key] for key in row]
        updates = ", ".join(f"{column} = EXCLUDED.{column}" for column in columns if column != "id")
        values = [js_string(value) if COLUMNS[key] in ("tenure", "current_step", "step_count", "document_count") and value is not None else value for key, value in row.items()]
        execute(f"INSERT INTO application_drafts ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(row))}) ON CONFLICT (id) DO UPDATE SET {updates}, updated_at = %s", [*values, from_epoch_ms(now_ms())])
    except Exception:
        log.warning("Draft summary not saved", exc_info=True)


def unindex(id):
    if id:
        try:
            execute("DELETE FROM application_drafts WHERE id = %s", [id])
        except Exception:
            log.warning("Draft summary not removed", exc_info=True)


def attribution_for(person, referral_code=None):
    if not person:
        return {"channel": "self", "sourcedBy": None, "assignedRm": None, "referralCode": None}
    return {"channel": person["role"], "sourcedBy": person["id"], "assignedRm": person["id"] if role_has(person["role"], "team.lead") else person.get("managerId") or None, "referralCode": referral_code}


def resolve_referral(code):
    normalized = text(code, 20).upper()
    roles = roles_with("applications.assist") if normalized else []
    return fetch_one('''SELECT id, role, manager_id AS "managerId", referral_code AS "referralCode", branch_id AS "branchId" FROM users
        WHERE referral_code = %s AND role = ANY(%s::text[]) AND status = 'active' LIMIT 1''', [normalized, roles]) if roles else None


def filing_branch_of(draft):
    attribution = obj(draft.get("attribution"))
    if not js_truthy(attribution.get("startedByStaff")) or not attribution.get("sourcedBy"):
        return None
    starter = fetch_one("SELECT branch_id FROM users WHERE id = %s AND status = 'active' LIMIT 1", [attribution["sourcedBy"]])
    if not starter or not starter["branch_id"]:
        return None
    branches = get_branches()
    id = starter["branch_id"]
    branch = next((branch for branch in branches if branch["id"] == id), {})
    return {"id": id, "name": branch.get("name") or id}


def get_branches():
    from core.settings_store import get_setting
    return get_setting("branches").get("list") or []
