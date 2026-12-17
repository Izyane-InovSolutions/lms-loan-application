"""Removing closed applications (api/_lib/retention.js).

`delete_applications` is used by erasure (privacy/views.py) and `apply_retention` by the daily
maintenance run (staff/maintenance.py STEP_IMPLEMENTATIONS["apply_retention"]).
"""
from __future__ import annotations

import datetime as dt
import logging

from configuration.blob import delete_blobs
from core.json import dumps
from core.security._js import js_truthy
from core.settings_store import get_setting
from staff.db import execute, fetch_all, now
from staff.views.users import js_to_number

log = logging.getLogger("los.retention")

DAY_MS = 24 * 60 * 60 * 1000

# status → the settings field giving its retention, and the column it is counted from.
RULES = [
    ("declined", "declinedDays", "decided_at"),
    ("withdrawn", "withdrawnDays", "withdrawn_at"),
    ("expired", "expiredDays", "offer_expires_at"),
    ("disbursed", "disbursedDays", "updated_at"),
]


def delete_applications(ids) -> int:
    """Deletes applications (their rows cascade) after removing their stored files; returns
    how many rows went. Sample documents (demo/) are shared by every demo case and stay."""
    ids = list(ids)
    if not ids:
        return 0
    documents = fetch_all("SELECT url, pathname FROM application_documents WHERE application_id = ANY(%s::uuid[])", [ids])
    try:
        delete_blobs([document for document in documents if not str(document.get("pathname")).startswith("demo/")])
    except Exception as error:  # noqa: BLE001 - Node: .catch(console.warn)
        log.warning("[retention] some files were not removed: %s", error)
    return len(fetch_all("DELETE FROM applications WHERE id = ANY(%s::uuid[]) RETURNING id", [ids]))


def _cutoff(days) -> dt.datetime:
    # `Date.now() - days * DAY_MS`, with JS Number(days) (a period of `true` is one day, #6-#9).
    return now() - dt.timedelta(milliseconds=js_to_number(days) * DAY_MS)


def apply_retention() -> dict:
    """Cron: removes closed applications older than their retention period (Settings → Data
    retention), up to 500 per status per run, and audit entries older than their own period if
    one is set. Returns counts per status. A period left empty keeps those records."""
    policy = get_setting("retention") or {}
    removed: dict = {}
    for status, field, since in RULES:
        days = policy.get(field)
        if not js_truthy(days):
            continue
        cutoff = _cutoff(days)
        due = fetch_all(f"SELECT id FROM applications WHERE status = %s AND ({since} < %s OR ({since} IS NULL AND updated_at < %s)) LIMIT 500", [status, cutoff, cutoff])
        removed[status] = delete_applications(row["id"] for row in due)
    if js_truthy(policy.get("auditLogDays")):
        removed["auditEntries"] = len(fetch_all("DELETE FROM audit_log WHERE at < %s RETURNING id", [_cutoff(policy["auditLogDays"])]))
    if sum(removed.values()):
        execute("INSERT INTO audit_log (actor_label, action, detail) VALUES ('System', 'retention.purged', %s::jsonb)", [dumps(removed)])
    return removed
