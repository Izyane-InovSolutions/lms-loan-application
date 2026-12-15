"""Settings → Danger zone → Wipe data (api/_handlers/dataWipe.js, src/domain/dataWipe.js).

Off unless LOS_DATA_WIPE_ENABLED is set (features().dataWipe): then the endpoint answers 404
as if it weren't there. Administrators only (the built-in admin role, not any role with
settings access), confirmed by typing WIPE and their password; a password-less account
(sample data) confirms with the phrase alone, as in Node. Deletes the chosen kinds of record
with their stored files; configuration is never touched. The wipe is always written to the
audit log, after the log is cleared if that was chosen, so there is a record of who wiped what.

Each kind is wiped in its own transaction (applications: one per batch of 500, since each
batch's files are already gone once it runs), so a failure leaves earlier kinds wiped and
the failing kind untouched, as Node's sequential statements do.
"""
from __future__ import annotations

import logging

from django.db import transaction

from accounts.auth import features
from configuration.blob import delete_blobs_for_draft
from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.kv import kv
from core.rbac import require_user
from core.security._js import js_string, js_truthy
from core.security.passwords import verify_password
from privacy.retention import delete_applications
from staff.db import execute, fetch_all, fetch_one
from staff.inputs import text

log = logging.getLogger(__name__)

WIPE_CATEGORIES = [
    {"key": "applications", "label": "Applications"},
    {"key": "drafts", "label": "Unfinished applications"},
    {"key": "customers", "label": "Customer accounts"},
    {"key": "notifications", "label": "Notifications"},
    {"key": "dataRequests", "label": "Data protection requests"},
    {"key": "errorReports", "label": "Error log"},
    {"key": "auditLog", "label": "Audit log"},
]
WIPE_KEYS = [category["key"] for category in WIPE_CATEGORIES]
LABELS = {category["key"]: category["label"] for category in WIPE_CATEGORIES}
WIPE_PHRASE = "WIPE"
BATCH = 500

COUNTS = {
    "applications": "SELECT count(*)::int AS total FROM applications",
    "drafts": "SELECT count(*)::int AS total FROM application_drafts",
    "customers": "SELECT count(*)::int AS total FROM users WHERE role = 'customer'",
    "notifications": "SELECT count(*)::int AS total FROM notifications",
    "dataRequests": "SELECT count(*)::int AS total FROM data_requests",
    "errorReports": "SELECT count(*)::int AS total FROM error_reports",
    "auditLog": "SELECT count(*)::int AS total FROM audit_log",
}


def wipe_applications():
    # In batches, each removing its applications' files first (retention); child rows cascade.
    removed = 0
    while True:
        with transaction.atomic():
            batch = fetch_all("SELECT id FROM applications LIMIT %s", [BATCH])
            if not batch:
                return removed
            removed += delete_applications([row["id"] for row in batch])


def wipe_drafts():
    # The saved draft (and its files) lives in the key-value store under the applicant's email
    # and any aliases; the table row is only its summary, which says where.
    with transaction.atomic():
        rows = fetch_all("SELECT id, email FROM application_drafts")
        for row in rows:
            draft = kv.get(f"draft:{row['email']}")
            if draft:
                try:
                    delete_blobs_for_draft(draft)
                except Exception as error:  # noqa: BLE001 - Node: .catch(console.warn)
                    log.warning("[wipe] some draft files were not removed: %s", error)
                aliases = draft.get("aliases") if isinstance(draft, dict) else None
                for key in dict.fromkeys([*(aliases if isinstance(aliases, list) else []), row["email"]]):
                    kv.delete(f"draft:{key}")
        execute("DELETE FROM application_drafts")
        return len(rows)


def wipe_customers():
    # Their sessions cascade. A kept audit log keeps their entries, without their names.
    with transaction.atomic():
        execute("UPDATE audit_log SET actor_label = 'Erased customer' WHERE actor_id IN (SELECT id FROM users WHERE role = 'customer')")
        return len(fetch_all("DELETE FROM users WHERE role = 'customer' RETURNING id"))


def deleter(table):
    def wipe():
        with transaction.atomic():
            return len(fetch_all(f"DELETE FROM {table} RETURNING id"))

    return wipe


WIPERS = {
    "applications": wipe_applications,
    "drafts": wipe_drafts,
    "customers": wipe_customers,
    "notifications": deleter("notifications"),
    "dataRequests": deleter("data_requests"),
    "errorReports": deleter("error_reports"),
    "auditLog": deleter("audit_log"),
}


def require_admin(request):
    # Switched off (LOS_DATA_WIPE_ENABLED): as if the endpoint weren't there.
    if not features().get("dataWipe"):
        fail(404, "Not found.", "not_found")
    return require_user(request, roles=["admin"])


@documented("GET", "/api/v1/admin/wipe")
def summary(request):
    actor = require_admin(request)
    counts = {key: fetch_one(COUNTS[key])["total"] for key in WIPE_KEYS}
    # Sample-data and other password-less accounts confirm with the phrase alone.
    return {"counts": counts, "needsPassword": bool(actor.get("password_hash"))}


@documented("POST", "/api/v1/admin/wipe")
def wipe(request):
    actor = require_admin(request)
    sent = body(request)
    sent = sent if isinstance(sent, dict) else {}
    categories = sent.get("categories") if isinstance(sent.get("categories"), list) else []
    chosen = [key for key in WIPE_KEYS if key in categories]
    if not chosen:
        fail(400, "Choose at least one kind of data to wipe.", "invalid_input")
    if text(sent.get("confirm"), 20) != WIPE_PHRASE:
        fail(400, f"Type {WIPE_PHRASE} to confirm.", "confirmation_required")
    stored = actor.get("password_hash")
    if stored and not verify_password(_password(sent.get("password")), stored):
        fail(400, "That password isn’t right.", "invalid_password")

    removed = {}
    # Applications before customer accounts, and the audit log last, as listed.
    for key in chosen:
        removed[key] = WIPERS[key]()
    record_audit(request=request, actor=actor, action="data.wiped", detail={"removed": removed, "labels": [LABELS[key] for key in chosen]})
    return {"removed": removed}


def _password(value):
    # String(body.password || ''): any falsy value is the empty string.
    return js_string(value) if js_truthy(value) else ""


ROUTES = [
    ("GET", "/admin/wipe", summary),
    ("POST", "/admin/wipe", wipe),
]
