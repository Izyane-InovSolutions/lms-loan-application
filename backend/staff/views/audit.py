"""Audit filters and cursor paging (api/_handlers/audit.js)."""

import datetime as dt
import math
import re

from core.contract import documented
from core.http import fail
from core.rbac import require_user
from staff.db import fetch_all
from staff.inputs import text

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z", re.I)
SELECT = '''id, at, actor_id AS "actorId", actor_label AS "actorLabel", action,
    entity_type AS "entityType", entity_id AS "entityId", detail, ip, user_agent AS "userAgent"'''


def date_value(value):
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


@documented("GET", "/api/v1/audit")
def list_audit(request):
    require_user(request, permission="audit.view")
    query = request.search_params
    clauses, values = [], []

    def where(clause, *params):
        clauses.append(clause)
        values.extend(params)

    action = text(query.get("action"), 100)
    if action:
        where("action ILIKE %s" if action.endswith(".") else "action = %s", action + "%" if action.endswith(".") else action)
    actor = query.get("actor")
    if actor:
        if not UUID.fullmatch(actor):
            fail(400, "That person id is not valid.", "invalid_actor")
        where("actor_id = %s", actor)
    entity = text(query.get("entity"), 200)
    if entity:
        parts = entity.split(":")
        where("entity_type = %s", parts[0])
        if len(parts) > 1 and parts[1]:
            where("entity_id = %s", parts[1])
    search = text(query.get("q"), 100)
    if search:
        pattern = "%" + re.sub(r"[%_\\]", lambda m: "\\" + m[0], search) + "%"
        where("(actor_label ILIKE %s OR action ILIKE %s OR entity_id ILIKE %s OR detail::text ILIKE %s)", *([pattern] * 4))
    start = date_value(query.get("from"))
    if start:
        where("at >= %s", start)
    end_raw = query.get("to")
    end = date_value(end_raw)
    if end:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", end_raw):
            end = end.replace(hour=23, minute=59, second=59, microsecond=999000)
        where("at <= %s", end)
    try:
        before = float(query.get("before") or 0)
        if math.isfinite(before) and before.is_integer() and before > 0:
            where("id < %s", int(before))
    except ValueError:
        pass
    condition = " WHERE " + " AND ".join(clauses) if clauses else ""
    rows = fetch_all(f"SELECT {SELECT} FROM audit_log{condition} ORDER BY id DESC LIMIT 51", values)
    entries = rows[:50]
    return {"entries": entries, "nextCursor": entries[-1]["id"] if len(rows) > 50 else None}


@documented("GET", "/api/v1/audit/actions")
def list_actions(request):
    require_user(request, permission="audit.view")
    return {"actions": fetch_all("SELECT action, count(*)::int AS count FROM audit_log GROUP BY action ORDER BY action")}


ROUTES = [("GET", "/audit", list_audit), ("GET", "/audit/actions", list_actions)]
