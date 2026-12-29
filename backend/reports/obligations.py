"""Loan buyouts, clearance letters and their payments, counted from the cases themselves (docs/loan-buyouts.md).

A viewer sees the cases they could open (visibility.scope_for). The period is the day a case was submitted, as in
the other reports; what is pending, overdue, outstanding or failed is as of now."""
import math

from applications.buyouts import today
from applications.loan_policy import DEFAULTS
from applications.loan_purposes import CLEARANCE, CONSOLIDATION, NORMAL, NPA_BUYOUT, PURPOSES, TOP_UP
from applications.obligations import disbursement_conditions, load_obligations
from applications.records import find_application
from applications.visibility import scope_for
from core.contract import documented
from core.http import fail
from core.rbac import require_user
from staff.db import fetch_all
from staff.views.users import js_to_number
from .periods import period_range
from .performance import _about, _and, _period, _within

ACTIVE = "EXISTS (SELECT 1 FROM loan_buyouts b WHERE b.application_id=applications.id AND b.status<>'released'"
PURPOSE = "coalesce((SELECT purpose FROM application_purposes p WHERE p.application_id=applications.id), 'NORMAL_LOAN')"
NEWEST_LETTER = "SELECT 1 FROM clearance_letters l WHERE l.application_id=applications.id AND NOT EXISTS (SELECT 1 FROM clearance_letters n WHERE n.account_id=l.account_id AND (n.created_at,n.id)>(l.created_at,l.id))"
PAID = "coalesce((SELECT sum(s.confirmed_amount) FROM loan_settlements s WHERE s.buyout_id=b.id AND s.status IN ('confirmed','partial')),0)"
OPEN = "applications.status NOT IN ('declined','withdrawn','expired')"
PASSED = "applications.status IN ('approved','accepted','disbursed')"
UNPAID = f"b.status='active' AND (b.verified_settlement IS NULL OR {PAID}<b.verified_settlement)"
NOT_MADE_GOOD = "NOT EXISTS (SELECT 1 FROM loan_settlements n WHERE n.application_id=s.application_id AND n.component=s.component AND n.buyout_id IS NOT DISTINCT FROM s.buyout_id AND n.initiated_at>s.initiated_at AND n.status='confirmed')"


def payments(condition):
    return f"EXISTS (SELECT 1 FROM loan_settlements s WHERE s.application_id=applications.id AND {condition})"


def days(key):
    """A number of days from the rules a case was filed under."""
    return f"coalesce((SELECT (v.policy#>>'{{settlements,{key}}}')::int FROM application_purposes p JOIN loan_policy_versions v ON v.version=p.policy_version WHERE p.application_id=applications.id), {DEFAULTS['settlements'][key]})"


def lists():
    """What each figure counts, as a condition on applications."""
    day = f"DATE '{today().isoformat()}'"
    expired = f"b.status='active' AND NOT (b.verified_settlement IS NOT NULL AND {PAID}>=b.verified_settlement) AND (b.verification_status='EXPIRED' OR b.verified_until<{day} OR b.quotation_expires_on<{day})"
    return {
        "internalBuyouts": ("Internal loan buyouts", f"{ACTIVE} AND b.kind='internal')"),
        "externalBuyouts": ("External loan buyouts", f"{ACTIVE} AND b.kind='external')"),
        "consolidations": ("Loan consolidations", f"{PURPOSE}='{CONSOLIDATION}'"),
        "buyoutsWithTopUp": ("Buyouts with a top-up", f"{PURPOSE}='{TOP_UP}'"),
        "clearanceApplications": ("Non-performing account applications", f"{PURPOSE} IN ('{CLEARANCE}','{NPA_BUYOUT}')"),
        "reportedAccounts": ("Cases with a reported account", "EXISTS (SELECT 1 FROM non_performing_accounts a WHERE a.application_id=applications.id)"),
        "pendingVerification": ("Waiting to be verified", f"{OPEN} AND ({ACTIVE} AND b.status='active' AND b.verification_status='PENDING_VERIFICATION') OR EXISTS ({NEWEST_LETTER} AND l.status='PENDING_VERIFICATION'))"),
        "verified": ("Every settlement verified", f"{OPEN} AND {ACTIVE}) AND NOT {ACTIVE} AND b.verification_status<>'VERIFIED')"),
        "rejectedLetters": ("Rejected clearance letters", f"EXISTS ({NEWEST_LETTER} AND l.status='REJECTED')"),
        "expiredQuotations": ("Expired quotations and figures", f"{OPEN} AND {ACTIVE} AND {expired})"),
        "awaitingReapproval": ("Changed splits to approve", "EXISTS (SELECT 1 FROM loan_reapprovals r WHERE r.application_id=applications.id AND r.status IN ('pending','awaiting_applicant'))"),
        "outstandingSettlements": ("Settlements still to be paid", f"{PASSED} AND {ACTIVE} AND {UNPAID})"),
        "overdueSettlements": ("Overdue settlements", f"""{PASSED} AND ({payments(f"s.status='initiated' AND s.initiated_at < now() - make_interval(days => {days('confirmWithinDays')})")}
            OR applications.accepted_at < now() - make_interval(days => {days('startWithinDays')}) AND {ACTIVE} AND {UNPAID} AND NOT EXISTS (SELECT 1 FROM loan_settlements s WHERE s.buyout_id=b.id AND s.status='initiated')))"""),
        "partialSettlements": ("Part-paid settlements", f"{ACTIVE} AND {UNPAID} AND {PAID}>0)"),
        "failedSettlements": ("Failed or reversed payments", payments(f"s.status IN ('failed','reversed','partial') AND {NOT_MADE_GOOD}")),
        "reversedSettlements": ("Reversed payments", payments("s.status='reversed'")),
        "outstandingConditions": ("Payouts waiting for a condition", f"applications.status='accepted' AND {ACTIVE})"),
        "pendingBookings": ("Waiting to be booked in the LMS", f"applications.status IN ('accepted','disbursed') AND applications.lms_sync_status<>'synced' AND {ACTIVE}) AND NOT {ACTIVE} AND {UNPAID})"),
        "reconciliationExceptions": ("To reconcile", f"{ACTIVE}) AND ({payments(f'''s.status IN ('confirmed','partial') AND s.reconciled_at IS NULL AND applications.status='disbursed' OR s.status='reversed' AND {NOT_MADE_GOOD}''')} OR applications.lms_sync_status IN ('uncertain','failed'))"),
        "completedBuyouts": ("Completed buyouts", f"{ACTIVE} AND b.status='settled') AND NOT {ACTIVE} AND b.status='active')"),
    }


