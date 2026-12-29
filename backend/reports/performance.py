"""Agent and branch performance (api/_handlers/reports.js).

Periods are on the Lusaka calendar (reports/periods.py), and each figure is counted when its
own event happened: brought in by the day it was submitted, approved or declined by the day
it was decided, paid out by the day it reached `disbursed` on the case timeline, withdrawn or
lapsed by the day that happened. Open applications, drafts and last activity are as of now.

Scope: agents follow the viewer's reach (all, their team, themselves) and a viewer with a
branch counts only their branch's cases (branch_condition); the recent-case links also need
scope_for, as they are openable. Branch performance is for administrators only.
"""
import re

from applications.draft_staff import branch_scope as draft_branch
from applications.visibility import branch_condition, scope_for
from core.contract import documented
from core.http import fail
from core.rbac import require_user
from core.roles import list_roles
from staff.db import fetch_all, is_uuid, now
from staff.views.users import list_branches
from .common import as_int, as_number, float_sum, js_sort, latest, locale_compare, open_statuses, sign, status_label
from .periods import COMPARED_PERIODS, DEFAULT_PERIOD, is_period, period_dates, period_label, period_range

INVALID_PERIOD = "Choose this month, last month, a past month, 30, 60 or 90 days, or all time."
AGENT_ID = re.compile(r"[0-9a-f-]{36}\Z", re.I)
BRANCH_ID = re.compile(r"[a-z0-9][a-z0-9-]{1,39}\Z")
NO_BRANCH = {"id": "none", "name": "No branch", "town": "", "phone": "", "active": True}
BRANCH_KEY = "coalesce(applications.branch_id, 'none')"
TRUE = ("true", [])


def _and(*conditions):
    kept = [condition for condition in conditions if condition]
    return " AND ".join(f"({sql})" for sql, _ in kept) or "true", [value for _, params in kept for value in params]


def _within(column, interval):
    """`column` within a period's range; nothing for all time."""
    if interval["from"] is None:
        return None
    return f"{column} >= %s and {column} < %s", [interval["from"], interval["to"]]


def _first_reached(statuses, name):
    """When each application first reached one of `statuses`, from the case timeline."""
    return f"LEFT JOIN (SELECT application_id, min(at) AS at FROM application_events WHERE to_status = ANY(%s::text[]) GROUP BY application_id) {name} ON {name}.application_id = applications.id", [statuses]


def _about(period):
    return {"period": period, "label": period_label(period), "dates": period_dates(period)}


def _period(request):
    period = request.search_params.get("period") or DEFAULT_PERIOD
    if not is_period(period):
        fail(400, INVALID_PERIOD, "invalid_period")
    return period


def figures_of(row=None):
    """One agent's (or branch's) figures from query rows, with the approval rate worked out."""
    row = row or {}
    approved, declined = as_int(row.get("approved")), as_int(row.get("declined"))
    return {
        "submitted": as_int(row.get("submitted")),
        "requested": as_number(row.get("requested")),
        "approved": approved,
        "declined": declined,
        "disbursed": as_int(row.get("disbursed")),
        "disbursedValue": as_number(row.get("disbursedValue")),
        "closed": as_int(row.get("closed")),
        "personal": as_int(row.get("personal")),
        "business": as_int(row.get("business")),
        "approvalRate": approved / (approved + declined) if approved + declined else None,
        "decisionDays": None if row.get("decisionDays") is None else float(row["decisionDays"]),
    }


