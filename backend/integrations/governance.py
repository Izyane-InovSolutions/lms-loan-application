"""Who may touch integrations, and which changes need a second person.

The permissions here are their own, not four more in core/roles.py: that list is part of what GET /roles and
GET /auth/me already answer, is shared with Node, and is printed by pages this work doesn't change. An administrator
always has all four. Anybody else has what `access` grants their role, and granting it is itself a change that
somebody else approves, so nobody can give themselves a way in."""
from core.http import fail
from core.rbac import FORBIDDEN, require_user
from core.roles import list_roles
from staff.db import fetch_all
from staff.notify import notify_users

from .models import Governance

VIEW, MANAGE, SYNC, APPROVE = "integrations.view", "integrations.manage", "integrations.sync", "integrations.approve"
PERMISSIONS = {VIEW: "See connections, mappings, records, changes and health", MANAGE: "Set up connections, mappings and sources, and propose changes",
    SYNC: "Start and cancel synchronisations", APPROVE: "Approve or reject what somebody else proposed"}
AREAS = {"connections": "Putting a connection into service", "mappings": "Publishing a mapping", "sources": "Changing where a category comes from, and its policy",
    "overrides": "Using a value of ours in place of theirs", "records": "Matching records, and values managed here"}
DEFAULTS = {
    "approvals": {area: True for area in AREAS},
    "access": {},
    # A submitted application keeps the configuration it was submitted under, or follows today's until it is approved.
    # While the LOS is itself the source, cases follow Settings as they always have, unless `internalConfiguration` is keep.
    "applications": {"submitted": "keep", "internalConfiguration": "follow"},
    "notifications": {"repeatHours": 24},
    "history": {"itemDays": 90},
}


def policy():
    row = Governance.objects.filter(id=1).first()
    stored = row.policy if row else {}
    return {section: {**usual, **(stored.get(section) or {})} for section, usual in DEFAULTS.items()}


def needs_approval(area):
    return policy()["approvals"].get(area) is not False


def permissions_of(user):
    if user["role"] == "admin":
        return list(PERMISSIONS)
    granted = policy()["access"].get(user["role"]) or []
    return [permission for permission in PERMISSIONS if permission in granted or permission == VIEW and granted]


def require(request, permission):
    """The signed-in member of staff, if they hold this integration permission."""
    user = require_user(request, staff=True)
    if permission not in permissions_of(user):
        fail(403, FORBIDDEN, "forbidden")
    return user


def people_with(permission):
    granted = [role for role, held in policy()["access"].items() if permission in held]
    return [row["id"] for row in fetch_all("SELECT id FROM users WHERE status='active' AND role = ANY(%s::text[])", [["admin", *granted]])]


def tell(permission, title, words, *, but=None):
    """A notice to everybody who can act on it. `but` is whoever caused it."""
    import os
    notify_users([id for id in people_with(permission) if str(id) != str(but)], type="system", title=title, body=words, origin=os.environ.get("APP_URL"))


# ---------------------------------------------------------------------------
# Changing the policy
# ---------------------------------------------------------------------------


def choice(value, allowed, label):
    if value not in allowed:
        raise ValueError(f"{label} is one of: {', '.join(allowed)}.")
    return value


def whole(value, low, high, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value) or not low <= value <= high:
        raise ValueError(f"{label} is a whole number from {low} to {high}.")
    return int(value)


def check_policy(value):
    """The whole policy as it will be: what was sent over what is in force. ValueError in words for a person."""
    current = policy()
    unknown = sorted(set(value) - set(DEFAULTS))
    if unknown or not all(isinstance(section, dict) for section in value.values()):
        raise ValueError(f"The policy has these sections: {', '.join(DEFAULTS)}.")
    approvals = {**current["approvals"], **value.get("approvals", {})}
    if set(approvals) != set(AREAS) or not all(isinstance(entry, bool) for entry in approvals.values()):
        raise ValueError(f"approvals says true or false for: {', '.join(AREAS)}.")
    roles = {role["key"]: role for role in list_roles()}
    access = {}
    for role, held in (value["access"] if "access" in value else current["access"]).items():  # sent whole, so a role can be left out of it
        if not isinstance(held, list) or any(permission not in PERMISSIONS for permission in held):
            raise ValueError(f"access lists, for a role, some of: {', '.join(PERMISSIONS)}.")
        if role not in roles or role in ("admin", "customer") or roles[role]["scope"] == "partner":
            if "access" not in value:
                continue  # the role has been removed since
            raise ValueError(f"access: “{str(role)[:40]}” isn’t a staff role that can be given this.")
        if held:
            access[role] = [permission for permission in PERMISSIONS if permission in held]
    applications = {**current["applications"], **value.get("applications", {})}
    notifications, history = {**current["notifications"], **value.get("notifications", {})}, {**current["history"], **value.get("history", {})}
    for section, sent in (("applications", applications), ("notifications", notifications), ("history", history)):
        if set(sent) != set(DEFAULTS[section]):
            raise ValueError(f"{section} has: {', '.join(DEFAULTS[section])}.")
    return {"approvals": approvals, "access": access,
        "applications": {"submitted": choice(applications["submitted"], ("keep", "follow_until_approval"), "applications.submitted"),
            "internalConfiguration": choice(applications["internalConfiguration"], ("follow", "keep"), "applications.internalConfiguration")},
        "notifications": {"repeatHours": whole(notifications["repeatHours"], 1, 168, "notifications.repeatHours")}, "history": {"itemDays": whole(history["itemDays"], 7, 3650, "history.itemDays")}}


def described():
    row = Governance.objects.filter(id=1).first()
    return {"policy": policy(), "version": row.version if row else 0, "updatedAt": row.updated_at if row else None, "updatedByName": row.updated_by_name if row else None,
        "permissions": [{"key": key, "label": label} for key, label in PERMISSIONS.items()], "areas": [{"key": key, "label": label} for key, label in AREAS.items()]}