SETTLES = "(SELECT coalesce(sum(coalesce(b.verified_settlement, b.stated_settlement, 0)), 0) FROM loan_buyouts b WHERE b.application_id=applications.id AND b.status<>'released')"
SETTLING = "EXISTS (SELECT 1 FROM loan_buyouts b WHERE b.application_id=applications.id AND b.status<>'released')"


def page_of(request, key, fallback, most=math.inf):
    number = js_to_number(request.search_params.get(key) or fallback)
    if not math.isfinite(number) or number != int(number) or not 1 <= number <= most:
        fail(400, "That page doesn’t exist.", "invalid_input")
    return int(number)


def totals_for(where, params):
    """What approved loans that settle others add up to. A top-up counts once it is confirmed as paid."""
    paid = lambda component: f"(SELECT coalesce(sum(s.confirmed_amount),0) FROM loan_settlements s WHERE s.application_id=applications.id AND s.component='{component}' AND s.status IN ('confirmed','partial'))"  # noqa: E731
    return fetch_all(f"""SELECT count(*) AS cases, coalesce(sum(applications.approved_amount),0) AS approved, coalesce(sum({SETTLES}),0) AS settlements, coalesce(sum({paid('settlement')}),0) AS "creditorsPaid",
        coalesce(sum(greatest({SETTLES}-{paid('settlement')},0)),0) AS "creditorsOwed", coalesce(sum({paid('top_up')}),0) AS "topUpsPaid" FROM applications WHERE ({where}) AND {PASSED} AND {SETTLING}""", params)[0]


def waiting_for(id):
    application = find_application(id)
    return [entry["label"] for entry in disbursement_conditions(application, load_obligations(id)) if not entry["met"]]


@documented("GET", "/api/v1/reports/obligations")
def obligations_report(request):
    viewer = require_user(request, any_permission=["cases.work", "obligations.verify", "cases.decide", "cases.disburse", "reports.team"])
    period, chosen, query = _period(request), request.search_params.get("list"), request.search_params
    found, purpose = lists(), query.get("purpose")
    if chosen and chosen not in found or purpose and purpose not in PURPOSES:
        fail(400, "Choose one of the report’s lists and purposes.", "invalid_input")
    where, params = _and(scope_for(viewer), _within("applications.submitted_at", period_range(period)), (f"{PURPOSE}=%s", [purpose]) if purpose else None,
        ("applications.status=%s", [query["status"]]) if query.get("status") else None, ("applications.branch_id=%s", [query["branch"]]) if query.get("branch") else None)
    counts = fetch_all(f"SELECT {', '.join(f'count(*) filter (where {condition}) AS n{index}, coalesce(sum({SETTLES}) filter (where {condition}), 0) AS v{index}' for index, (_, condition) in enumerate(found.values()))} FROM applications WHERE {where}", params)[0]
    breakdown = fetch_all(f"""SELECT {PURPOSE} AS purpose, applications.status, count(*) AS count, coalesce(sum(applications.amount),0) AS amount FROM applications WHERE ({where}) AND ({PURPOSE}<>'{NORMAL}' OR {SETTLING}) GROUP BY 1,2 ORDER BY 1,2""", params)
    cases, total, page, size = None, None, page_of(request, "page", 1), page_of(request, "pageSize", 50, 200)
    if chosen:
        wanted = f"({where}) AND ({found[chosen][1]})"
        total = fetch_all(f"SELECT count(*) AS n FROM applications WHERE {wanted}", params)[0]["n"]
        cases = fetch_all(f"""SELECT applications.id, applications.reference, applications.applicant_name AS "applicantName", applications.status, applications.amount, applications.approved_amount AS "approvedAmount", applications.submitted_at AS "submittedAt",
            {PURPOSE} AS purpose, {SETTLES} AS settles, (SELECT coalesce(sum(s.confirmed_amount),0) FROM loan_settlements s WHERE s.application_id=applications.id AND s.component='settlement' AND s.status IN ('confirmed','partial')) AS paid
            FROM applications WHERE {wanted} ORDER BY applications.submitted_at DESC, applications.id LIMIT %s OFFSET %s""", [*params, size, (page - 1) * size])
        cases = [{**row, "purposeLabel": PURPOSES[row["purpose"]]["label"], "waitingFor": waiting_for(str(row["id"])) if chosen == "outstandingConditions" else []} for row in cases]
    return {**_about(period), "lists": [{"key": key, "label": label, "count": counts[f"n{index}"], "value": counts[f"v{index}"]} for index, (key, (label, _)) in enumerate(found.items())],
        "breakdown": [{**row, "purposeLabel": PURPOSES[row["purpose"]]["label"]} for row in breakdown], "totals": totals_for(where, params), "list": chosen or None, "cases": cases, "total": total, "page": page, "pageSize": size}


ROUTES = [("GET", "/reports/obligations", obligations_report)]
