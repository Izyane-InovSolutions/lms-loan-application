"""The scheduled work for loan buyouts (docs/loan-buyouts.md): reminders of what a case waits for, word of a payment
that is late, escalation of what stays open, and the check that nobody else has started answering (activation.py).

Beat runs it every half hour. It decides nothing about a loan. Each thing somebody is waiting for has a row in
obligation_reminders while it is outstanding, and a reminder goes out only to the run that managed to update that
row, so two workers, or a run repeated after a crash, never send one twice."""
import datetime as dt
import logging
import os

from django.db import transaction

from core.http import report_error
from core.kv import kv
from core.security._js import iso_string
from staff.db import execute, fetch_all, fetch_one, now
from staff.notify import credit_staff_ids
from .activation import BEAT_KEY, BEAT_SECONDS, recheck
from .booking import open_booking
from .obligation_notices import tell_applicant, tell_staff
from .obligation_views import question_for
from .obligations import load_obligations, overdue_of, requirements
from .reapprovals import open_reapproval
from .records import find_application

log = logging.getLogger(__name__)
RUN_KEY, RECHECK_KEY = "los:obligations:running", "los:obligations:rechecked"
UNDECIDED = ("submitted", "in_review", "info_requested", "pending_approval")


def waiting_on(application, case):
    """What this case waits for now: (kind, subject id, permission of who acts, what it says). The applicant's own
    things are one entry without a permission."""
    needs = requirements(application, case) if application["status"] in UNDECIDED else []
    wanted = [entry["customerMessage"] for entry in needs if entry["customerMessage"] and entry["blocksApproval"]]
    if question_for(application, case):
        wanted.append("A settlement amount changed. Sign in to accept or refuse the amount you would now receive.")
    if wanted:
        yield "applicant", None, None, " ".join(wanted)
    checks = [entry["message"] for entry in needs if entry["waitingFor"] == "verifier"]
    if checks:
        yield "verification", None, "obligations.verify", "Waiting for " + "; ".join(checks) + "."
    asked = open_reapproval(application["id"])
    if asked and asked["status"] == "pending":
        yield "reapproval", asked["id"], "cases.decide", "A changed split is waiting to be approved."
    booked = open_booking(application["id"])
    if booked:
        yield "booking", booked["id"], "cases.disburse", f"The LMS booking {booked['lmsReference']} is waiting to be checked."
    for late in overdue_of(application, case):
        yield f"overdue_{late['kind']}", late["id"], "cases.disburse", f"The payment to {late['label']} hasn’t been {'confirmed' if late['kind'] == 'confirm' else 'made'} in time."


def due(application_id, kind, subject, every, *, at_once=False, most=None):
    """Claims one reminder. True for the only run that may send it now."""
    execute("INSERT INTO obligation_reminders (application_id, kind, subject_id, first_seen_at) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING", [application_id, kind, subject, now()])
    if every is None and not at_once:
        return False
    before = now() - dt.timedelta(days=every or 36500)
    return bool(fetch_one("""UPDATE obligation_reminders SET sent=sent+1, last_sent_at=%s WHERE application_id=%s AND kind=%s AND subject_id IS NOT DISTINCT FROM %s::uuid
        AND (last_sent_at IS NULL AND (%s OR first_seen_at <= %s) OR last_sent_at <= %s) AND (%s::int IS NULL OR sent < %s::int) RETURNING id""", [now(), application_id, kind, subject, at_once, before, before, most, most]))


def escalated(application_id, kind, subject, after):
    """True once, when something has been open for longer than the rules allow."""
    if after is None:
        return False
    found = fetch_one("SELECT first_seen_at FROM obligation_reminders WHERE application_id=%s AND kind=%s AND subject_id IS NOT DISTINCT FROM %s::uuid", [application_id, kind, subject])
    return bool(found) and found["first_seen_at"] <= now() - dt.timedelta(days=after) and due(application_id, f"escalated_{kind}", subject, None, at_once=True, most=1)


def forget_settled(application_id, open_now):
    """What is no longer outstanding starts afresh if it comes back."""
    for row in fetch_all("SELECT id, kind, subject_id FROM obligation_reminders WHERE application_id=%s", [application_id]):
        if (row["kind"].removeprefix("escalated_"), str(row["subject_id"] or "")) not in open_now:
            execute("DELETE FROM obligation_reminders WHERE id=%s", [row["id"]])


def role_holders(roles, application):
    rows = fetch_all("SELECT id FROM users WHERE role=ANY(%s) AND status='active' AND (%s::text IS NULL OR branch_id IS NULL OR branch_id=%s OR role='admin')", [list(roles), application.get("branchId"), application.get("branchId")])
    return [row["id"] for row in rows]


def remind(application_id, origin):
    sent = 0
    with transaction.atomic():
        application = find_application(application_id)
        case = load_obligations(application_id)
        rules, open_now = case["policy"]["reminders"], set()
        for kind, subject, permission, said in waiting_on(application, case):
            open_now.add((kind, str(subject or "")))
            if permission is None:
                if due(application_id, kind, subject, rules["applicantEveryDays"], most=rules["applicantMost"]):
                    sent += tell_applicant(application, "reminder", origin, needed=said)
                continue
            # A late payment is told at once; the rest after the days the rules give, and again as often.
            if due(application_id, kind, subject, rules["staffAfterDays"], at_once=kind.startswith("overdue")):
                tell_staff(application, credit_staff_ids(permission=permission, branch_id=application.get("branchId")), "obligation_reminder", "still waiting", said, origin)
                sent += 1
            if rules["escalateToRoles"] and escalated(application_id, kind, subject, rules["escalateAfterDays"]):
                tell_staff(application, role_holders(rules["escalateToRoles"], application), "obligation_escalated", "open for too long", said, origin)
                sent += 1
        forget_settled(application_id, open_now)
    return sent


def run():
    """One scheduled run. A case that fails is reported and doesn't stop the others."""
    kv.client.set(BEAT_KEY, f'"{iso_string(now())}"', ex=BEAT_SECONDS)
    if not kv.client.set(RUN_KEY, "1", nx=True, ex=25 * 60):
        return {"skipped": "running"}
    try:
        if kv.client.set(RECHECK_KEY, "1", nx=True, ex=55 * 60):
            recheck()
        origin, sent = os.environ.get("APP_URL") or "", 0
        cases = fetch_all("""SELECT a.id FROM applications a WHERE a.status NOT IN ('declined','withdrawn','expired') AND los_has_obligations(a.id)
            AND (a.status<>'disbursed' OR EXISTS (SELECT 1 FROM loan_buyouts b WHERE b.application_id=a.id AND b.status='active')) ORDER BY a.submitted_at""")
        for row in cases:
            try:
                sent += remind(str(row["id"]), origin)
            except Exception as error:  # noqa: BLE001
                report_error(source="obligations", message=f"Reminders failed: {error}", route="scheduled obligations check", detail={"applicationId": str(row["id"])})
        return {"cases": len(cases), "sent": sent}
    finally:
        kv.client.delete(RUN_KEY)
