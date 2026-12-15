"""Staff account helpers shared with sign-in: the public view of a user
(api/_lib/auth/sessions.js publicUser) and one-time password links (api/_handlers/auth.js
issuePasswordLink, used by invites, admin-sent links and "forgot password")."""

from __future__ import annotations

import datetime as dt
import logging
from urllib.parse import quote

from core.roles import ROLES
from core.security.tokens import hash_token, new_token

from .db import execute, now
from .links import secret_link_origin

log = logging.getLogger("los.staff")

INVITE_TTL = dt.timedelta(days=7)
RESET_TTL = dt.timedelta(hours=1)
# The characters encodeURIComponent leaves as they are.
_URI_COMPONENT_SAFE = "-_.!~*'()"


def _get(user: dict, snake: str, camel: str):
    if snake in user:
        return user[snake]
    return user.get(camel)


def public_user(user: dict) -> dict:
    """``publicUser``: from a users row (snake_case columns, or camelCase keys)."""
    out = {
        "id": _get(user, "id", "id"),
        "email": _get(user, "email", "email"),
        "name": _get(user, "name", "name"),
        "phone": _get(user, "phone", "phone"),
        "role": _get(user, "role", "role"),
        "status": _get(user, "status", "status"),
        "managerId": _get(user, "manager_id", "managerId"),
        "partnerId": _get(user, "partner_id", "partnerId"),
        "branchId": _get(user, "branch_id", "branchId"),
        "referralCode": _get(user, "referral_code", "referralCode"),
        "approvalMin": _get(user, "approval_min", "approvalMin"),
        "approvalMax": _get(user, "approval_max", "approvalMax"),
        "isDemo": _get(user, "is_demo", "isDemo"),
        "lastLoginAt": _get(user, "last_login_at", "lastLoginAt"),
        "createdAt": _get(user, "created_at", "createdAt"),
        "notificationPrefs": _get(user, "notification_prefs", "notificationPrefs"),
        "twoFactorEnabled": bool(_get(user, "totp_enabled_at", "totpEnabledAt")),
    }
    out["partnerId"] = out["partnerId"] if out["partnerId"] is not None else None
    out["branchId"] = out["branchId"] if out["branchId"] is not None else None
    out["approvalMin"] = 0 if out["approvalMin"] is None else out["approvalMin"]
    out["notificationPrefs"] = out["notificationPrefs"] or {}
    if user.get("permissions"):
        out.update({"permissions": user["permissions"], "scope": user.get("scope"), "roleLabel": user.get("roleLabel")})
    return out


def role_label(role) -> str:
    """src/domain/roles.js roleLabel on the server: the built-in label, or the key."""
    return (ROLES.get(role) or {}).get("label") or role


def issue_password_link(request, *, user: dict, purpose: str, actor: dict | None) -> dict:
    """A one-time link to set a password: ``{"emailed": bool, "url": str}``. A new link replaces
    any outstanding one. A failed email is logged and reported as ``emailed: False``."""
    from core.email import send_password_link_email

    origin = secret_link_origin(request)
    token = new_token()
    ttl = INVITE_TTL if purpose == "invite" else RESET_TTL
    user_id = _get(user, "id", "id")
    execute("DELETE FROM password_tokens WHERE user_id = %s AND used_at IS NULL", [user_id])
    execute(
        "INSERT INTO password_tokens (id, user_id, purpose, expires_at, created_by) VALUES (%s, %s, %s, %s, %s)",
        [hash_token(token), user_id, purpose, now() + ttl, (actor or {}).get("id")],
    )
    # encodeURIComponent: base64url tokens need no escaping, but keep the same rule.
    url = f"{origin}/admin/set-password?token={quote(token, safe=_URI_COMPONENT_SAFE)}"
    try:
        send_password_link_email(
            _get(user, "email", "email"),
            name=_get(user, "name", "name"),
            url=url,
            purpose=purpose,
            invited_by=(actor or {}).get("name"),
            role_label=role_label(_get(user, "role", "role")),
        )
        return {"emailed": True, "url": url}
    except Exception as error:  # noqa: BLE001 - Node: catch → emailed:false
        log.warning("[auth] could not email %s link: %s", purpose, error)
        return {"emailed": False, "url": url}
