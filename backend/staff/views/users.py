"""Team directory and staff accounts (api/_handlers/users.js): list, invite, managers, update,
password links, delete."""

from __future__ import annotations

import json
import math

from django.db import transaction

from core.audit import actor_label, record_audit
from core.contract import documented
from core.http import body, fail
from core.json import OMIT
from core.rbac import can, require_user
from core.roles import get_role, is_staff_role, role_has, roles_with
from core.security._js import js_string, js_trim, js_truthy
from core.security.sessions import destroy_user_sessions
from core.security.tokens import new_referral_code
from core.settings_store import get_setting

from ..accounts import issue_password_link, public_user
from ..db import execute, fetch_all, fetch_one, is_uuid, now
from ..inputs import email as parse_email
from ..inputs import ilike_pattern, text
from ..notify import OPEN_STATUSES, sees_branch
from ..roles import assert_role_within, js_length

USER_NOT_FOUND = "User not found."
EDITABLE_STATUSES = ["active", "disabled"]

# camelCase change → users column
COLUMNS = {
    "name": "name",
    "phone": "phone",
    "totpSecret": "totp_secret",
    "totpEnabledAt": "totp_enabled_at",
    "recoveryCodes": "recovery_codes",
    "role": "role",
    "referralCode": "referral_code",
    "managerId": "manager_id",
    "partnerId": "partner_id",
    "branchId": "branch_id",
    "status": "status",
    "approvalMin": "approval_min",
    "approvalMax": "approval_max",
}
_MISSING = object()


def _payload(request) -> dict:
    """`req.body || {}` as far as property reads go: a non-object body has no fields."""
    data = body(request)
    return data if isinstance(data, dict) else {}


def _user_row(user_id) -> dict | None:
    return fetch_one("SELECT * FROM users WHERE id = %s LIMIT 1", [user_id])


def _find_user(user_id) -> dict | None:
    """The user by path id. Keep-or-fix #1: an id that is not a uuid is simply not found."""
    if not is_uuid(user_id):
        return None
    return _user_row(user_id)


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def refers(role) -> bool:
    """Anyone whose role brings business in carries a referral code."""
    return role_has(role, "applications.assist")


def takes_manager(role) -> bool:
    """People who bring business in without leading a team (DSAs, by default) have a manager."""
    return refers(role) and not role_has(role, "team.lead")


def assert_staff_role(role) -> None:
    if not is_staff_role(role) or not get_role(role):
        fail(400, "Choose a staff role.", "invalid_input")


def assert_may_manage_role(actor, role, message: str) -> None:
    assert_role_within(actor, get_role(role) if isinstance(role, str) else None, message)


def js_to_number(raw) -> float:
    """JS `Number(raw)` for JSON values."""
    if raw is True:
        return 1.0
    if raw is False or raw is None:
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, list):
        if not raw:
            return 0.0
        if len(raw) == 1:
            return js_to_number(js_string(raw[0]) if raw[0] is not None else "")
        return math.nan
    if isinstance(raw, dict):
        return math.nan
    stripped = js_trim(str(raw))
    if stripped == "":
        return 0.0
    try:
        if stripped[:2].lower() in ("0x", "0o", "0b") and len(stripped) > 2:
            return float(int(stripped[2:], {"x": 16, "o": 8, "b": 2}[stripped[1].lower()]))
        if stripped in ("Infinity", "+Infinity"):
            return math.inf
        if stripped == "-Infinity":
            return -math.inf
        if not all(c in "0123456789+-.eE" for c in stripped):
            return math.nan
        return float(stripped)
    except ValueError:
        return math.nan


def _integer(value: float):
    return int(value) if isinstance(value, float) and value.is_integer() else value


def parse_approval_band(data: dict, current: dict | None) -> dict:
    """The loan amounts a person may finally approve: only the fields sent, checked max >= min
    against what the record holds for the field not being changed."""

    def to_amount(raw, label):
        if raw == "" or raw is None:
            return None
        value = js_to_number(raw)
        if math.isnan(value) or math.isinf(value) or not value.is_integer() or value < 0:
            fail(400, f"{label} must be a whole number of 0 or more.", "invalid_input")
        return _integer(value)

    changes: dict = {}
    if "approvalMin" in data:
        amount = to_amount(data["approvalMin"], "The minimum approval amount")
        changes["approvalMin"] = 0 if amount is None else amount
    if "approvalMax" in data:
        changes["approvalMax"] = to_amount(data["approvalMax"], "The maximum approval amount")
    current_min = (current or {}).get("approval_min")
    minimum = changes["approvalMin"] if changes.get("approvalMin") is not None else (current_min if current_min is not None else 0)
    maximum = changes["approvalMax"] if "approvalMax" in changes else (current or {}).get("approval_max")
    if maximum is not None and maximum < minimum:
        fail(400, "The maximum approval amount cannot be less than the minimum.", "invalid_input")
    return changes


