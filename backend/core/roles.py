"""Roles and permissions: src/config/roles.js (built-ins, kept in sync by hand: change both) and
the read side of api/_lib/roles.js (built-ins merged with the `roles` table).

Node caches the list for 30 s per process; here it is read from the database each time
(a few rows), so a change made by either backend applies at once and nothing needs
invalidating. Writing roles (create/update/reset/delete) belongs to the roles module.
"""

from __future__ import annotations

import json
import unicodedata

from django.db import connection

PERMISSION_GROUPS = [
    ("Bringing business in", ["applications.assist", "team.lead"]),
    (
        "Working cases",
        [
            "drafts.view",
            "applications.note",
            "offers.record",
            "cases.work",
            "cases.assign",
            "cases.recommend",
            "cases.decide",
            "cases.disburse",
            "offers.issue",
            "legal.verify",
        ],
    ),
    ("Partners", ["partner.confirm"]),
    ("Oversight", ["pipeline.view", "reports.team", "rules.view", "users.view"]),
    (
        "Administration",
        ["rules.manage", "users.manage", "roles.manage", "settings.manage", "audit.view", "privacy.manage", "system.health"],
    ),
]

PERMISSIONS = [key for _, keys in PERMISSION_GROUPS for key in keys]

ADMIN_EXCLUDED_PERMISSIONS = ["applications.assist", "team.lead"]
ADMIN_PERMISSIONS = [key for key in PERMISSIONS if key not in ADMIN_EXCLUDED_PERMISSIONS]

SCOPES = {
    "all": {"label": "Every application"},
    "team": {
        "label": "Their own and their team’s",
        "description": "Applications they brought in or were assigned, plus those of agents who report to them.",
    },
    "own": {"label": "Only their own", "description": "Applications they brought in or were assigned."},
    "partner": {
        "label": "Their partner’s requests only",
        "description": "For a partner’s staff: no case pages, only the pre-approval requests of the partner they belong to (Partner requests).",
    },
}

RM_PERMISSIONS = ["applications.assist", "team.lead", "drafts.view", "applications.note", "offers.record", "pipeline.view", "reports.team", "users.view", "cases.assign"]
OFFICER_PERMISSIONS = ["applications.note", "offers.record", "cases.work", "cases.recommend", "cases.decide", "cases.disburse", "offers.issue", "rules.view"]

BUILT_IN_ROLES = {
    "admin": {
        "label": "Administrator",
        "description": "Manages users, roles, policy rules and settings. Sees everything, but doesn’t bring business in.",
        "scope": "all",
        "permissions": ADMIN_PERMISSIONS,
    },
    "sales_manager": {
        "label": "Sales manager",
        "description": "Runs sales and credit day to day: everything a relationship manager and a loan officer can do, across all applications.",
        "scope": "all",
        "permissions": list(dict.fromkeys(RM_PERMISSIONS + OFFICER_PERMISSIONS)),
    },
    "loan_officer": {
        "label": "Loan officer",
        "description": "Appraises applications and makes credit decisions.",
        "scope": "all",
        "permissions": OFFICER_PERMISSIONS,
    },
    "rm": {
        "label": "Relationship manager",
        "description": "Manages a portfolio of customers and the agents assigned to them.",
        "scope": "team",
        "permissions": RM_PERMISSIONS,
    },
    "legal_officer": {
        "label": "Legal officer",
        "description": "Checks the collateral pledged on applications, and its proof documents, during underwriting. Doesn’t work or decide cases.",
        "scope": "all",
        "permissions": ["legal.verify"],
    },
    "partner_staff": {
        "label": "Partner staff",
        "description": "Someone at an MoU partner, usually HR: confirms whether applicants for the partner’s pre-approved loans work there. Sees nothing else.",
        "scope": "partner",
        "permissions": ["partner.confirm"],
    },
    "dsa": {
        "label": "Direct sales agent",
        "description": "Refers customers and fills in applications on their behalf.",
        "scope": "own",
        "permissions": ["applications.assist", "drafts.view", "applications.note", "offers.record", "pipeline.view"],
    },
}

ROLES = {**BUILT_IN_ROLES, "customer": {"label": "Customer", "description": "Applies for loans and follows their applications."}}
STAFF_ROLES = list(BUILT_IN_ROLES)

USER_STATUSES = {"invited": "Invited", "active": "Active", "disabled": "Disabled", "deleted": "Deleted"}


def is_permission(key) -> bool:
    return isinstance(key, str) and key in PERMISSIONS


