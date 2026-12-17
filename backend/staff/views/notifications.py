"""The signed-in staff member's bell and email preference."""
import json
import re

from core.contract import documented
from core.http import body
from core.rbac import require_user
from core.security._js import js_string, js_truthy
from staff.db import execute, fetch_all, fetch_one, now


def unread(user_id):
    return fetch_one("SELECT count(*)::int AS count FROM notifications WHERE user_id = %s AND read_at IS NULL", [user_id])["count"]


def payload(request):
    data = body(request)
    return data if isinstance(data, dict) else {}


@documented("GET", "/api/v1/notifications")
def list_all(request):
    viewer = require_user(request, staff=True)
    rows = fetch_all('''SELECT id, user_id AS "userId", type, title, body, application_id AS "applicationId",
        read_at AS "readAt", emailed_at AS "emailedAt", created_at AS "createdAt"
        FROM notifications WHERE user_id = %s ORDER BY created_at DESC LIMIT 30''', [viewer["id"]])
    return {"notifications": rows, "unread": unread(viewer["id"])}


@documented("POST", "/api/v1/notifications/read")
def mark_read(request):
    viewer = require_user(request, staff=True)
    data = payload(request)
    ids = [js_string(value) for value in data.get("ids", []) if re.fullmatch(r"[0-9a-f-]{36}", js_string(value), re.I)] if isinstance(data.get("ids"), list) else []
    condition = "" if js_truthy(data.get("all")) else " AND id = ANY(%s::uuid[])"
    values = [now(), viewer["id"]] + ([] if not condition else [ids or ["00000000-0000-0000-0000-000000000000"]])
    execute("UPDATE notifications SET read_at = %s WHERE user_id = %s AND read_at IS NULL" + condition, values)
    return {"unread": unread(viewer["id"])}


@documented("PUT", "/api/v1/me/preferences")
def preferences(request):
    viewer = require_user(request, staff=True)
    prefs = {**(viewer.get("notificationPrefs") or {}), "email": payload(request).get("email") is not False}
    execute("UPDATE users SET notification_prefs = %s::jsonb, updated_at = %s WHERE id = %s", [json.dumps(prefs), now(), viewer["id"]])
    return {"notificationPrefs": prefs}


ROUTES = [("GET", "/notifications", list_all), ("POST", "/notifications/read", mark_read), ("PUT", "/me/preferences", preferences)]