def partner_for(role, partner_id):
    """The partner of a partner-scoped role's member: required for those roles, else None."""
    found = get_role(role) if isinstance(role, str) else None
    if (found or {}).get("scope") != "partner":
        return None
    partners = (get_setting("partners") or {}).get("list") or []
    if not js_truthy(partner_id) or not any(isinstance(p, dict) and p.get("id") == partner_id for p in partners):
        fail(400, "Choose the partner this person works for.", "invalid_partner")
    return partner_id


def list_branches(*, active_only: bool = False) -> list:
    branches = (get_setting("branches") or {}).get("list") or []
    branches = [branch for branch in branches if isinstance(branch, dict)]
    return [branch for branch in branches if branch.get("active") is not False] if active_only else branches


def branch_label(branches, branch_id) -> str:
    if not branch_id:
        return "No branch"
    found = next((branch for branch in branches if branch.get("id") == branch_id), None)
    return (found or {}).get("name") or branch_id


def branch_for(branch_id):
    """An active branch's id, or None for none."""
    if branch_id is None or branch_id == "":
        return None
    if not any(branch.get("id") == branch_id for branch in list_branches(active_only=True)):
        fail(400, "Choose an active branch.", "invalid_branch")
    return branch_id


def assert_manager(manager_id) -> None:
    """An active team lead (a relationship manager, by default). The id goes to the query as
    sent, as in Node (a malformed one fails there)."""
    candidate = _user_row(manager_id)
    if not candidate or candidate["status"] in ("disabled", "deleted") or not role_has(candidate["role"], "team.lead"):
        fail(400, "Choose an active relationship manager.", "invalid_manager")


def unique_referral_code() -> str:
    for _ in range(5):
        code = new_referral_code()
        if not fetch_one("SELECT id FROM users WHERE referral_code = %s LIMIT 1", [code]):
            return code
    raise RuntimeError("Could not allocate a unique referral code.")


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


@documented("GET", "/api/v1/users")
def list_users(request):
    viewer = require_user(request, permission="users.view")
    role = request.search_params.get("role")
    status = request.search_params.get("status")
    search = text(request.search_params.get("q"), 100)

    where = []
    params: list = []
    if not can(viewer, "users.manage"):
        if viewer.get("scope") == "all":
            where.append("u.role <> 'customer'")
        else:
            where.append("(u.id = %s OR u.manager_id = %s)")
            params += [viewer["id"], viewer["id"]]
    if role and (role == "customer" or get_role(role)):
        where.append("u.role = %s")
        params.append(role)
    else:
        # Customers are only listed when asked for by name; the directory is about staff.
        where.append("u.role <> 'customer'")
    # Deleted accounts are gone from the directory.
    where.append("u.status <> 'deleted'")
    if status:
        where.append("u.status = %s")
        params.append(status)
    if search:
        pattern = ilike_pattern(search)
        where.append("(u.name ILIKE %s OR u.email ILIKE %s)")
        params += [pattern, pattern]
    rows = fetch_all(
        f"""
        SELECT u.*, m.name AS __manager_name FROM users u LEFT JOIN users m ON m.id = u.manager_id
        WHERE {' AND '.join(where)}
        ORDER BY u.status ASC, u.created_at DESC
        LIMIT 500
        """,
        params,
    )
    return {"users": [{**public_user(row), "managerName": row["__manager_name"]} for row in rows]}


