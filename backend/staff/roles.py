"""Changing roles (Team → Roles): api/_lib/roles.js createRole / updateRole / resetRole /
deleteRole / restoreRole / roleMemberCounts / listRemovedRoles, and the workflow checks of
api/_handlers/roles.js. Reading roles is core.roles; every change here clears its Redis cache.
"""

from __future__ import annotations

import json
import re
import unicodedata

from django.utils.module_loading import import_string

from core.http import fail
from core.roles import (
    BUILT_IN_ROLES,
    PERMISSIONS,
    SCOPES,
    clean_permissions,
    clear_roles_cache,
    from_built_in,
    get_role,
    is_permission,
    list_roles,
    removed_built_ins,
    role_within,
)
from core.security._js import js_string
from core.settings_store import get_setting, set_setting

from .db import execute, fetch_all, fetch_one, now
from .inputs import text

BEYOND_OWN_ACCESS = "You can only manage roles that have no more access than your own."
LOCKED = "The administrator role’s permissions are fixed."
RESERVED_KEYS = {"customer", "system", "self"}

# src/domain/roles.js PERMISSION_GROUPS labels.
PERMISSION_LABELS = {
    "applications.assist": "Fill in applications for customers",
    "team.lead": "Lead a team of agents",
    "drafts.view": "See unfinished applications",
    "applications.note": "Add notes, documents and field visits",
    "offers.record": "Record acceptance or withdrawal for a customer",
    "cases.work": "Review cases",
    "cases.assign": "Assign cases to someone else",
    "cases.recommend": "Recommend approval or decline",
    "cases.decide": "Approve or decline",
    "cases.disburse": "Send to the LMS and record payouts",
    "offers.issue": "Issue offers on pre-approved loans",
    "legal.verify": "Verify collateral",
    "obligations.verify": "Verify settlements and clearance letters",
    "partner.confirm": "Confirm partner employees",
    "pipeline.view": "See the pipeline board",
    "reports.team": "See team performance on the dashboard",
    "rules.view": "Read the credit rules",
    "users.view": "See the team directory",
    "rules.manage": "Edit and publish the credit rules",
    "users.manage": "Invite and manage staff",
    "roles.manage": "Change roles and permissions",
    "settings.manage": "Change settings",
    "audit.view": "Read the audit log",
    "privacy.manage": "Handle data requests",
    "system.health": "See system health and run maintenance",
}
assert set(PERMISSION_LABELS) == set(PERMISSIONS)

# src/domain/workflow.js ACTION_KINDS (label and permission).
ACTION_KINDS = {
    "move": {"label": "Move on", "permission": "cases.work"},
    "return": {"label": "Send back", "permission": "cases.work"},
    "recommend": {"label": "Recommend", "permission": "cases.recommend"},
    "approve": {"label": "Approve", "permission": "cases.decide"},
    "reject": {"label": "Reject", "permission": "cases.decide"},
    "pay_out": {"label": "Mark as paid out", "permission": "cases.disburse"},
}


def js_length(value: str) -> int:
    """`string.length` (UTF-16 code units)."""
    return len(value.encode("utf-16-le", errors="surrogatepass")) // 2


def assert_role_within(actor, role, message: str = BEYOND_OWN_ACCESS) -> None:
    if not role_within(actor, role):
        fail(403, message, "beyond_own_access")


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------


def _is_scope(value) -> bool:
    return isinstance(value, str) and value in SCOPES


def parse_role_input(data: dict, *, partial: bool = False) -> dict:
    changes: dict = {}
    if not partial or "label" in data:
        label = text(data.get("label"), 60)
        if js_length(label) < 2:
            fail(400, "Give the role a name.", "invalid_input")
        changes["label"] = label
    if "description" in data:
        changes["description"] = text(data.get("description"), 300) or None
    if not partial or "scope" in data:
        if not _is_scope(data.get("scope")):
            fail(400, "Choose which applications the role sees.", "invalid_input")
        changes["scope"] = data["scope"]
    if not partial or "permissions" in data:
        permissions = data.get("permissions")
        if not isinstance(permissions, list):
            fail(400, "Choose the role’s permissions.", "invalid_input")
        unknown = [key for key in permissions if not is_permission(key)]
        if unknown:
            fail(400, f"Unknown permission: {', '.join('' if key is None else js_string(key) for key in unknown)}.", "invalid_input")
        changes["permissions"] = clean_permissions(permissions)
    return changes


