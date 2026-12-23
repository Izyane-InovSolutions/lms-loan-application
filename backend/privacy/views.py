"""Data subject requests under the Data Protection Act (api/_handlers/privacy.js): find
everything held about an email address, export it, or erase it, and the request ledger.
Admin only (privacy.manage), and every step is audited.

Erasure is refused while any application is an approved, accepted or paid-out loan: those are
loan records the lender must keep. Everything else can be erased.

Keep-or-fix #5 is open: earlier privacy.* audit entries keep the person's email in clear, as
Node does; erasure only relabels the person's own entries ("Erased customer").
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import math
import re
from decimal import Decimal

from django.conf import settings
from django.http import HttpResponse

from applications.draft_store import unindex
from applications.products import obj
from configuration.blob import delete_blobs_for_draft
from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.json import _string, camel_key, dumps, js_number, loads, number
from core.kv import kv
from core.rbac import require_user
from core.roles import is_staff_role
from core.security._js import js_new_date, js_string, js_trim, js_truthy, utf8
from core.security.secrets import seal_key
from core.settings_store import get_setting
from staff.db import execute, fetch_all, fetch_one, now
from staff.inputs import email as parse_email, text
from staff.views.users import js_to_number
from .retention import delete_applications

KEPT_STATUSES = ("approved", "accepted", "disbursed")
REQUEST_TYPES = ("access", "erasure")
REQUEST_STATUSES = ("open", "in_progress", "completed", "rejected")
DAY_MS = 24 * 60 * 60 * 1000
OBLIGATIONS = {"purposes": "application_purposes", "loans": "loan_buyouts", "payments": "loan_settlements", "nonPerformingAccounts": "non_performing_accounts", "clearanceLetters": "clearance_letters",
    "verifications": "obligation_reviews", "affordability": "affordability_assessments", "reapprovals": "loan_reapprovals", "lmsBookings": "lms_manual_bookings", "reminders": "obligation_reminders"}
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
# Fields never exported: internal keys, storage locations and the account's secrets.
STRIPPED = ("submissionKey", "url", "pathname", "lmsFileUrl", "passwordHash", "totpSecret", "recoveryCodes")


def hash_subject(email: str) -> str:
    """Keyed hash of an email address: the ledger recognises a person without holding the address."""
    return hmac.new(seal_key("data-request-subject"), utf8(js_trim(js_string(email)).lower()), hashlib.sha256).hexdigest()


def node_row(row):
    """A row as Drizzle returns it: camelCase keys, numerics (mode 'number') as numbers."""
    return {camel_key(key): number(value) if isinstance(value, Decimal) else value for key, value in row.items()} if row else None


def node_rows(found):
    return [node_row(row) for row in found]


def public_request(row):
    return {key: row[key] for key in ("id", "emailHash", "type", "status", "receivedAt", "dueAt", "handledBy", "outcome", "completedAt")}


def linked_request(email, request_id):
    """The ledger entry named by `request_id`, which must be for this email; None when none is named."""
    if not js_truthy(request_id):
        return None
    if not UUID.match(js_string(request_id)):
        fail(400, "That request reference isn’t valid.", "invalid_input")
    row = node_row(fetch_one("SELECT * FROM data_requests WHERE id = %s LIMIT 1", [js_string(request_id)]))
    if not row:
        fail(404, "That request isn’t in the ledger.", "not_found")
    if row["emailHash"] != hash_subject(email):
        fail(400, "That ledger entry is for a different person.", "request_mismatch")
    return row


def mark_started(entry, actor):
    """Working on a request that is still open moves it to in progress."""
    if not entry or entry["status"] != "open":
        return
    execute("UPDATE data_requests SET status = 'in_progress', handled_by = %s, updated_at = %s WHERE id = %s", [actor["id"], now(), entry["id"]])


def explain_kept(rows):
    """Why each loan record can't be erased yet, from the retention settings: how long it is
    kept, and when it falls due for automatic removal (None: not scheduled)."""
    days = obj(get_setting("retention")).get("disbursedDays")
    days = days if js_truthy(days) else None
    kept = []
    for row in rows:
        since = row.get("updatedAt")
        until = None
        if row["status"] == "disbursed" and days and since:
            until = since + dt.timedelta(milliseconds=js_to_number(days) * DAY_MS)
        if row["status"] == "disbursed":
            reason = f"A paid-out loan, kept for {js_string(days)} days under the data retention settings." if days else "A paid-out loan. The data retention settings keep these indefinitely."
        else:
            reason = f"An {row['status']} loan that hasn’t been paid out yet. It becomes a loan record when it is, and the retention settings don’t remove it automatically."
        kept.append({"reference": row["reference"], "status": row["status"], "reason": reason, "keptUntil": until})
    return kept


def collect(email):
    account = node_row(fetch_one("SELECT * FROM users WHERE email = %s LIMIT 1", [email]))
    if account and is_staff_role(account["role"]):
        fail(400, "This is a staff account. Manage staff from Team.", "staff_account")
    applications = node_rows(fetch_all("SELECT * FROM applications WHERE applicant_email = %s ORDER BY submitted_at DESC", [email]))
    ids = [row["id"] for row in applications]
    found = {"account": account, "applications": applications, "documents": [], "events": [], "consents": [], "locations": [], "crbReports": []}
    if ids:
        found["documents"] = node_rows(fetch_all("SELECT * FROM application_documents WHERE application_id = ANY(%s::uuid[])", [ids]))
        found["events"] = node_rows(fetch_all("SELECT * FROM application_events WHERE application_id = ANY(%s::uuid[]) AND visible_to_customer = true", [ids]))
        found["consents"] = node_rows(fetch_all("SELECT * FROM consents WHERE application_id = ANY(%s::uuid[])", [ids]))
        found["locations"] = node_rows(fetch_all("SELECT * FROM locations WHERE application_id = ANY(%s::uuid[])", [ids]))
        found["crbReports"] = node_rows(fetch_all("SELECT * FROM crb_reports WHERE application_id = ANY(%s::uuid[])", [ids]))
        found["obligations"] = {name: rows for name, table in OBLIGATIONS.items() if (rows := node_rows(fetch_all(f"SELECT * FROM {table} WHERE application_id = ANY(%s::uuid[])", [ids])))}
    found["draft"] = kv.get(f"draft:{email}")
    return found


def kept_of(found):
    return [row for row in found["applications"] if row["status"] in KEPT_STATUSES]


def email_from_query(request):
    email = parse_email(request.search_params.get("email"))
    if not email:
        fail(400, "Enter the person’s email address.", "invalid_input")
    return email


@documented("GET", "/api/v1/admin/data-requests")
def summary(request):
    actor = require_user(request, permission="privacy.manage")
    email = email_from_query(request)
    entry = linked_request(email, request.search_params.get("requestId"))
    found = collect(email)
    record_audit(request=request, actor=actor, action="privacy.searched", detail={"email": email, **({"requestId": entry["id"]} if entry else {})})
    mark_started(entry, actor)
    kept = kept_of(found)
    account = found["account"]
    return {
        "email": email,
        "account": {"id": account["id"], "createdAt": account["createdAt"], "lastLoginAt": account["lastLoginAt"]} if account else None,
        "applications": [{key: row[key] for key in ("id", "reference", "status", "loanType", "amount", "submittedAt")} for row in found["applications"]],
        "documents": len(found["documents"]),
        "hasDraft": js_truthy(found["draft"]),
        "canErase": not kept,
        "blockedBy": [row["reference"] for row in kept],
        "keptDetails": explain_kept(kept),
    }


def _strip(row):
    return {key: value for key, value in row.items() if key not in STRIPPED}


def _pretty(value, indent=""):
    """`JSON.stringify(value, null, 2)` of a JSON-native tree (from loads(dumps(...)))."""
    if isinstance(value, dict):
        if not value:
            return "{}"
        inner = indent + "  "
        return "{\n" + ",\n".join(f"{inner}{_string(key)}: {_pretty(item, inner)}" for key, item in value.items()) + f"\n{indent}}}"
    if isinstance(value, list):
        if not value:
            return "[]"
        inner = indent + "  "
        return "[\n" + ",\n".join(f"{inner}{_pretty(item, inner)}" for item in value) + f"\n{indent}]"
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return _string(value)
    return js_number(value)


@documented("GET", "/api/v1/admin/data-requests/export")
def export_data(request):
    """Everything held, as one JSON file. Documents are listed; each can be downloaded from the case."""
    actor = require_user(request, permission="privacy.manage")
    email = email_from_query(request)
    entry = linked_request(email, request.search_params.get("requestId"))
    found = collect(email)
    draft = found["draft"]
    payload = {
        "exportedAt": now(),
        "subject": email,
        "account": _strip(found["account"]) if found["account"] else None,
        "applications": [_strip(row) for row in found["applications"]],
        "documents": [_strip(row) for row in found["documents"]],
        "timeline": found["events"],
        "consents": found["consents"],
        "locations": found["locations"],
        "creditReports": found["crbReports"],
        # Only for someone who has any (docs/loan-buyouts.md): everyone else's export is as Node's.
        **({"loanBuyouts": found["obligations"]} if found.get("obligations") else {}),
        # JSON.stringify leaves out a field the draft doesn't have (undefined).
        "unfinishedDraft": {key: draft[key] for key in ("savedAt", "loanType", "personalData", "businessData") if key in draft} if js_truthy(draft) and isinstance(draft, dict) else (None if not js_truthy(draft) else {}),
    }
    record_audit(request=request, actor=actor, action="privacy.exported", detail={"email": email, "applications": len(found["applications"]), **({"requestId": entry["id"]} if entry else {})})
    mark_started(entry, actor)
    response = HttpResponse(utf8(_pretty(loads(dumps(payload)))), status=200, content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="personal-data-{re.sub(r"[^a-z0-9@._-]", "_", email, flags=re.I)}.json"'
    response["Cache-Control"] = "private, no-store"
    return response


@documented("GET", "/api/v1/admin/data-requests/preview")
def preview(request):
    """What an erasure would remove, per category, without removing anything."""
    actor = require_user(request, permission="privacy.manage")
    email = email_from_query(request)
    found = collect(email)
    kept = kept_of(found)
    record_audit(request=request, actor=actor, action="privacy.previewed", detail={"email": email})
    return {
        "email": email,
        "canErase": not kept,
        "counts": {
            "applications": len(found["applications"]), "documents": len(found["documents"]), "consents": len(found["consents"]),
            "locations": len(found["locations"]), "crbReports": len(found["crbReports"]),
            "draft": 1 if js_truthy(found["draft"]) else 0, "account": 1 if found["account"] else 0,
        },
        "keptDetails": explain_kept(kept),
    }


@documented("POST", "/api/v1/admin/data-requests/erase")
def erase(request):
    """Erases applications, files, draft, consents and the customer account for an email."""
    actor = require_user(request, permission="privacy.manage")
    value = obj(body(request))
    email = parse_email(value.get("email"))
    if not email or value.get("confirm") != email:
        fail(400, "Type the email address again to confirm.", "invalid_input")
    entry = linked_request(email, value.get("requestId"))
    found = collect(email)
    kept = kept_of(found)
    if kept:
        first = explain_kept(kept)[0]
        what = "is a loan record" if len(kept) == 1 else "are loan records"
        fail(409, f"Can’t erase: {', '.join(row['reference'] for row in kept)} {what} that must be kept. {first['reason']}", "retention_required")
    removed = delete_applications(row["id"] for row in found["applications"])
    draft = found["draft"]
    if js_truthy(draft):
        draft = obj(draft)
        try:
            delete_blobs_for_draft(draft)
        except Exception:  # noqa: BLE001 - Node: .catch(() => {})
            pass
        for alias in dict.fromkeys([*(draft.get("aliases") or []), email]):
            kv.delete(f"draft:{alias}")
        unindex(draft.get("id"))
    account = found["account"]
    if account:
        # The audit trail stays (it is how the controller shows what happened), without the name.
        execute("UPDATE audit_log SET actor_label = 'Erased customer' WHERE actor_id = %s", [account["id"]])
        execute("DELETE FROM users WHERE id = %s", [account["id"]])
    record_audit(request=request, actor=actor, action="privacy.erased", detail={"applications": removed, "account": bool(account), **({"requestId": entry["id"]} if entry else {})})
    if entry and entry["status"] in ("open", "in_progress") and entry["type"] == "erasure":
        outcome = f"Erased {removed} {'application' if removed == 1 else 'applications'}" + (" and the account" if account else "") + "."
        moment = now()
        execute("UPDATE data_requests SET status = 'completed', handled_by = %s, completed_at = %s, updated_at = %s, outcome = %s WHERE id = %s", [actor["id"], moment, moment, outcome, entry["id"]])
    return {"erased": {"applications": removed, "account": bool(account), "draft": js_truthy(found["draft"])}}


def _number_or(raw, default):
    """`Number(raw) || default`: 0 and NaN fall back."""
    value = js_to_number(raw)
    return default if value == 0 or math.isnan(value) else value


def _whole(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


@documented("GET", "/api/v1/admin/data-requests/ledger")
def list_requests(request):
    """The ledger: filter by status/type, sort by due or received date, paginate."""
    require_user(request, permission="privacy.manage")
    params = request.search_params
    status, kind = params.get("status"), params.get("type")
    filters, values = [], []
    if status == "active":
        filters.append("status IN ('open', 'in_progress')")
    elif status in REQUEST_STATUSES:
        filters.append("status = %s")
        values.append(status)
    if kind in REQUEST_TYPES:
        filters.append("type = %s")
        values.append(kind)
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    column = "received_at" if params.get("sort") == "received" else "due_at"
    direction = "DESC" if params.get("dir") == "desc" else "ASC"
    page_size = _whole(min(100, max(1, _number_or(params.get("pageSize"), 20))))
    page = _whole(max(1, _number_or(params.get("page"), 1)))
    rows = fetch_all(f"SELECT * FROM data_requests {where} ORDER BY {column} {direction}, created_at DESC LIMIT %s OFFSET %s", [*values, page_size, (page - 1) * page_size])
    total = fetch_one(f"SELECT count(*)::int AS total FROM data_requests {where}", values)["total"]
    overdue = fetch_one("SELECT count(*)::int AS overdue FROM data_requests WHERE status IN ('open', 'in_progress') AND due_at < now()")["overdue"]
    return {"items": [public_request(node_row(row)) for row in rows], "total": total, "page": page, "pageSize": page_size, "overdue": overdue}


def js_date(value):
    """`new Date(value)` for a JSON value, as an aware UTC datetime, or None for Invalid Date.

    The shared V8 port (core.security._js.js_new_date). Free-form text V8's legacy parser would
    also take ("Jan 5 2020") is refused here, a narrower and safe reading kept from the first
    port; the date-time forms follow Node exactly (golden: tests/test_js_date.py)."""
    return js_new_date(value, free_form=False)


@documented("POST", "/api/v1/admin/data-requests/ledger")
def create_request(request):
    actor = require_user(request, permission="privacy.manage")
    value = obj(body(request))
    email = parse_email(value.get("email"))
    if not email:
        fail(400, "Enter the person’s email address.", "invalid_input")
    if value.get("type") not in REQUEST_TYPES or not isinstance(value.get("type"), str):
        fail(400, "Choose whether this is an access or an erasure request.", "invalid_input")
    received = now()
    if js_truthy(value.get("receivedAt")):
        received = js_date(value["receivedAt"])
        if received is None or received > now() + dt.timedelta(milliseconds=DAY_MS):
            fail(400, "The date received isn’t valid.", "invalid_input")
    row = node_row(fetch_one("INSERT INTO data_requests (email_hash, type, received_at, due_at, handled_by) VALUES (%s, %s, %s, %s, %s) RETURNING *",
                             [hash_subject(email), value["type"], received, received + dt.timedelta(milliseconds=30 * DAY_MS), actor["id"]]))
    # The address is left out of the entry; the audit trail records who logged it and what kind.
    record_audit(request=request, actor=actor, action="privacy.request_logged", entity_type="data_request", entity_id=row["id"], detail={"type": row["type"], "dueAt": row["dueAt"]})
    return public_request(row)


@documented("PATCH", "/api/v1/admin/data-requests/ledger/{id}")
def update_request(request, id):
    actor = require_user(request, permission="privacy.manage")
    if not UUID.match(id):
        fail(404, "That request isn’t in the ledger.", "not_found")
    value = obj(body(request))
    status = value.get("status")
    if status not in REQUEST_STATUSES or not isinstance(status, str):
        fail(400, "Choose a status.", "invalid_input")
    outcome = text(value.get("outcome"), 1000)
    if status == "rejected" and not outcome:
        fail(400, "Say why the request was rejected.", "invalid_input")
    existing = node_row(fetch_one("SELECT * FROM data_requests WHERE id = %s LIMIT 1", [id]))
    if not existing:
        fail(404, "That request isn’t in the ledger.", "not_found")
    closing = status in ("completed", "rejected")
    moment = now()
    row = node_row(fetch_one("UPDATE data_requests SET status = %s, outcome = %s, handled_by = %s, completed_at = %s, updated_at = %s WHERE id = %s RETURNING *",
                             [status, outcome or existing["outcome"], actor["id"], moment if closing else None, moment, id]))
    record_audit(request=request, actor=actor, action="privacy.request_updated", entity_type="data_request", entity_id=row["id"], detail={"from": existing["status"], "to": status})
    return public_request(row)


ROUTES = [
    ("GET", "/admin/data-requests", summary),
    ("GET", "/admin/data-requests/export", export_data),
    ("GET", "/admin/data-requests/preview", preview),
    ("GET", "/admin/data-requests/ledger", list_requests),
    ("POST", "/admin/data-requests/ledger", create_request),
    ("PATCH", "/admin/data-requests/ledger/:id", update_request),
    ("POST", "/admin/data-requests/erase", erase),
]