@documented("POST", "/api/v1/users")
def invite_user(request):
    actor = require_user(request, permission="users.manage")
    data = _payload(request)

    name = text(data.get("name"), 100)
    email = parse_email(data.get("email"))
    role = data.get("role")
    phone = text(data.get("phone"), 30) or None

    if js_length(name) < 2:
        fail(400, "Enter the person’s full name.", "invalid_input")
    if not email:
        fail(400, "Enter a valid email address.", "invalid_input")
    assert_staff_role(role)
    assert_may_manage_role(actor, role, "You can’t invite someone to a role with more access than your own.")
    manager_id = (data.get("managerId") or None) if takes_manager(role) else None
    if not js_truthy(manager_id):
        manager_id = None
    if manager_id:
        assert_manager(manager_id)
    partner_id = partner_for(role, data.get("partnerId"))
    branch_id = branch_for(data.get("branchId"))

    existing = fetch_one("SELECT id, role FROM users WHERE email = %s LIMIT 1", [email])
    if existing:
        fail(
            409,
            "This email is registered as a customer. Staff need a separate work email."
            if existing["role"] == "customer"
            else "Someone with this email already has an account.",
            "email_taken",
        )

    band = parse_approval_band(data, None)
    values = {
        "name": name,
        "email": email,
        "role": role,
        "phone": phone,
        "manager_id": manager_id,
        "partner_id": partner_id,
        "branch_id": branch_id,
        "status": "invited",
        "referral_code": unique_referral_code() if refers(role) else None,
        "created_by": actor["id"],
        **{COLUMNS[key]: value for key, value in band.items()},
    }
    user = fetch_one(
        f"INSERT INTO users ({', '.join(values)}) VALUES ({', '.join(['%s'] * len(values))}) RETURNING *",
        list(values.values()),
    )

    link = issue_password_link(request, user=user, purpose="invite", actor=actor)
    record_audit(
        request=request,
        actor=actor,
        action="user.invited",
        entity_type="user",
        entity_id=user["id"],
        detail={"email": email, "role": role, "managerId": manager_id, "emailed": link["emailed"]},
    )
    # The link is only handed to the admin when the email did not go out.
    return {"user": public_user(user), "emailed": link["emailed"], "inviteUrl": OMIT if link["emailed"] else link["url"]}


def unassign_out_of_branch(person: dict, actor: dict) -> None:
    """After a branch (or role) change: open cases they hold but can no longer see are taken
    off them, each with a timeline entry."""
    if person["role"] == "admin" or not person.get("branch_id"):
        return
    held = fetch_all(
        """
        SELECT id, branch_id, assigned_officer, state_assignee FROM applications
        WHERE (assigned_officer = %s OR state_assignee = %s) AND status = ANY(%s)
        """,
        [person["id"], person["id"], OPEN_STATUSES],
    )
    lost = [application for application in held if not sees_branch(person, application["branch_id"])]
    if not lost:
        return
    branches = list_branches()
    from core.json import dumps

    with transaction.atomic():
        for application in lost:
            cleared = [column for column in ("assigned_officer", "state_assignee") if application[column] == person["id"]]
            assignments = "".join(f"{column} = NULL, " for column in cleared)
            execute(
                f"UPDATE applications SET {assignments}version = version + 1, updated_at = %s WHERE id = %s",
                [now(), application["id"]],
            )
            execute(
                """
                INSERT INTO application_events (application_id, actor_id, actor_label, type, from_status, to_status, message, detail, visible_to_customer)
                VALUES (%s, %s, %s, 'assignment', NULL, NULL, %s, %s::jsonb, false)
                """,
                [
                    application["id"],
                    (actor or {}).get("id"),
                    actor_label(actor),
                    f"Unassigned from {person['name']}, who moved to {branch_label(branches, person['branch_id'])} and can’t see this branch’s cases",
                    dumps({"unassigned": person["id"], "branchId": person["branch_id"]}),
                ],
            )


