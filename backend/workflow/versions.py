"""Workflow versions on the existing tables; shared Redis cache with write invalidation.

Default publication belongs to database setup (keep-or-fix #3), never a GET.
"""
import json
import logging

from django.db import connection, transaction

from core.json import dumps
from core.security._js import truncate_to_ms
from core.kv import kv
from staff.db import execute, fetch_all, fetch_one, now
from .definition import FINALS, analyze
from .legacy import legacy_to_workflow, legacy_state_of, with_current_stage_names

log = logging.getLogger(__name__)
CACHE_PREFIX = "los:cache:workflow-version:"
COLUMNS = '''id, version, status, definition, legacy, note, created_by AS "createdBy",
    published_by AS "publishedBy", published_at AS "publishedAt", created_at AS "createdAt", updated_at AS "updatedAt"'''


def invalidate():
    try:
        keys = list(kv.client.scan_iter(match=CACHE_PREFIX + "*", count=500))
        if keys:
            kv.delete(*keys)
    except Exception:
        log.warning("Workflow cache invalidation failed; cached versions expire", exc_info=True)


def with_analysis(row):
    result = {key: row[key] for key in ("version", "legacy", "definition", "publishedAt")}
    result["analysis"] = analyze(result["definition"])
    return result


def cached(row):
    key = CACHE_PREFIX + str(row["version"])
    try:
        saved = kv.get(key)
    except Exception:
        saved = None
    if isinstance(saved, dict):
        return with_analysis(saved)
    payload = {key: row[key] for key in ("version", "legacy", "definition", "publishedAt")}
    try:
        kv.set(key, json.loads(dumps(payload)), ex=300)
    except Exception:
        log.warning("Workflow cache unavailable; using database", exc_info=True)
    return with_analysis(payload)


def get_published_workflow():
    row = fetch_one(f"SELECT {COLUMNS} FROM workflow_versions WHERE status = 'published' ORDER BY version DESC LIMIT 1")
    if row is None:
        raise RuntimeError("Workflow defaults are missing. Run manage.py migrate or ensure_defaults.")
    return cached(row)


def get_workflow_version(version):
    if not version:
        return get_published_workflow()
    row = fetch_one(f"SELECT {COLUMNS} FROM workflow_versions WHERE version = %s AND status <> 'draft' LIMIT 1", [version])
    return cached(row) if row else get_published_workflow()


def get_draft_workflow():
    return fetch_one(f"SELECT {COLUMNS} FROM workflow_versions WHERE status = 'draft' LIMIT 1")


def save_draft_workflow(definition, note, actor):
    draft = get_draft_workflow()
    if draft:
        result = fetch_one(f"UPDATE workflow_versions SET definition = %s::jsonb, note = %s, updated_at = %s WHERE id = %s RETURNING {COLUMNS}", [dumps(definition), note, now(), draft["id"]])
    else:
        result = fetch_one(f"INSERT INTO workflow_versions (status, definition, note, created_by) VALUES ('draft', %s::jsonb, %s, %s) RETURNING {COLUMNS}", [dumps(definition), note, (actor or {}).get("id")])
    invalidate()
    return result


def discard_draft_workflow():
    execute("DELETE FROM workflow_versions WHERE status = 'draft'")
    invalidate()


def publish_draft_workflow(actor, note):
    with transaction.atomic():
        draft = fetch_one(f"SELECT {COLUMNS} FROM workflow_versions WHERE status = 'draft' LIMIT 1 FOR UPDATE")
        if not draft:
            return None
        maximum = fetch_one("SELECT coalesce(max(version), 0)::int AS max FROM workflow_versions")["max"]
        stamp = now()
        execute("UPDATE workflow_versions SET status = 'retired', updated_at = %s WHERE status = 'published'", [stamp])
        published = fetch_one(f"UPDATE workflow_versions SET status = 'published', version = %s, legacy = false, note = %s, published_by = %s, published_at = %s, updated_at = %s WHERE id = %s RETURNING {COLUMNS}", [maximum + 1, note or draft["note"], (actor or {}).get("id"), stamp, stamp, draft["id"]])
    invalidate()
    return cached(published)


def list_workflow_history():
    rows = fetch_all('''SELECT version, status, legacy, note, published_at AS "publishedAt", published_by AS "publishedBy"
        FROM workflow_versions WHERE status <> 'draft' ORDER BY version DESC LIMIT 30''')
    counts = fetch_all("SELECT workflow_version AS version, count(*)::int AS count FROM applications WHERE state <> ALL(%s::text[]) GROUP BY workflow_version", [list(FINALS)])
    opened = {row["version"]: row["count"] for row in counts}
    return [{**row, "openCases": opened.get(row["version"], 0)} for row in rows]


def legacy_settings(db=None):
    from core.settings_store import merge_deep, setting_default
    rows = fetch_all("SELECT key, value FROM settings WHERE key = ANY(%s)", [["workflow", "offers", "lms", "stages"]], db=db)
    saved = {row["key"]: row["value"] for row in rows}
    return {key: merge_deep(setting_default(key), saved.get(key, {})) for key in ("workflow", "offers", "lms", "stages")}


