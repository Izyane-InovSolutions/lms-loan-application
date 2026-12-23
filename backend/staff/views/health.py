"""Browser error reporting and system health (api/_handlers/health.js)."""
import hashlib
import json
import math
import os
import re
import time

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail, report_error
from core.kv import kv
from core.rbac import require_user
from core.security.client_ip import client_ip, header
from staff.db import execute, fetch_all, fetch_one, now
from staff.inputs import text
from staff.integrations import check_blob_store, describe_ai_health, describe_crb, describe_lms, sms_configured
from staff.links import app_origin
from staff.maintenance import CRON_LAST_RUN_KEY
from staff.scheduler import requested_run


@documented("POST", "/api/v1/client-errors")
def client_error(request):
    address = client_ip(request) or "unknown"
    key = "los:client-errors:" + hashlib.sha256(address.encode()).hexdigest()
    count = kv.incr(key)
    if count == 1:
        kv.expire(key, 3600)
    if count > 30:
        return {"ok": True}
    data = body(request)
    data = data if isinstance(data, dict) else {}
    page = re.sub(r"[?#].*$", "", text(data.get("url"), 300))
    route = re.sub(r"[0-9a-f-]{36}", ":id", re.sub(r"^https?://[^/]+", "", page), flags=re.I)
    report_error("browser", text(data.get("message"), 500) or "Unknown browser error", stack=text(data.get("stack"), 4000) or None, route=route or None, detail={"userAgent": (header(request, "user-agent") or "")[:200]})
    return {"ok": True}


@documented("GET", "/api/v1/admin/health")
def health(request):
    require_user(request, permission="system.health")
    started = time.monotonic()
    try:
        fetch_one("SELECT 1")
        database = {"ok": True, "milliseconds": int((time.monotonic() - started) * 1000)}
    except Exception as error:
        database = {"ok": False, "message": str(error)}
    condition = "" if request.search_params.get("resolved") == "1" else " WHERE resolved_at IS NULL"
    errors = fetch_all('''SELECT id, fingerprint, source, message, stack, route, detail, count,
        first_seen_at AS "firstSeenAt", last_seen_at AS "lastSeenAt", resolved_at AS "resolvedAt"
        FROM error_reports''' + condition + " ORDER BY last_seen_at DESC LIMIT 100")
    opened = fetch_one("SELECT count(*)::int AS count FROM error_reports WHERE resolved_at IS NULL")["count"]
    try:
        last = kv.get(CRON_LAST_RUN_KEY)
    except Exception:
        last = None
    try:
        kv.exists("los:health:probe")
        redis_ok = True
    except Exception:
        redis_ok = False
    return {"checks": {
        "database": {**database, "kind": "postgres" if os.environ.get("DATABASE_URL") else "local"},
        "storage": check_blob_store(), "redis": {"ok": redis_ok, "kind": "Redis"},
        "email": {"ok": bool(os.environ.get("EMAIL_HOST") and os.environ.get("EMAIL_HOST_USER"))},
        "lms": describe_lms(), "ai": describe_ai_health(), "crb": describe_crb(),
        "sms": {"ok": sms_configured()}, "virusScan": {"ok": bool(os.environ.get("CLAMAV_HOST"))},
        "secretsKey": {"ok": bool(os.environ.get("LOS_SECRETS_KEY"))},
    }, "cron": last or None, "errors": errors, "openErrors": opened}


@documented("POST", "/api/v1/admin/health/errors/{id}/resolve")
def resolve(request, id):
    actor = require_user(request, permission="system.health")
    try:
        number = float(id.strip() or 0)
    except ValueError:
        number = math.nan
    if not math.isfinite(number) or not number.is_integer():
        fail(404, "Not found.", "not_found")
    execute("UPDATE error_reports SET resolved_at = %s, detail = detail || %s::jsonb WHERE id = %s", [now(), json.dumps({"resolvedBy": actor["name"]}), int(number)])
    return {"ok": True}


@documented("POST", "/api/v1/admin/health/run-maintenance")
def maintenance(request):
    actor = require_user(request, permission="system.health")
    # Runs now, as Node does; waits first for a run already in progress (staff/scheduler.py).
    result = requested_run(app_origin(request), source="admin")
    record_audit(request=request, actor=actor, action="system.maintenance_run", detail=result)
    return result


ROUTES = [("POST", "/admin/health/run-maintenance", maintenance), ("POST", "/client-errors", client_error), ("GET", "/admin/health", health), ("POST", "/admin/health/errors/:id/resolve", resolve)]