@documented("PATCH", "/api/v1/users/{id}")
def update_user(request, id):  # noqa: A002 - the route's parameter name
    actor = require_user(request, permission="users.manage")
    target = _find_user(id)
    if not target or target["status"] == "deleted":
        fail(404, USER_NOT_FOUND, "not_found")
    if is_staff_role(target["role"]) and target["id"] != actor["id"]:
        assert_may_manage_role(
            actor, target["role"], "This person’s role has more access than your own, so only an administrator can change their account."
        )

    data = _payload(request)
    changes: dict = {}

    if "name" in data:
        name = text(data["name"], 100)
        if js_length(name) < 2:
            fail(400, "Enter the person’s full name.", "invalid_input")
        changes["name"] = name
    if "phone" in data:
        changes["phone"] = text(data["phone"], 30) or None
    reset_two_factor = data.get("resetTwoFactor") is True
    if reset_two_factor:
        if target["id"] == actor["id"]:
            fail(400, "Turn off your own two-step sign-in from your profile.", "self_change")
        changes.update({"totpSecret": None, "totpEnabledAt": None, "recoveryCodes": None})

    if "role" in data and data["role"] != target["role"]:
        new_role = data["role"]
        if not is_staff_role(target["role"]):
            fail(400, "Choose a staff role.", "invalid_input")
        assert_staff_role(new_role)
        if target["id"] == actor["id"]:
            fail(400, "You can’t change your own role.", "self_change")
        assert_may_manage_role(actor, new_role, "You can’t give someone a role with more access than your own.")
        changes["role"] = new_role
        if refers(new_role) and not target["referral_code"]:
            changes["referralCode"] = unique_referral_code()

    next_role = changes.get("role") or target["role"]
    if "managerId" in data or changes.get("role"):
        if takes_manager(next_role):
            sent = data.get("managerId")
            manager_id = sent if sent is not None else target["manager_id"]
        else:
            manager_id = None
        if js_truthy(manager_id):
            if manager_id == target["id"]:
                fail(400, "Someone can’t be their own manager.", "invalid_manager")
            assert_manager(manager_id)
        changes["managerId"] = manager_id
    if "partnerId" in data or changes.get("role"):
        changes["partnerId"] = partner_for(next_role, data["partnerId"] if "partnerId" in data else target["partner_id"])
    if "branchId" in data and (data["branchId"] if js_truthy(data["branchId"]) else None) != target["branch_id"]:
        # Clearing it would show them every branch: their own branch is an administrator's call.
        if target["id"] == actor["id"] and actor["role"] != "admin":
            fail(400, "You can’t change your own branch.", "self_change")
        changes["branchId"] = branch_for(data["branchId"])

    if "status" in data and data["status"] != target["status"]:
        if not isinstance(data["status"], str) or data["status"] not in EDITABLE_STATUSES:
            fail(400, "Unknown status.", "invalid_input")
        if target["id"] == actor["id"]:
            fail(400, "You can’t disable your own account.", "self_change")
        # Re-enabling someone who never set a password puts them back to "invited".
        changes["status"] = "invited" if data["status"] == "active" and not target["password_hash"] else data["status"]

    band = parse_approval_band(data, target)
    # Nobody but an administrator sets the loan amounts they may approve themselves.
    if target["id"] == actor["id"] and actor["role"] != "admin":
        stored = {"approvalMin": target["approval_min"] if target["approval_min"] is not None else 0, "approvalMax": target["approval_max"]}
        if any(value != stored[key] for key, value in band.items()):
            fail(400, "You can’t change your own approval limits.", "self_change")
    changes.update(band)

    if not changes:
        return {"user": public_user(target)}

    assignments = []
    params: list = []
    for key, value in changes.items():
        column = COLUMNS[key]
        if column == "recovery_codes":
            assignments.append(f"{column} = %s::jsonb")
            params.append(None if value is None else json.dumps(value))
        else:
            assignments.append(f"{column} = %s")
            params.append(value)
    user = fetch_one(
        f"UPDATE users SET {', '.join(assignments)}, updated_at = %s WHERE id = %s RETURNING *",
        [*params, now(), target["id"]],
    )

    # A disabled account, or a changed role, must not keep a session granted under the old terms.
    if changes.get("status") == "disabled" or changes.get("role") or reset_two_factor:
        destroy_user_sessions(user["id"])
    if "branchId" in changes or changes.get("role"):
        unassign_out_of_branch(user, actor)

    # Secrets never go into the audit trail; a reset is recorded as a flag.
    auditable = [key for key in changes if key not in ("totpSecret", "recoveryCodes", "totpEnabledAt")]
    before = {key: target[COLUMNS[key]] for key in auditable}
    if reset_two_factor:
        before["twoFactor"] = bool(target["totp_enabled_at"])
    after = {key: changes[key] for key in auditable}
    if reset_two_factor:
        after["twoFactor"] = False
    record_audit(request=request, actor=actor, action="user.updated", entity_type="user", entity_id=user["id"], detail={"before": before, "after": after})
    return {"user": public_user(user)}


@documented("POST", "/api/v1/users/{id}/password-link")
def send_password_link(request, id):  # noqa: A002
    """Resends an invite, or sends a reset link to someone already active."""
    actor = require_user(request, permission="users.manage")
    user = _find_user(id)
    if not user or not is_staff_role(user["role"]) or user["status"] == "deleted":
        fail(404, USER_NOT_FOUND, "not_found")
    if user["status"] == "disabled":
        fail(400, "Enable the account before sending a link.", "disabled")
    if user["id"] != actor["id"]:
        assert_may_manage_role(
            actor, user["role"], "This person’s role has more access than your own, so only an administrator can send them a link."
        )
    purpose = "invite" if user["status"] == "invited" else "reset"
    link = issue_password_link(request, user=user, purpose=purpose, actor=actor)
    record_audit(
        request=request,
        actor=actor,
        action="user.invite_resent" if purpose == "invite" else "user.password_reset_sent",
        entity_type="user",
        entity_id=user["id"],
        detail={"emailed": link["emailed"]},
    )
    # Only an unused invite is handed back when the email fails; a reset link never is.
    return {"emailed": link["emailed"], "purpose": purpose, "inviteUrl": OMIT if link["emailed"] or purpose != "invite" else link["url"]}