def map_cases_onto(target, *, from_versions=(), db=None):
    rows = fetch_all('''SELECT id, status, loan_type AS "loanType", stage_progress AS "stageProgress", state, updated_at AS "updatedAt"
        FROM applications WHERE state IS NULL OR (workflow_version = ANY(%s::int[]) AND state <> ALL(%s::text[]))''', [list(from_versions), list(FINALS)], db=db)
    waiting_ids = [row["id"] for row in rows if row["status"] == "info_requested"]
    events = fetch_all('''SELECT application_id AS id, from_status AS status FROM application_events
        WHERE application_id = ANY(%s::uuid[]) AND to_status = 'info_requested' ORDER BY at''', [waiting_ids], db=db) if waiting_ids else []
    waiting = {event["id"]: event["status"] for event in events}
    for row in rows:
        old_state = next((state for state in target["definition"]["states"] if state["id"] == row["state"]), None)
        keep = old_state and old_state["type"] != "final" and not old_state.get("trackProgress") and (
            target["analysis"]["categories"].get(old_state["id"]) == row["status"] or (row["status"] == "info_requested" and old_state.get("askApplicant")))
        state = old_state["id"] if keep else legacy_state_of(target["definition"], row, waiting.get(row["id"]))
        execute('''UPDATE applications SET state = %s, workflow_version = %s,
            state_entered_at = CASE WHEN %s THEN state_entered_at ELSE %s END WHERE id = %s''',
                [state, target["version"], bool(row["state"]), truncate_to_ms(row["updatedAt"]), row["id"]], db=db)
    return len(rows)


def regenerate_legacy_workflow(actor=None, *, db=None, clear_cache=True):
    db = db if db is not None else connection
    with transaction.atomic(using=db.alias):
        execute("LOCK TABLE workflow_versions IN SHARE ROW EXCLUSIVE MODE", db=db)
        current = fetch_one(f"SELECT {COLUMNS} FROM workflow_versions WHERE status = 'published' ORDER BY version DESC LIMIT 1", db=db)
        if not current:
            raise RuntimeError("Workflow defaults are missing. Run manage.py migrate or ensure_defaults.")
        if not current["legacy"]:
            return with_analysis(current)
        definition = legacy_to_workflow(legacy_settings(db))
        if definition == current["definition"]:
            return with_analysis(current)
        maximum = fetch_one("SELECT coalesce(max(version), 0)::int AS max FROM workflow_versions", db=db)["max"]
        stamp = now()
        execute("UPDATE workflow_versions SET status = 'retired', updated_at = %s WHERE status = 'published'", [stamp], db=db)
        published = fetch_one(f'''INSERT INTO workflow_versions (version, status, definition, legacy, note, published_by, published_at)
            VALUES (%s, 'published', %s::jsonb, true, 'Updated from the settings.', %s, %s) RETURNING {COLUMNS}''',
                              [maximum + 1, dumps(definition), (actor or {}).get("id"), stamp], db=db)
        target = with_analysis(published)
        older = fetch_all("SELECT version FROM workflow_versions WHERE legacy = true AND version <> %s", [target["version"]], db=db)
        map_cases_onto(target, from_versions=[row["version"] for row in older], db=db)
    if clear_cache:
        invalidate()
    return target


def prepare_workflows(db=None, *, clear_cache=True):
    """Move Node's first-read setup into deployment setup (#3); GETs never call this."""
    db = db if db is not None else connection
    with transaction.atomic(using=db.alias):
        execute("LOCK TABLE workflow_versions IN SHARE ROW EXCLUSIVE MODE", db=db)
        current = fetch_one(f"SELECT {COLUMNS} FROM workflow_versions WHERE status = 'published' ORDER BY version DESC LIMIT 1", db=db)
        if current is None:
            current = fetch_one(f'''INSERT INTO workflow_versions (version, status, definition, legacy, note, published_at)
                VALUES (1, 'published', %s::jsonb, true, 'Made from the existing settings.', %s) RETURNING {COLUMNS}''',
                                [dumps(legacy_to_workflow(legacy_settings(db))), now()], db=db)
            map_cases_onto(with_analysis(current), db=db)
        if current["legacy"]:
            target = regenerate_legacy_workflow(db=db, clear_cache=False)
        else:
            draft = fetch_one(f"SELECT {COLUMNS} FROM workflow_versions WHERE status = 'draft' LIMIT 1", db=db)
            renamed_draft = with_current_stage_names(draft["definition"]) if draft else None
            if renamed_draft:
                execute("UPDATE workflow_versions SET definition = %s::jsonb, updated_at = %s WHERE id = %s", [dumps(renamed_draft), now(), draft["id"]], db=db)
            renamed = with_current_stage_names(current["definition"])
            if renamed:
                maximum = fetch_one("SELECT coalesce(max(version), 0)::int AS max FROM workflow_versions", db=db)["max"]
                stamp = now()
                execute("UPDATE workflow_versions SET status = 'retired', updated_at = %s WHERE status = 'published'", [stamp], db=db)
                published = fetch_one(f'''INSERT INTO workflow_versions (version, status, definition, legacy, note, published_at)
                    VALUES (%s, 'published', %s::jsonb, false, %s, %s) RETURNING {COLUMNS}''',
                                      [maximum + 1, dumps(renamed), 'Stages brought in line: Pre-screening; Appraisal values the collateral (secured loans only); Underwriting checks and decides; Offer Issuance; Loan Booking.', stamp], db=db)
                execute("UPDATE applications SET workflow_version = %s WHERE workflow_version = %s AND state <> ALL(%s::text[])", [published["version"], current["version"], list(FINALS)], db=db)
                current = published
            target = with_analysis(current)
    if clear_cache:
        invalidate()
    return target
