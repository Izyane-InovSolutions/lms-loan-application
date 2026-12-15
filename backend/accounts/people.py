"""Users as the auth handlers read and show them (api/_lib/auth/sessions.js publicUser, roleLabel)."""

from __future__ import annotations

import json
import uuid
from typing import Any

from django.db import connection

from core.roles import ROLES
from core.security._js import from_epoch_ms, now_ms

_JSON_OIDS = (114, 3802)


def now():
    """`new Date()`: the current time at millisecond precision."""
    return from_epoch_ms(now_ms())


def _row_dict(cursor, row) -> dict:
    out = {}
    for column, value in zip(cursor.description, row):
        if isinstance(value, uuid.UUID):
            value = str(value)
        elif isinstance(value, str) and getattr(column, "type_code", None) in _JSON_OIDS:
            value = json.loads(value)
        out[column.name] = value
    return out


def fetch_one(sql: str, params=()) -> dict | None:
    with connection.cursor() as cursor:
        cursor.execute(sql, list(params))
        row = cursor.fetchone()
        return _row_dict(cursor, row) if row is not None else None


def fetch_all(sql: str, params=()) -> list[dict]:
    with connection.cursor() as cursor:
        cursor.execute(sql, list(params))
        return [_row_dict(cursor, row) for row in cursor.fetchall()]


def execute(sql: str, params=()) -> int:
    with connection.cursor() as cursor:
        cursor.execute(sql, list(params))
        return cursor.rowcount


def user_by_email(address: str) -> dict | None:
    return fetch_one("select * from users where email = %s limit 1", [address])


def user_by_id(user_id: Any) -> dict | None:
    return fetch_one("select * from users where id = %s limit 1", [str(user_id)])


def role_label(role: Any) -> Any:
    """src/domain/roles.js roleLabel on the server: the built-in label, else the key itself."""
    entry = ROLES.get(role) if isinstance(role, str) else None
    return (entry or {}).get("label") or role


def public_user(user: dict) -> dict:
    """publicUser: what the browser may see of a user row (snake_case columns)."""
    out = {
        "id": user.get("id"),
        "email": user.get("email"),
        "name": user.get("name"),
        "phone": user.get("phone"),
        "role": user.get("role"),
        "status": user.get("status"),
        "managerId": user.get("manager_id"),
        "partnerId": user.get("partner_id"),
        "branchId": user.get("branch_id"),
        "referralCode": user.get("referral_code"),
        "approvalMin": user.get("approval_min") if user.get("approval_min") is not None else 0,
        "approvalMax": user.get("approval_max"),
        "isDemo": user.get("is_demo"),
        "lastLoginAt": user.get("last_login_at"),
        "createdAt": user.get("created_at"),
        "notificationPrefs": user.get("notification_prefs") or {},
        "twoFactorEnabled": bool(user.get("totp_enabled_at")),
    }
    # Present when the user came from the session (an empty list is still present, as in JS).
    if user.get("permissions") is not None:
        out["permissions"] = user["permissions"]
        out["scope"] = user.get("scope")
        out["roleLabel"] = user.get("roleLabel")
    return out