@documented("GET", "/api/v1/users/managers")
def list_managers(request):
    """Active team leads, for the "reports to" picker."""
    require_user(request, permission="users.manage")
    lead_roles = roles_with("team.lead")
    if not lead_roles:
        return {"managers": []}
    rows = fetch_all(
        "SELECT id, name, email, role FROM users WHERE role = ANY(%s) AND status NOT IN ('disabled', 'deleted') ORDER BY name ASC",
        [lead_roles],
    )
    return {"managers": rows}


def user_counts(*, include_demo: bool = False) -> list:
    """Head-counts for the admin overview: [{role, status, count}]."""
    where = "" if include_demo else " WHERE is_demo = false"
    return fetch_all(f"SELECT role, status, count(*)::int AS count FROM users{where} GROUP BY role, status")


_HISTORY_CHECKS = [
    "SELECT id FROM applications WHERE sourced_by = %(id)s OR assigned_rm = %(id)s OR assigned_officer = %(id)s OR state_assignee = %(id)s LIMIT 1",
    "SELECT id FROM application_drafts WHERE sourced_by = %(id)s OR assigned_rm = %(id)s LIMIT 1",
    "SELECT id FROM application_events WHERE actor_id = %(id)s LIMIT 1",
    "SELECT id FROM appraisals WHERE officer_id = %(id)s LIMIT 1",
    "SELECT id FROM audit_log WHERE actor_id = %(id)s LIMIT 1",
    "SELECT id FROM signatures WHERE captured_by = %(id)s LIMIT 1",
    "SELECT id FROM locations WHERE captured_by = %(id)s LIMIT 1",
    "SELECT id FROM crb_reports WHERE requested_by = %(id)s LIMIT 1",
    "SELECT id FROM data_requests WHERE handled_by = %(id)s LIMIT 1",
    "SELECT id FROM users WHERE manager_id = %(id)s AND status <> 'deleted' LIMIT 1",
]


def has_history(user_id) -> bool:
    """Whether anything in the records points at this person."""
    from django.db import connection

    with connection.cursor() as cursor:
        for sql in _HISTORY_CHECKS:
            cursor.execute(sql, {"id": user_id})
            if cursor.fetchone():
                return True
    return False


@documented("DELETE", "/api/v1/users/{id}")
def delete_user(request, id):  # noqa: A002
    """Deletes a staff account: outright when nothing mentions them, otherwise anonymised
    (gone from Team, unable to sign in, contact details erased) with their name kept on
    the records they are part of."""
    actor = require_user(request, permission="users.manage")
    target = _find_user(id)
    if not target or target["status"] == "deleted" or not is_staff_role(target["role"]):
        fail(404, USER_NOT_FOUND, "not_found")
    if target["id"] == actor["id"]:
        fail(400, "You can’t delete your own account.", "self_change")
    assert_may_manage_role(
        actor, target["role"], "This person’s role has more access than your own, so only an administrator can delete their account."
    )
    if target["role"] == "admin":
        others = fetch_one(
            "SELECT count(*)::int AS count FROM users WHERE role = 'admin' AND status = 'active' AND id <> %s", [target["id"]]
        )["count"]
        if not others:
            fail(409, "This is the only active administrator. Make someone else an administrator first.", "last_admin")

    kept = has_history(target["id"])
    destroy_user_sessions(target["id"])
    if kept:
        with transaction.atomic():
            execute("UPDATE users SET manager_id = NULL, updated_at = %s WHERE manager_id = %s", [now(), target["id"]])
            execute(
                """
                UPDATE users SET status = 'deleted', email = %s, phone = NULL, password_hash = NULL, totp_secret = NULL,
                  totp_enabled_at = NULL, recovery_codes = NULL, referral_code = NULL, manager_id = NULL,
                  notification_prefs = '{}'::jsonb, updated_at = %s
                WHERE id = %s
                """,
                [f"deleted-{target['id']}@deleted.invalid", now(), target["id"]],
            )
    else:
        execute("DELETE FROM users WHERE id = %s", [target["id"]])
    record_audit(
        request=request,
        actor=actor,
        action="user.deleted",
        entity_type="user",
        entity_id=target["id"],
        detail={"name": target["name"], "role": target["role"], "historyKept": kept},
    )
    return {"ok": True, "historyKept": kept}


ROUTES = [
    ("GET", "/users", list_users),
    ("POST", "/users", invite_user),
    ("GET", "/users/managers", list_managers),
    ("PATCH", "/users/:id", update_user),
    ("POST", "/users/:id/password-link", send_password_link),
    ("DELETE", "/users/:id", delete_user),
]