def slug_for(label: str) -> str:
    slug = unicodedata.normalize("NFKD", label.lower())
    slug = re.sub(r"[^a-z0-9]+", "_", slug)
    slug = re.sub(r"^_+|_+$", "", slug)
    return slug[:40] or "role"


# ---------------------------------------------------------------------------
# The workflow's use of roles (api/_handlers/roles.js, src/domain/workflow.js)
# ---------------------------------------------------------------------------


def _action_permission(action) -> str | None:
    if not isinstance(action, dict):
        return None
    return action.get("permission") or (ACTION_KINDS.get(action.get("kind")) or {}).get("permission")


def missing_for_state(role: dict, state: dict) -> list:
    """What `role` lacks to work `state`: [{permission, label, actions}], in first-seen order."""
    if not role or role.get("permissions") is None or not state or state.get("type") == "final":
        return []
    needs: dict = {}

    def need(permission, label):
        if not permission or permission in role["permissions"]:
            return
        needs.setdefault(permission, []).append(label)

    for action in state.get("actions") or []:
        need(_action_permission(action), (action or {}).get("label") or (ACTION_KINDS.get((action or {}).get("kind")) or {}).get("label"))
    if state.get("type") == "offer":
        need("offers.record", "Record acceptance")
    return [{"permission": p, "label": PERMISSION_LABELS.get(p) or p, "actions": actions} for p, actions in needs.items()]


def _definition(row) -> dict:
    if not row:
        return {}
    definition = row.get("definition")
    if isinstance(definition, str):
        definition = json.loads(definition)
    return definition if isinstance(definition, dict) else {}


def published_definition() -> dict:
    """The published workflow's definition. Uses the workflow module's getPublishedWorkflow once
    it is ported (it builds the first version from the settings when there is none); until then
    the newest published row as stored."""
    try:
        get_published = import_string("workflow.versions.get_published_workflow")
    except ImportError:
        get_published = None
    if get_published is not None:
        published = get_published()
        definition = published.get("definition") if isinstance(published, dict) else getattr(published, "definition", None)
        return definition if isinstance(definition, dict) else {}
    row = fetch_one("SELECT definition FROM workflow_versions WHERE status = 'published' ORDER BY version DESC LIMIT 1")
    return _definition(row)


def draft_definition() -> dict:
    row = fetch_one("SELECT definition FROM workflow_versions WHERE status = 'draft' LIMIT 1")
    return _definition(row)


def _states(definition: dict) -> list:
    states = definition.get("states") if isinstance(definition, dict) else None
    return [state for state in states if isinstance(state, dict)] if isinstance(states, list) else []


def keep_workflow_working(role: dict) -> None:
    """Refuses a change that would leave a role named on a published state without a
    permission that state's actions need."""
    conflicts = []
    for state in _states(published_definition()):
        if role["key"] in (state.get("roles") or []):
            gaps = missing_for_state(role, state)
            if gaps:
                conflicts.append((state, gaps))
    if not conflicts:
        return
    listed = "; ".join(
        f"“{js_string(state.get('label'))}” (needs {', '.join(f'“{gap["label"]}”' for gap in gaps)})" for state, gaps in conflicts
    )
    fail(
        409,
        f"{role['label']} works on {listed} in the workflow. Untick the role there in Policy → Workflow and publish first, or keep the permission.",
        "role_in_workflow",
    )


def not_in_workflow(role: dict) -> None:
    """Refuses deleting a role a state of the published workflow, or of the draft, names."""
    states = _states(published_definition()) + _states(draft_definition())
    named = list(dict.fromkeys(f"“{js_string(state.get('label'))}”" for state in states if role["key"] in (state.get("roles") or [])))
    if named:
        fail(
            409,
            f"{role['label']} works on {', '.join(named)} in the workflow. Untick the role there in Policy → Workflow (and publish) first.",
            "role_in_workflow",
        )


# ---------------------------------------------------------------------------
# Changes
# ---------------------------------------------------------------------------


def _actor_id(actor):
    return (actor or {}).get("id")


def create_role(data: dict, actor) -> dict:
    values = parse_role_input(data)
    assert_role_within(actor, values, "A new role can’t have more access than your own.")
    existing = {role["key"] for role in list_roles()}
    base = slug_for(values["label"])
    key = base
    n = 2
    while key in existing or key in RESERVED_KEYS:
        key = f"{base}_{n}"
        n += 1
    columns = ["key", *values.keys(), "updated_by"]
    params = [key, *[json.dumps(v) if name == "permissions" else v for name, v in values.items()], _actor_id(actor)]
    placeholders = ", ".join("%s::jsonb" if name == "permissions" else "%s" for name in columns)
    execute(f"INSERT INTO roles ({', '.join(columns)}) VALUES ({placeholders})", params)
    clear_roles_cache()
    return get_role(key)


