"""Staff draft pipeline and follow-up actions (api/_handlers/drafts.js)."""
import logging

from core.audit import record_audit
from core.contract import documented
from core.email import send_draft_reminder_email
from core.http import fail
from staff.links import app_origin
from core.kv import kv
from core.rbac import require_permission, require_user
from core.security._js import now_ms, to_epoch_ms
from core.security.tokens import generate_token
from staff.db import execute, fetch_all, fetch_one, is_uuid, now
from .customer import vocabulary
from .draft_store import COLUMNS, TTL, unindex

log = logging.getLogger(__name__)
SELECT = ", ".join(f'd.{column} AS "{key}"' for key, column in COLUMNS.items()) + ', u.name AS "sourcedByName"'
JOIN = "FROM application_drafts d LEFT JOIN users u ON u.id = d.sourced_by"


def branch_scope(viewer):
    if viewer["role"] == "admin" or viewer.get("scope") == "partner" or not viewer.get("branchId"):
        return "true", []
    return "(d.sourced_by IS NULL OR d.sourced_by IN (SELECT id FROM users WHERE branch_id = %s OR branch_id IS NULL))", [viewer["branchId"]]


def scope(viewer):
    listable = "(d.started_by_staff = true OR d.contact_consent_at IS NOT NULL)"
    params = []
    if viewer.get("scope") == "all":
        own = "true"
    elif viewer.get("scope") == "team":
        own = "(d.sourced_by = %s OR d.assigned_rm = %s OR d.sourced_by IN (SELECT id FROM users WHERE manager_id = %s))"
        params = [viewer["id"]] * 3
    elif viewer.get("scope") == "own":
        own, params = "d.sourced_by = %s", [viewer["id"]]
    else:
        own = "false"
    branch, branch_params = branch_scope(viewer)
    return f"({listable} AND {own} AND {branch})", params + branch_params


def to_item(row):
    titles = vocabulary()["stepTitles"].get(row["loanType"], [])
    step = row["currentStep"]
    return {**row, "nextStep": titles[step] if isinstance(step, int) and 0 <= step < len(titles) else None}


def visible_draft(viewer, id):
    if not is_uuid(id):
        fail(404, "Draft not found.", "not_found")
    condition, params = scope(viewer)
    row = fetch_one(f"SELECT {SELECT} {JOIN} WHERE d.id = %s AND {condition} LIMIT 1", [id, *params])
    if not row:
        fail(404, "Draft not found.", "not_found")
    stored = kv.get(f'draft:{row["email"]}')
    if not stored or stored.get("id") != row["id"]:
        # This table is a disposable search index; the Redis record is authoritative.
        unindex(row["id"])
        fail(404, "This draft has expired or been submitted.", "not_found")
    return row, stored


@documented("GET", "/api/v1/drafts")
def list_drafts(request):
    viewer = require_user(request, permission="drafts.view")
    condition, params = scope(viewer)
    rows = fetch_all(f"SELECT {SELECT} {JOIN} WHERE {condition} ORDER BY d.last_saved_at DESC LIMIT 200", params)
    hidden = 0
    if viewer.get("scope") == "all":
        branch, branch_params = branch_scope(viewer)
        hidden = fetch_one(f"SELECT count(*)::int AS hidden FROM application_drafts d WHERE {branch} AND NOT {condition} AND expires_at > %s", [*branch_params, *params, now()])["hidden"]
    stamp = now_ms()
    return {"drafts": [to_item(row) for row in rows if to_epoch_ms(row["expiresAt"]) > stamp], "privateCount": hidden}


@documented("GET", "/api/v1/drafts/{id}")
def read(request, id):
    viewer = require_user(request, permission="drafts.view")
    row, stored = visible_draft(viewer, id)
    record_audit(request=request, actor=viewer, action="draft.viewed", entity_type="draft", entity_id=row["id"], detail={"email": row["email"]})
    return {"draft": to_item(row), "data": stored.get("personalData" if row["loanType"] == "personal" else "businessData") or {},
            "loanData": stored.get("loanData") or {}, "documents": [{"path": path, "filename": (ref or {}).get("filename") or path} for path, ref in (stored.get("documents") or {}).items()]}


@documented("POST", "/api/v1/drafts/{id}/resume")
def resume(request, id):
    viewer = require_user(request, permission="drafts.view")
    require_permission(viewer, "applications.assist", "Your role can’t fill in applications for customers.")
    row, stored = visible_draft(viewer, id)
    token = generate_token()
    kv.set(f"draftToken:{token}", row["email"], ex=TTL)
    record_audit(request=request, actor=viewer, action="draft.resumed", entity_type="draft", entity_id=row["id"], detail={"email": row["email"]})
    return {"draftToken": token, "draft": stored}


@documented("POST", "/api/v1/drafts/{id}/remind")
def remind(request, id):
    viewer = require_user(request, permission="drafts.view")
    row, _stored = visible_draft(viewer, id)
    # Kept as in Node, even though the visibility predicate makes no_consent unreachable.
    if not row["contactConsentAt"] and not row["startedByStaff"]:
        fail(403, "The applicant hasn’t agreed to be contacted about this draft.", "no_consent")
    if row["remindedAt"] and now_ms() - to_epoch_ms(row["remindedAt"]) < 24 * 60 * 60 * 1000:
        fail(429, "A reminder already went out in the last 24 hours.", "recently_reminded")
    try:
        send_draft_reminder_email(row["email"], name=(row["applicantName"] or "").split(" ")[0],
                                  product=("Personal loan" if row["loanType"] == "personal" else "Business loan" if row["loanType"] == "business" else "loan").lower(),
                                  url=app_origin(request) + "/?resume=1", staff_name=viewer["name"])
    except Exception:
        log.warning("Draft reminder not sent", exc_info=True)
        fail(502, "The reminder couldn’t be emailed. Check the email settings and try again.", "email_failed")
    execute("UPDATE application_drafts SET reminded_at = %s WHERE id = %s", [now(), row["id"]])
    record_audit(request=request, actor=viewer, action="draft.reminded", entity_type="draft", entity_id=row["id"], detail={"email": row["email"]})
    return {"ok": True, "remindedAt": now()}


ROUTES = [("GET", "/drafts", list_drafts), ("GET", "/drafts/:id", read),
          ("POST", "/drafts/:id/resume", resume), ("POST", "/drafts/:id/remind", remind)]