def figures_by(key, where, interval):
    """Figures for a period grouped by `key` (an applications expression) over `where`."""
    submitted = _and(where, _within("applications.submitted_at", interval))
    brought = fetch_all(f"""SELECT {key} AS key, count(*) AS submitted, coalesce(sum(applications.amount), 0) AS requested,
        count(*) filter (where applications.loan_type = 'personal') AS personal,
        count(*) filter (where applications.loan_type = 'business') AS business
        FROM applications WHERE {submitted[0]} GROUP BY 1""", submitted[1])
    decided_where = _and(where, ("applications.decided_at IS NOT NULL", []), _within("applications.decided_at", interval))
    # A decision stands even if the customer later withdraws or lets the offer lapse.
    decided = fetch_all(f"""SELECT {key} AS key,
        count(*) filter (where applications.status <> 'declined') AS approved,
        count(*) filter (where applications.status = 'declined') AS declined,
        avg(extract(epoch from (applications.decided_at - applications.submitted_at)) / 86400) AS "decisionDays"
        FROM applications WHERE {decided_where[0]} GROUP BY 1""", decided_where[1])
    payouts, payouts_params = _first_reached(["disbursed"], "payouts")
    paid_on = _within("coalesce(payouts.at, applications.updated_at)", interval) or TRUE
    paid_where = _and(where, ("applications.status = 'disbursed'", []), paid_on)
    paid = fetch_all(f"""SELECT {key} AS key, count(*) AS disbursed,
        coalesce(sum(coalesce(applications.approved_amount, applications.amount)), 0) AS "disbursedValue"
        FROM applications {payouts} WHERE {paid_where[0]} GROUP BY 1""", [*payouts_params, *paid_where[1]])
    closings, closings_params = _first_reached(["withdrawn", "expired"], "closings")
    closed_on = _within("coalesce(closings.at, applications.withdrawn_at, applications.updated_at)", interval) or TRUE
    closed_where = _and(where, ("applications.status = ANY(%s::text[])", [["withdrawn", "expired"]]), closed_on)
    closed = fetch_all(f"SELECT {key} AS key, count(*) AS closed FROM applications {closings} WHERE {closed_where[0]} GROUP BY 1", [*closings_params, *closed_where[1]])
    merged = {}
    for rows in (brought, decided, paid, closed):
        for row in rows:
            merged[row["key"]] = {**merged.get(row["key"], {}), **row}
    return {key: figures_of(row) for key, row in merged.items()}


def totals_of(rows):
    """The whole team's figures: sums (added as Node adds them), with the rate worked out again."""
    def total(key):
        return float_sum(row[key] for row in rows)
    approved, declined = total("approved"), total("declined")
    return {
        "agents": len(rows),
        "active": len([row for row in rows if row["submitted"] or row["drafts"]]),
        "submitted": total("submitted"),
        "requested": total("requested"),
        "open": total("open"),
        "openValue": total("openValue"),
        "approved": approved,
        "declined": declined,
        "disbursed": total("disbursed"),
        "disbursedValue": total("disbursedValue"),
        "closed": total("closed"),
        "drafts": total("drafts"),
        "approvalRate": approved / (approved + declined) if approved + declined else None,
    }


# ---------------------------------------------------------------------------
# Agents
# ---------------------------------------------------------------------------

def agent_roles():
    """Roles that bring business in without leading a team, by key, with their labels."""
    return {role["key"]: role["label"] for role in list_roles() if "applications.assist" in role["permissions"] and "team.lead" not in role["permissions"]}


def agents_visible_to(viewer, role_labels, only_id=None):
    if not role_labels:
        return []
    conditions = [("users.role = ANY(%s::text[])", [list(role_labels)])]
    if viewer.get("scope") != "all":
        conditions.append(("users.manager_id = %s", [viewer["id"]]) if viewer.get("scope") == "team" else ("users.id = %s", [viewer["id"]]))
    if only_id:
        conditions.append(("users.id = %s", [only_id]))
    where, params = _and(*conditions)
    return fetch_all(f'''SELECT users.id, users.name, users.email, users.phone, users.role, users.status, users.created_at AS "createdAt",
        users.manager_id AS "managerId", manager.name AS "managerName"
        FROM users LEFT JOIN users manager ON manager.id = users.manager_id WHERE {where}''', params)


def figures_in(ids, interval, branch):
    return figures_by("applications.sourced_by", _and(("applications.sourced_by = ANY(%s::uuid[])", [ids]), branch), interval)


def activity_of(ids, branch, drafts_branch):
    """What each agent has on now: open applications, drafts in progress and last activity."""
    opened = open_statuses()
    where, params = _and(("applications.sourced_by = ANY(%s::uuid[])", [ids]), branch)
    latest_rows = fetch_all(f"""SELECT applications.sourced_by AS key, max(applications.submitted_at) AS at,
        count(*) filter (where applications.status = ANY(%s::text[])) AS open,
        coalesce(sum(applications.amount) filter (where applications.status = ANY(%s::text[])), 0) AS "openValue"
        FROM applications WHERE {where} GROUP BY applications.sourced_by""", [opened, opened, *params])
    drafts_where, drafts_params = _and(("d.sourced_by = ANY(%s::uuid[])", [ids]), ("d.expires_at >= %s", [now()]), drafts_branch)
    draft_rows = fetch_all(f'''SELECT d.sourced_by AS key, count(*) AS count, coalesce(sum(d.amount), 0) AS value, max(d.updated_at) AS "lastSaved"
        FROM application_drafts d WHERE {drafts_where} GROUP BY d.sourced_by''', drafts_params)
    open_of = {row["key"]: row for row in latest_rows}
    drafts_of = {row["key"]: row for row in draft_rows}
    activity = {}
    for id in ids:
        opened_row, drafts_row = open_of.get(id) or {}, drafts_of.get(id) or {}
        activity[id] = {"open": as_int(opened_row.get("open")), "openValue": as_number(opened_row.get("openValue")), "drafts": as_int(drafts_row.get("count")),
                        "draftsValue": as_number(drafts_row.get("value")), "lastActive": latest(opened_row.get("at"), drafts_row.get("lastSaved"))}
    return activity