def is_staff_role(role) -> bool:
    """Any role except customer is staff: custom roles are staff roles too."""
    return isinstance(role, str) and len(role) > 0 and role != "customer"


def clean_permissions(value) -> list:
    return list(dict.fromkeys(key for key in (value if isinstance(value, list) else []) if is_permission(key)))


# ---------------------------------------------------------------------------
# The workspace's roles (api/_lib/roles.js)
# ---------------------------------------------------------------------------


def _jsonb(value):
    return json.loads(value) if isinstance(value, str) else value


def from_built_in(key, row=None) -> dict:
    defaults = BUILT_IN_ROLES[key]
    if key == "admin":
        return {"key": key, "builtIn": True, "locked": True, "customized": False, **defaults, "permissions": list(ADMIN_PERMISSIONS)}
    return {
        "key": key,
        "builtIn": True,
        "locked": False,
        "customized": bool(row),
        "label": (row or {}).get("label") or defaults["label"],
        "description": row["description"] if row and row.get("description") is not None else defaults["description"],
        "scope": row["scope"] if row and row.get("scope") in SCOPES else defaults["scope"],
        "permissions": clean_permissions(_jsonb(row["permissions"])) if row else list(defaults["permissions"]),
    }


def from_custom(row) -> dict:
    return {
        "key": row["key"],
        "builtIn": False,
        "locked": False,
        "customized": True,
        "label": row["label"],
        "description": row.get("description") or "",
        "scope": row["scope"] if row.get("scope") in SCOPES else "own",
        "permissions": clean_permissions(_jsonb(row["permissions"])),
    }


def _setting(cursor, key) -> dict:
    cursor.execute("select value from settings where key = %s limit 1", [key])
    found = cursor.fetchone()
    value = _jsonb(found[0]) if found else None
    return value if isinstance(value, dict) else {}


def removed_built_ins() -> list:
    """Built-in roles an admin deleted (setting removedRoles); never the administrator."""
    with connection.cursor() as cursor:
        keys = _setting(cursor, "removedRoles").get("keys") or []
    return [key for key in keys if key in BUILT_IN_ROLES and key != "admin"]


def _locale_key(label: str):
    # An approximation of String#localeCompare (ICU root collation) for role names.
    base = unicodedata.normalize("NFKD", label)
    return ("".join(c for c in base if not unicodedata.combining(c)).casefold(), label.swapcase())


def list_roles() -> list:
    """Every staff role, built-ins first (in BUILT_IN_ROLES order), then custom ones by label."""
    with connection.cursor() as cursor:
        cursor.execute("select key, label, description, scope, permissions from roles")
        columns = [c.name for c in cursor.description]
        rows = [dict(zip(columns, r)) for r in cursor.fetchall()]
    removed = removed_built_ins()
    by_key = {r["key"]: r for r in rows}
    built_in = [from_built_in(key, by_key.get(key)) for key in BUILT_IN_ROLES if key not in removed]
    custom = sorted((from_custom(r) for r in rows if r["key"] not in BUILT_IN_ROLES), key=lambda role: _locale_key(role["label"]))
    return built_in + custom


def get_role(key):
    return next((role for role in list_roles() if role["key"] == key), None)


def roles_with(permission) -> list:
    return [role["key"] for role in list_roles() if permission in role["permissions"]]


def role_has(key, permission) -> bool:
    role = get_role(key)
    return bool(role and permission in role["permissions"])


SCOPE_RANK = {"partner": -1, "own": 0, "team": 1, "all": 2}


def role_within(actor, role) -> bool:
    """True when `role` gives nothing `actor` lacks (api/_lib/roles.js roleWithin)."""
    if not actor or not role:
        return False
    if actor.get("role") == "admin":
        return True
    held = actor.get("permissions") or []
    return all(p in held for p in role.get("permissions", [])) and SCOPE_RANK.get(role.get("scope"), 0) <= SCOPE_RANK.get(actor.get("scope"), 0)


def with_permissions(user):
    """The user (a dict) with `permissions`, `scope` and `roleLabel` resolved."""
    if not user:
        return user
    if user.get("role") == "customer":
        return {**user, "permissions": [], "scope": "own", "roleLabel": "Customer"}
    role = get_role(user.get("role"))
    return {
        **user,
        "permissions": list(role["permissions"]) if role else [],
        "scope": (role or {}).get("scope") or "own",
        "roleLabel": (role or {}).get("label") or user.get("role"),
    }