def _upsert(key: str, values: dict, actor) -> None:
    execute(
        """
        INSERT INTO roles (key, label, description, scope, permissions, updated_by)
        VALUES (%s, %s, %s, %s, %s::jsonb, %s)
        ON CONFLICT (key) DO UPDATE SET label = EXCLUDED.label, description = EXCLUDED.description,
          scope = EXCLUDED.scope, permissions = EXCLUDED.permissions, updated_by = EXCLUDED.updated_by, updated_at = %s
        """,
        [key, values["label"], values["description"], values["scope"], json.dumps(values["permissions"]), _actor_id(actor), now()],
    )


def update_role(key: str, data: dict, actor, *, check=None) -> dict:
    current = get_role(key)
    if not current:
        fail(404, "Role not found.", "not_found")
    if current["locked"]:
        fail(403, LOCKED, "locked_role")
    assert_role_within(actor, current)
    changes = parse_role_input(data, partial=True)
    nxt = {"label": current["label"], "description": current["description"] or None, "scope": current["scope"], "permissions": current["permissions"], **changes}
    assert_role_within(actor, nxt, "A role can’t be given more access than your own.")
    if check:
        check({"key": key, **nxt})
    _upsert(key, nxt, actor)
    clear_roles_cache()
    return {"before": current, "after": get_role(key)}


def reset_role(key: str, actor, *, check=None) -> dict:
    current = get_role(key)
    if not current or not current.get("builtIn"):
        fail(404, "Only built-in roles can be reset.", "not_found")
    if current["locked"]:
        fail(403, LOCKED, "locked_role")
    assert_role_within(actor, current)
    defaults = from_built_in(key, None)
    assert_role_within(actor, defaults, "This role’s defaults have more access than your own, so only an administrator can reset it.")
    if check:
        check(from_built_in(key, None))
    execute("DELETE FROM roles WHERE key = %s", [key])
    clear_roles_cache()
    return {"before": current, "after": get_role(key)}


def delete_role(key: str, actor, *, check=None) -> dict:
    current = get_role(key)
    if not current:
        fail(404, "Role not found.", "not_found")
    if current["locked"]:
        fail(403, "The administrator role can’t be deleted.", "locked_role")
    assert_role_within(actor, current)
    # Invited and switched-off members count too: deleting the role would strand them.
    count = fetch_one("SELECT count(*)::int AS count FROM users WHERE role = %s AND status <> 'deleted'", [key])["count"]
    if count > 0:
        fail(409, f"{count} {'person has' if count == 1 else 'people have'} this role. Give them another role first.", "role_in_use")
    if check:
        check(current)
    # A built-in role's saved changes go with it, so a restore starts from its defaults.
    execute("DELETE FROM roles WHERE key = %s", [key])
    if current.get("builtIn"):
        set_setting("removedRoles", {"keys": list(dict.fromkeys([*removed_built_ins(), key]))}, actor)
    # Nobody can be asked for two-step sign-in by a role that no longer exists.
    security = get_setting("security")
    required = security.get("requireTwoFactorRoles") if isinstance(security, dict) else None
    if isinstance(required, list) and key in required:
        set_setting("security", {"requireTwoFactorRoles": [entry for entry in required if entry != key]}, actor)
    clear_roles_cache()
    return current


def restore_role(key: str, actor) -> dict:
    removed = removed_built_ins()
    if key not in removed:
        fail(404, "That role hasn’t been deleted.", "not_found")
    set_setting("removedRoles", {"keys": [entry for entry in removed if entry != key]}, actor)
    clear_roles_cache()
    return get_role(key)


def role_member_counts() -> dict:
    """How many people hold each role (everyone but the disabled)."""
    rows = fetch_all("SELECT role, count(*)::int AS count FROM users WHERE status <> 'disabled' GROUP BY role")
    return {row["role"]: row["count"] for row in rows}


def list_removed_roles() -> list:
    return [{"key": key, "label": BUILT_IN_ROLES[key]["label"], "description": BUILT_IN_ROLES[key]["description"]} for key in removed_built_ins()]