def person_of(person, role_labels):
    return {"id": person["id"], "name": person["name"], "email": None if person["status"] == "deleted" else person["email"], "role": person["role"],
            "roleLabel": role_labels.get(person["role"]), "status": person["status"], "managerId": person["managerId"], "managerName": person["managerName"]}


def _agent_order(a, b):
    return sign(b["submitted"] - a["submitted"]) or sign(b["disbursedValue"] - a["disbursedValue"]) or locale_compare(a["name"], b["name"])


@documented("GET", "/api/v1/reports/agents")
def agent_report(request):
    viewer = require_user(request, permission="reports.team")
    period = _period(request)
    role_labels = agent_roles()
    people = agents_visible_to(viewer, role_labels)
    about = _about(period)
    if not people:
        return {**about, "scope": viewer.get("scope"), "agents": [], "totals": totals_of([])}
    ids = [person["id"] for person in people]
    figures = figures_in(ids, period_range(period), branch_condition(viewer))
    activity = activity_of(ids, branch_condition(viewer), draft_branch(viewer))
    agents = [{**person_of(person, role_labels), **(figures.get(person["id"]) or figures_of()), **activity[person["id"]]} for person in people]
    # Switched-off agents only while they have figures to show.
    agents = [agent for agent in agents if agent["status"] not in ("disabled", "deleted") or agent["submitted"] or agent["drafts"]]
    agents = js_sort(agents, _agent_order)
    return {**about, "scope": viewer.get("scope"), "agents": agents, "totals": totals_of(agents)}


def _same_range(a, b):
    left, right = period_range(a), period_range(b)
    return left["from"] == right["from"] and left["to"] == right["to"]


@documented("GET", "/api/v1/reports/agents/{id}")
def agent_detail(request, id):
    viewer = require_user(request, permission="reports.team")
    chosen = request.search_params.get("period")
    extra = bool(chosen) and is_period(chosen) and not any(period == chosen or _same_range(period, chosen) for period in COMPARED_PERIODS)
    columns = [chosen, *COMPARED_PERIODS] if extra else list(COMPARED_PERIODS)
    # Fix #1: an id Postgres can't read as a uuid is 404 too (Node failed with 500).
    if not AGENT_ID.fullmatch(str(id)) or not is_uuid(id):
        fail(404, "Agent not found.", "not_found")
    role_labels = agent_roles()
    found = agents_visible_to(viewer, role_labels, id)
    if not found:
        fail(404, "Agent not found.", "not_found")
    person = found[0]
    branch = branch_condition(viewer)
    by_period = [(period, figures_in([person["id"]], period_range(period), branch).get(person["id"]) or figures_of()) for period in columns]
    activity = activity_of([person["id"]], branch, draft_branch(viewer))
    scope, scope_params = scope_for(viewer)
    # Only the cases the viewer may open: the figures above are counts, these are links.
    recent = fetch_all(f'''SELECT id, reference, applicant_name AS "applicantName", company_name AS "companyName", loan_type AS "loanType", amount, status, submitted_at AS "submittedAt"
        FROM applications WHERE applications.sourced_by = %s AND ({scope}) ORDER BY submitted_at DESC LIMIT 8''', [person["id"], *scope_params])
    return {
        "scope": viewer.get("scope"),
        "agent": {**person_of(person, role_labels), "phone": person["phone"], "joinedAt": person["createdAt"], **activity[person["id"]]},
        "periods": [{**_about(period), **figures} for period, figures in by_period],
        "recent": recent,
    }


# ---------------------------------------------------------------------------
# Branches (administrators)
# ---------------------------------------------------------------------------

def _require_admin(request):
    viewer = require_user(request)
    if viewer.get("role") != "admin":
        fail(403, "Only an administrator can see branch performance.", "forbidden")
    return _period(request)


def branch_roles():
    """Roles a branch means something for: not administrators, nor a partner's staff."""
    return [role for role in list_roles() if role["key"] != "admin" and role.get("scope") != "partner"]


def open_by(where):
    """Open cases (count, value) by branch key, as of now."""
    condition, params = _and(("applications.status = ANY(%s::text[])", [open_statuses()]), where)
    rows = fetch_all(f'SELECT {BRANCH_KEY} AS key, count(*) AS open, coalesce(sum(applications.amount), 0) AS "openValue" FROM applications WHERE {condition} GROUP BY 1', params)
    return {row["key"]: {"open": as_int(row["open"]), "openValue": as_number(row["openValue"])} for row in rows}


