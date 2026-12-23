"""The home dashboard and the public referral banner (api/_handlers/dashboard.js).

Every application figure is limited to the cases the viewer may see (scope_for: their scope,
the stages they work on and their branch), so an agent's approval rate is theirs alone and
no aggregate counts a case the viewer could not open.
"""
from applications.draft_staff import scope as draft_scope
from applications.visibility import scope_for
from core.contract import documented
from core.rbac import can, require_user
from core.roles import get_role, roles_with
from core.settings_store import get_setting
from staff.db import fetch_all, fetch_one, now
from staff.inputs import js_slice
from staff.views.users import js_to_number
from workflow.runtime import queue_condition
from .common import APPROVED_STATUSES, DAY_MS, DB_TIME_ZONE, as_int, as_number, ms_before, open_statuses, optional_number


def _days(raw):
    """`Math.min(365, Math.max(7, Number(days) || 30))`."""
    number = js_to_number(raw)
    number = 30 if number != number or number == 0 else number
    days = min(365.0, max(7.0, number))
    return int(days) if days.is_integer() else days


def _day(column):
    return f"to_char(date_trunc('day', {column} AT TIME ZONE {DB_TIME_ZONE}), 'YYYY-MM-DD')"


@documented("GET", "/api/v1/dashboard")
def dashboard(request):
    viewer = require_user(request, staff=True)
    scope, scope_params = scope_for(viewer)
    days = _days(request.search_params.get("days"))
    moment = now()
    start = ms_before(moment, days * DAY_MS)
    previous_start = ms_before(start, days * DAY_MS)
    approved, opened = APPROVED_STATUSES, open_statuses()

    def period_stats(start_at, end_at):
        row = fetch_one(f"""SELECT
            count(*) filter (where submitted_at >= %s and submitted_at < %s) AS submitted,
            count(*) filter (where decided_at >= %s and decided_at < %s and status = ANY(%s::text[])) AS approved,
            count(*) filter (where decided_at >= %s and decided_at < %s and status = 'declined') AS declined,
            coalesce(sum(coalesce(approved_amount, amount)) filter (where decided_at >= %s and decided_at < %s and status = ANY(%s::text[])), 0) AS "approvedValue",
            avg(extract(epoch from (decided_at - submitted_at)) / 3600) filter (where decided_at >= %s and decided_at < %s) AS "decisionHours"
            FROM applications WHERE {scope}""", [start_at, end_at, start_at, end_at, approved, start_at, end_at, start_at, end_at, approved, start_at, end_at, *scope_params])
        approvals, declines = as_int(row["approved"]), as_int(row["declined"])
        return {"submitted": as_int(row["submitted"]), "approved": approvals, "declined": declines,
                "approvalRate": approvals / (approvals + declines) if approvals + declines else None,
                "approvedValue": as_number(row["approvedValue"]), "decisionHours": optional_number(row["decisionHours"])}

    def grouped(select, where, params, group, order=""):
        return fetch_all(f"SELECT {select} FROM applications WHERE ({scope}) AND {where} GROUP BY {group}{order}", [*scope_params, *params])

    current, previous = period_stats(start, moment), period_stats(previous_start, start)
    pipeline = fetch_one(f"SELECT count(*) AS count, coalesce(sum(amount), 0) AS value FROM applications WHERE ({scope}) AND status = ANY(%s::text[])", [*scope_params, opened])
    funnel = grouped("status, count(*) AS count, coalesce(sum(amount), 0) AS value", "submitted_at >= %s", [start], "status")
    trend = grouped(f"{_day('submitted_at')} AS day, channel, count(*) AS count", "submitted_at >= %s", [start], "1, channel", " ORDER BY 1")
    mix = grouped('loan_type AS "loanType", count(*) AS count, coalesce(sum(amount), 0) AS value', "submitted_at >= %s", [start], "loan_type")
    outcomes = fetch_all(f"SELECT prescreens.outcome, count(*) AS count FROM prescreens INNER JOIN applications ON applications.id = prescreens.application_id WHERE ({scope}) AND applications.submitted_at >= %s GROUP BY prescreens.outcome", [*scope_params, start])
    decisions = fetch_all(f"""SELECT {_day('decided_at')} AS day,
        count(*) filter (where status = ANY(%s::text[])) AS approved,
        count(*) filter (where status = 'declined') AS declined,
        coalesce(sum(coalesce(approved_amount, amount)) filter (where status = ANY(%s::text[])), 0) AS "approvedValue",
        avg(extract(epoch from (decided_at - submitted_at)) / 3600) AS "decisionHours"
        FROM applications WHERE ({scope}) AND decided_at >= %s GROUP BY 1 ORDER BY 1""", [approved, approved, *scope_params, start])
    open_by_status = fetch_all(f"SELECT status, count(*) AS count, coalesce(sum(amount), 0) AS value FROM applications WHERE ({scope}) AND status = ANY(%s::text[]) GROUP BY status", [*scope_params, opened])

    result = {
        "role": viewer["role"],
        "permissions": viewer["permissions"],
        "days": days,
        "kpis": {"current": current, "previous": previous, "pipeline": {"count": as_int(pipeline["count"]), "value": as_number(pipeline["value"])}},
        "funnel": [{"status": row["status"], "count": as_int(row["count"]), "value": as_number(row["value"])} for row in funnel],
        "trend": [{"day": row["day"], "channel": row["channel"], "count": as_int(row["count"])} for row in trend],
        "mix": [{"loanType": row["loanType"], "count": as_int(row["count"]), "value": as_number(row["value"])} for row in mix],
        "prescreenOutcomes": {str(row["outcome"]): as_int(row["count"]) for row in outcomes},
        "decisions": [{"day": row["day"], "approved": as_int(row["approved"]), "declined": as_int(row["declined"]), "approvedValue": as_number(row["approvedValue"]), "decisionHours": optional_number(row["decisionHours"])} for row in decisions],
        "openByStatus": [{"status": row["status"], "count": as_int(row["count"]), "value": as_number(row["value"])} for row in open_by_status],
    }

    # Who brings business in: agents and RMs, within the viewer's scope.
    if can(viewer, "reports.team"):
        rows = fetch_all(f"""SELECT users.id, users.name, users.role, count(*) AS submitted,
            count(*) filter (where applications.status = ANY(%s::text[])) AS approved,
            count(*) filter (where applications.decided_at IS NOT NULL) AS decided,
            coalesce(sum(coalesce(applications.approved_amount, applications.amount)) filter (where applications.status = ANY(%s::text[])), 0) AS "approvedValue"
            FROM applications INNER JOIN users ON users.id = applications.sourced_by
            WHERE ({scope}) AND applications.submitted_at >= %s
            GROUP BY users.id, users.name, users.role ORDER BY count(*) DESC LIMIT 10""", [approved, approved, *scope_params, start])
        result["leaderboard"] = [{"id": row["id"], "name": row["name"], "role": row["role"], "submitted": as_int(row["submitted"]), "approved": as_int(row["approved"]),
                                  "conversion": as_int(row["approved"]) / as_int(row["decided"]) if as_int(row["decided"]) else None, "approvedValue": as_number(row["approvedValue"])} for row in rows]

    if can(viewer, "system.health"):
        rows = fetch_all("SELECT lms_sync_status AS status, count(*) AS count FROM applications WHERE lms_sync_status <> 'not_configured' GROUP BY lms_sync_status")
        result["lmsHealth"] = {str(row["status"]): as_int(row["count"]) for row in rows}

    if can(viewer, "cases.work"):
        sla_days = get_setting("workflow")["slaDays"]
        overdue_before = ms_before(moment, js_to_number(sla_days) * DAY_MS)
        in_queue, queue_params = queue_condition(viewer)
        queue = fetch_one(f"""SELECT
            count(*) filter (where {in_queue}) AS "inMyQueue",
            count(*) filter (where assigned_officer IS NULL and status = ANY(%s::text[])) AS unassigned,
            count(*) filter (where assigned_officer = %s and status = ANY(%s::text[])) AS mine,
            count(*) filter (where status = 'pending_approval') AS "awaitingDecision",
            count(*) filter (where status = 'info_requested') AS "waitingOnApplicant",
            count(*) filter (where status = ANY(%s::text[]) and submitted_at < %s) AS overdue
            FROM applications WHERE {scope}""", [*queue_params, opened, viewer["id"], opened, opened, overdue_before, *scope_params])
        mine = fetch_one("SELECT count(*) AS judgements, count(*) filter (where verdict = 'approve') AS approvals FROM appraisals WHERE officer_id = %s AND created_at >= %s", [viewer["id"], start])
        result["queue"] = {"inMyQueue": as_int(queue["inMyQueue"]), "unassigned": as_int(queue["unassigned"]), "mine": as_int(queue["mine"]), "awaitingDecision": as_int(queue["awaitingDecision"]),
                           "waitingOnApplicant": as_int(queue["waitingOnApplicant"]), "overdue": as_int(queue["overdue"]), "slaDays": sla_days,
                           "myJudgements": as_int(mine["judgements"]), "myApprovals": as_int(mine["approvals"])}

    # Unfinished applications this person may follow up.
    if can(viewer, "drafts.view"):
        drafts, draft_params = draft_scope(viewer)
        row = fetch_one(f"SELECT count(*) AS count, coalesce(sum(d.amount), 0) AS value FROM application_drafts d WHERE {drafts} AND d.expires_at >= %s", [*draft_params, moment])
        result["drafts"] = {"count": as_int(row["count"]), "value": as_number(row["value"])}

    # People who bring business in see their latest cases on the dashboard itself.
    if can(viewer, "applications.assist"):
        result["recent"] = fetch_all(f'''SELECT id, reference, applicant_name AS "applicantName", loan_type AS "loanType", amount, status, submitted_at AS "submittedAt"
            FROM applications WHERE {scope} ORDER BY submitted_at DESC LIMIT 8''', scope_params)

    return result


@documented("GET", "/api/v1/referrals/{code}")
def referral(request, code):
    """Public: who a referral link belongs to (first name and role only)."""
    code = js_slice((code or "").upper(), 20)
    referring = roles_with("applications.assist")
    if not referring:
        return {"referrer": None}
    person = fetch_one("SELECT name, role FROM users WHERE referral_code = %s AND role = ANY(%s::text[]) AND status = 'active' LIMIT 1", [code, referring])
    if not person:
        return {"referrer": None}
    role = get_role(person["role"])
    return {"referrer": {"firstName": person["name"].split(" ")[0], "role": person["role"], "roleLabel": (role or {}).get("label") or person["role"], "code": code}}


ROUTES = [("GET", "/dashboard", dashboard), ("GET", "/referrals/:code", referral)]
