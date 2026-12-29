"""The daily maintenance run (api/_lib/maintenance.js runDailyMaintenance): seven independent
steps, in Node's order:

1. expired and idle sessions purged (core.security.sessions);
2. draft summaries Redis has let expire removed from the pipeline;
3. offers not accepted in time lapse, the customer emailed (workflow.maintenance);
4. one overdue digest about cases past the decision target (staff.notify);
5. closed applications past their retention period deleted with their files, and old audit
   entries (privacy.retention);
6. LMS: interrupted sends become "uncertain", queued or failed ones are retried up to the
   cap, and payouts are pulled (applications.lms_sync);
7. files of drafts that expired out of Redis swept from storage.

One failing is logged and leaves its part of the summary ``null`` (sessionsPurged
``false``); the others still run, exactly as Node. The summary is stored under
``los:cron:last-run`` for GET /admin/health. When it runs (Celery beat, the HTTP cron
endpoint, Admin → System health) and how repeats are avoided is in staff/scheduler.py.
A step whose module cannot be imported is skipped with a warning (``null``) when it has work
due, never claiming work it did not do.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from pathlib import Path

from django.conf import settings
from django.utils.module_loading import import_string

from core.kv import kv
from core.security.sessions import purge_expired_sessions
from core.settings_store import get_setting

from .db import execute, fetch_all, fetch_one, now
from .integrations import get_lms_config, lms_has_credentials
from .notify import send_overdue_digest

log = logging.getLogger("los.cron")

CRON_LAST_RUN_KEY = "los:cron:last-run"
LAST_RUN_TTL = 30 * 24 * 60 * 60
DRAFT_TTL_SECONDS = 7 * 24 * 60 * 60
DAY = dt.timedelta(days=1)

# Steps implemented by their own modules: the dotted path of each implementation.
STEP_IMPLEMENTATIONS = {
    "expire_offers": "workflow.maintenance.expire_offers",  # (origin) -> int
    "apply_retention": "privacy.retention.apply_retention",  # () -> dict
    "retry_due_syncs": "applications.lms_sync.retry_due_syncs",  # () -> {"attempted"}
    "pull_disbursements": "applications.lms_sync.pull_disbursements",  # () -> {"checked", "disbursed"}
}


class StepNotPorted(RuntimeError):
    """A step has work due but its module is not ported yet: skipped, as a failed step."""


def _implementation(name: str):
    try:
        return import_string(STEP_IMPLEMENTATIONS[name])
    except ImportError:
        return None


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


def purge_expired_draft_summaries() -> int:
    """api/_lib/drafts.js: drafts Redis has let expire leave the pipeline too."""
    return len(fetch_all("DELETE FROM application_drafts WHERE expires_at < %s RETURNING id", [now()]))


def expire_offers(origin: str) -> int:
    implementation = _implementation("expire_offers")
    if implementation:
        return implementation(origin)
    due = fetch_one("SELECT count(*)::int AS count FROM applications WHERE status = 'approved' AND offer_expires_at < %s", [now()])["count"]
    if due:
        raise StepNotPorted(f"{due} offers are due to expire; the workflow module does that")
    return 0


# status → (retention setting field, the column it is counted from) (api/_lib/retention.js RULES)
RETENTION_RULES = [
    ("declined", "declinedDays", "decided_at"),
    ("withdrawn", "withdrawnDays", "withdrawn_at"),
    ("expired", "expiredDays", "offer_expires_at"),
    ("disbursed", "disbursedDays", "updated_at"),
]


def apply_retention() -> dict:
    implementation = _implementation("apply_retention")
    if implementation:
        return implementation()
    policy = get_setting("retention") or {}
    removed: dict = {}
    for status, field, since in RETENTION_RULES:
        days = policy.get(field)
        if not days:
            continue
        cutoff = now() - dt.timedelta(milliseconds=float(days) * 86400000)
        due = fetch_one(
            f"SELECT count(*)::int AS count FROM (SELECT id FROM applications WHERE status = %s AND ({since} < %s OR ({since} IS NULL AND updated_at < %s)) LIMIT 500) due",
            [status, cutoff, cutoff],
        )["count"]
        if due:
            raise StepNotPorted(f"{due} {status} applications are due for deletion; the privacy module does that")
        removed[status] = 0
    if policy.get("auditLogDays"):
        cutoff = now() - dt.timedelta(milliseconds=float(policy["auditLogDays"]) * 86400000)
        removed["auditEntries"] = len(fetch_all("DELETE FROM audit_log WHERE at < %s RETURNING id", [cutoff]))
    total = sum(removed.values())
    if total:
        from core.json import dumps

        execute("INSERT INTO audit_log (actor_label, action, detail) VALUES ('System', 'retention.purged', %s::jsonb)", [dumps(removed)])
    return removed


def release_stale_sends() -> None:
    """A stuck 'sending' (the instance died mid-sync) becomes 'uncertain'."""
    execute(
        "UPDATE applications SET lms_sync_status = 'uncertain', lms_error = %s WHERE lms_sync_status = 'sending' AND updated_at < %s",
        ["The sync was interrupted. Check the LMS before sending again.", now() - dt.timedelta(minutes=15)],
    )


def _lms_ready() -> bool:
    config = get_lms_config()
    if not config or not lms_has_credentials(config):
        return False
    if config.get("provider") != "frappe":
        raise RuntimeError(f'Unknown LMS provider "{config.get("provider")}".')
    return True


def retry_due_syncs() -> dict:
    if not _lms_ready():
        return {"attempted": 0}
    implementation = _implementation("retry_due_syncs")
    if implementation:
        return implementation()
    raise StepNotPorted("an LMS is configured; the lms module retries syncs")


def pull_disbursements() -> dict:
    if not _lms_ready():
        return {"checked": 0, "disbursed": 0}
    implementation = _implementation("pull_disbursements")
    if implementation:
        return implementation()
    raise StepNotPorted("an LMS is configured; the lms module pulls payouts")


# api/_lib/blob.js blobFolderName (sanitizeSegment, not a filename)
def blob_folder_name(segment) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._@-]+", "-", str(segment))
    cleaned = re.sub(r"\.{2,}", ".", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    cleaned = re.sub(r"^[-.]+|[-.]+$", "", cleaned)
    return (cleaned or "file")[:120]


def sweep_draft_files() -> dict:
    """Files of drafts that expired out of Redis (stored files have no TTL)."""
    root = Path(settings.LOCAL_BLOB_DIR)
    indexed = fetch_all("SELECT email FROM application_drafts WHERE expires_at > %s", [now()])
    live_folders = {blob_folder_name(row["email"]) for row in indexed}
    oldest = now() - dt.timedelta(seconds=DRAFT_TTL_SECONDS)
    draft_exists: dict = {}
    scanned = deleted = 0
    base = root / "drafts"
    if not base.is_dir():
        return {"scanned": 0, "deleted": 0}
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        scanned += 1
        pathname = path.relative_to(root).as_posix()
        parts = pathname.split("/")
        folder = parts[1] if len(parts) > 1 else ""
        uploaded = dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc)
        if not folder or folder in live_folders or uploaded > oldest:
            continue
        if folder not in draft_exists:
            draft_exists[folder] = bool(kv.exists(f"draft:{folder}"))
        if draft_exists[folder]:
            continue
        path.unlink(missing_ok=True)
        deleted += 1
    return {"scanned": scanned, "deleted": deleted}


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------


def _warn(step: str, error: BaseException) -> None:
    log.warning("[cron] %s skipped: %s", step, error)


# Beat's once-a-day digest guard: a run that takes over an interrupted one must not nudge
# every officer twice. The HTTP cron and Admin's "Run now" keep Node's behaviour (no guard).
DIGEST_ONCE_SECONDS = 36 * 60 * 60


def run_daily_maintenance(origin: str, *, digest_once_key: str | None = None) -> dict:
    """The seven steps. `digest_once_key` (beat only) makes the overdue digest go out once per
    key: a replay still counts the overdue cases, but does not notify again."""
    sessions_purged = True
    try:
        purge_expired_sessions()
    except Exception as error:  # noqa: BLE001
        sessions_purged = False
        _warn("session purge", error)

    drafts_expired = None
    try:
        drafts_expired = purge_expired_draft_summaries()
    except Exception as error:  # noqa: BLE001
        _warn("draft expiry", error)

    offers_expired = None
    try:
        offers_expired = expire_offers(origin)
    except Exception as error:  # noqa: BLE001
        _warn("offer expiry", error)

    overdue = None
    try:
        if digest_once_key and kv.set(digest_once_key, 1, nx=True, ex=DIGEST_ONCE_SECONDS) is None:
            log.info("[cron] overdue digest already sent (%s); counting only", digest_once_key)
            overdue = send_overdue_digest(origin=origin, notify=False)
        else:
            overdue = send_overdue_digest(origin=origin)
    except Exception as error:  # noqa: BLE001
        _warn("overdue digest", error)

    retention = None
    try:
        retention = apply_retention()
    except Exception as error:  # noqa: BLE001
        _warn("retention", error)

    lms = None
    try:
        release_stale_sends()
        lms = {**retry_due_syncs(), **pull_disbursements()}
    except Exception as error:  # noqa: BLE001
        _warn("LMS retry", error)

    files = None
    try:
        files = sweep_draft_files()
    except Exception as error:  # noqa: BLE001
        _warn("draft file sweep", error)

    summary = {
        "scanned": (files or {}).get("scanned", 0),
        "deleted": (files or {}).get("deleted", 0),
        "sessionsPurged": sessions_purged,
        "draftsExpired": drafts_expired,
        "lms": lms,
        "offersExpired": offers_expired,
        "retention": retention,
        "overdue": overdue,
    }
    from core.security._js import iso_string

    try:
        kv.set(CRON_LAST_RUN_KEY, {"at": iso_string(dt.datetime.now(dt.timezone.utc)), **summary}, ex=LAST_RUN_TTL)
    except Exception:  # noqa: BLE001 - .catch(() => {})
        pass
    return summary