def branch_of(branch):
    """`({ id, name, town = '', phone = '', active }) => ...`: defaults only for missing keys."""
    shaped = {key: branch[key] for key in ("id", "name") if key in branch}
    shaped.update({"town": branch.get("town", ""), "phone": branch.get("phone", ""), "active": branch.get("active") is not False})
    return shaped


@documented("GET", "/api/v1/reports/branches")
def branch_report(request):
    period = _require_admin(request)
    branches = list_branches()
    figures = figures_by(BRANCH_KEY, None, period_range(period))
    open = open_by(None)
    roles = [role["key"] for role in branch_roles()]
    staff_rows = fetch_all("SELECT branch_id, count(*) AS count FROM users WHERE branch_id IS NOT NULL AND status = ANY(%s::text[]) AND role = ANY(%s::text[]) GROUP BY branch_id", [["active", "invited"], roles])
    has_cases = {row["key"] for row in fetch_all(f"SELECT {BRANCH_KEY} AS key FROM applications GROUP BY 1")}
    staff_of = {row["branch_id"]: as_int(row["count"]) for row in staff_rows}

    def row_of(branch):
        return {**branch_of(branch), "staff": staff_of.get(branch.get("id")) or 0, **(figures.get(branch.get("id")) or figures_of()), **(open.get(branch.get("id")) or {"open": 0, "openValue": 0})}

    listed = [row_of(branch) for branch in [
        *[branch for branch in branches if branch.get("active") is not False],
        # A retired branch only while it still has staff or cases.
        *[branch for branch in branches if branch.get("active") is False and (staff_of.get(branch.get("id")) or branch.get("id") in has_cases)],
        *([NO_BRANCH] if "none" in has_cases else []),
    ]]
    # The agents' totals without what only agents have (drafts, active agents), plus staff.
    totals = totals_of([{**row, "drafts": 0} for row in listed])
    for key in ("agents", "active", "drafts"):
        del totals[key]
    return {**_about(period), "branches": listed, "totals": {**totals, "staff": float_sum(row["staff"] for row in listed)}}


@documented("GET", "/api/v1/reports/branches/{id}")
def branch_detail(request, id):
    period = _require_admin(request)
    id = str(id)
    branch = NO_BRANCH if id == "none" else next((entry for entry in list_branches() if entry.get("id") == id), None) if BRANCH_ID.fullmatch(id) else None
    if not branch:
        fail(404, "Branch not found.", "not_found")
    roles = branch_roles()
    role_labels = {role["key"]: role["label"] for role in roles}
    at_branch = ("applications.branch_id IS NULL", []) if id == "none" else ("applications.branch_id = %s", [id])
    figures = figures_by(BRANCH_KEY, at_branch, period_range(period))
    open = open_by(at_branch)
    who = ("branch_id IS NULL AND status = 'active'", []) if id == "none" else ("branch_id = %s AND status <> 'deleted'", [id])
    in_roles = ("role = ANY(%s::text[])", [list(role_labels)]) if roles else ("false", [])
    where, params = _and(who, in_roles)
    people = fetch_all(f"SELECT id, name, email, role, status FROM users WHERE {where} ORDER BY name ASC", params)
    stage_where, stage_params = _and(at_branch, ("applications.status = ANY(%s::text[])", [open_statuses()]))
    stages = fetch_all(f"SELECT status, count(*) AS count, coalesce(sum(amount), 0) AS value FROM applications WHERE {stage_where} GROUP BY status", stage_params)
    staff = js_sort([{**person, "roleLabel": role_labels.get(person["role"]) or person["role"]} for person in people],
                    lambda a, b: locale_compare(a["roleLabel"], b["roleLabel"]) or locale_compare(a["name"], b["name"]))
    count_of = {row["status"]: row for row in stages}
    return {
        **_about(period),
        "branch": branch_of(branch),
        "figures": {**(figures.get(id) or figures_of()), **(open.get(id) or {"open": 0, "openValue": 0})},
        "staff": staff,
        "stages": [{"status": status, "label": status_label(status), "count": as_int(count_of[status]["count"]), "value": as_number(count_of[status]["value"])} for status in open_statuses() if status in count_of],
    }


ROUTES = [
    ("GET", "/reports/branches", branch_report),
    ("GET", "/reports/branches/:id", branch_detail),
    ("GET", "/reports/agents", agent_report),
    ("GET", "/reports/agents/:id", agent_detail),
]
