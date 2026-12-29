"""Approving a loan's split again after a settlement changed, and taking an approval back (docs/loan-buyouts.md).

An approval is of one split: so much to each creditor, so much in charges, the rest to the applicant. When a creditor's
figures are verified again and differ, nothing more is paid. Somebody asks for the new split to be approved, a
different person who may decide the case does so, and when it leaves the applicant less than they accepted, they
answer too. The loan's amount never changes here: for another amount the approval is taken back and made again."""
from django.db import transaction

from core.http import fail
from core.json import camelize
from core.settings_store import get_setting
from staff.db import execute, fetch_one, is_uuid, now
from workflow.definition import obj
from workflow.runtime import case_workflow, system_transition
from .buyout_math import money, record_assessment, same_split
from .buyouts import LIVE, insert, lock_case, record_review, require_another_person, rows, update, why
from .eligibility import format_number, kwacha, price_loan
from .obligations import affordability_views, case_problem, drift_of, load_obligations, product_of
from .records import add_event, find_application

OPEN = ("pending", "awaiting_applicant")


def reapprovals_of(application_id):
    return rows("loan_reapprovals", application_id)


def open_reapproval(application_id):
    return next((row for row in reapprovals_of(application_id) if row["status"] in OPEN), None)


def reapproval_of(application_id, id):
    row = camelize(fetch_one("SELECT * FROM loan_reapprovals WHERE id=%s AND application_id=%s", [id, application_id])) if is_uuid(id) else None
    if not row:
        fail(404, "That request isn’t on this application.", "not_found")
    return row


def checked_drift(application, case):
    """The changed split, once it has been worked out that it could be approved at all."""
    drift = drift_of(application, case)
    if application["status"] not in ("approved", "accepted", "disbursed") or not drift:
        fail(409, "The split is the one that was approved: there is nothing to approve again.", "invalid_state")
    problem = case_problem(application, case, drift["now"])
    if problem:
        fail(409, f"This can’t be approved as it stands. {problem[1]} Get other figures verified, or take the approval back and approve another amount.", problem[0])
    return drift


def proposal_of(drift):
    return {"split": drift["now"], "loans": {loan["id"]: loan["now"] for loan in drift["loans"]}}


def still_proposed(row, drift):
    proposed = row["proposed"]
    return same_split(proposed["split"], drift["now"]) and {id: money(value) for id, value in proposed["loans"].items()} == proposal_of(drift)["loans"]


def superseded(row):
    update("loan_reapprovals", row["id"], {"status": "superseded", "decided_at": now(), "decision_note": "The figures changed again"})


def ask(viewer, application, value):
    reason = why(value.get("reason"), "Say why the settlement changed.")
    with transaction.atomic():
        lock_case(application["id"])
        application, case = find_application(application["id"]), load_obligations(application["id"])
        drift, waiting = checked_drift(application, case), open_reapproval(application["id"])
        if waiting and still_proposed(waiting, drift):
            fail(409, "This split is already waiting to be approved.", "in_progress")
        if waiting:
            superseded(waiting)
        row = insert("loan_reapprovals", {"application_id": application["id"], "before": {"split": drift["before"], "loans": {loan["id"]: loan["before"] for loan in drift["loans"]}}, "proposed": proposal_of(drift), "reason": reason,
            "requested_by": viewer["id"], "requested_by_name": viewer["name"]})
        record_review(application["id"], "reapproval", row["id"], before=None, after="pending", comments=reason, officer=viewer, detail={"before": row["before"], "proposed": row["proposed"]})
        add_event(application_id=application["id"], actor=viewer, type="settlement", message=f"Asked for the changed split to be approved: {money_line(drift)}. {reason}", detail={"reapprovalId": row["id"]})
    return row


def money_line(drift):
    return f"settlements {kwacha(float(drift['before']['settlements']))} to {kwacha(float(drift['now']['settlements']))}, left for the applicant {kwacha(float(drift['before']['additionalFunds']))} to {kwacha(float(drift['now']['additionalFunds']))}"


def finish(application, case, row, actor):
    """Records the split as approved: from here on it is the one payments are checked against."""
    result = affordability_views(application, case)
    if not result["passes"]:
        fail(409, f"This loan isn’t affordable with the commitments that still count: {result['reason']}", "not_affordable")
    record_assessment(application["id"], "reapproval", {**result, "split": drift_of(application, case)["now"], "reapprovalId": row["id"]}, actor=actor)


def decide(viewer, application, id, value):
    """Approves or rejects a changed split, under the same limits as an approval of the loan."""
    approve, note = value.get("decision") == "approve", why(value.get("note"), "Explain the decision.")
    if value.get("decision") not in ("approve", "reject"):
        fail(400, "Choose approve or reject.", "invalid_input")
    with transaction.atomic():
        lock_case(application["id"])
        application, case, row = find_application(application["id"]), load_obligations(application["id"]), reapproval_of(application["id"], id)
        if row["status"] != "pending":
            fail(409, "This request has already been dealt with.", "invalid_state")
        require_another_person(viewer, application, [row["requestedBy"], *[buyout["verifiedBy"] for buyout in case["buyouts"]]], "approve the changed split")
        roles = case["policy"]["settlements"]["reapprovalRoles"] or obj(case["policy"]["purposes"].get(case["purpose"])).get("approverRoles")
        if roles and viewer["role"] not in roles:
            fail(403, "The rules name who can approve a changed split, and your role isn’t one of them.", "approver_role")
        lowest, highest = viewer.get("approvalMin") or 0, viewer.get("approvalMax")
        if application["approvedAmount"] < lowest or highest is not None and application["approvedAmount"] > highest:
            fail(403, f"This loan of K{format_number(application['approvedAmount'])} is outside the amounts you can approve.", "over_limit")
        status = "rejected"
        if approve:
            drift = checked_drift(application, case)
            if not still_proposed(row, drift):
                fail(409, "The figures have changed since this was asked for. Ask again with the new ones.", "stale")
            status = "awaiting_applicant" if drift["topUpReduced"] else "approved"
            if status == "approved":
                finish(application, case, row, viewer)
        updated = update("loan_reapprovals", row["id"], {"status": status, "decided_by": viewer["id"], "decided_by_name": viewer["name"], "decided_at": now(), "decision_note": note})
        record_review(application["id"], "reapproval", row["id"], before="pending", after=status, comments=note, officer=viewer)
        said = {"rejected": "Changed split rejected", "approved": "Changed split approved", "awaiting_applicant": "Changed split approved, once the applicant agrees to receiving less"}[status]
        add_event(application_id=application["id"], actor=viewer, type="settlement", message=f"{said}: {note}", detail={"reapprovalId": row["id"]})
    return row, updated


def answer(viewer, application, id, agreed, consent):
    """The applicant's answer to receiving less. `consent` is the row that records it, when they agree."""
    if not isinstance(agreed, bool):
        fail(400, "Accept or refuse the new amount.", "invalid_input")
    with transaction.atomic():
        lock_case(application["id"])
        application, case, row = find_application(application["id"]), load_obligations(application["id"]), reapproval_of(application["id"], id)
        if row["status"] != "awaiting_applicant":
            fail(409, "There is nothing here waiting for your answer.", "invalid_state")
        if agreed:
            drift = drift_of(application, case)
            if not drift or not still_proposed(row, drift):
                fail(409, "The figures have changed again. We will ask you once more when they are settled.", "stale")
            finish(application, case, row, None)
            execute("INSERT INTO consents(application_id,type,granted,notice_version,method,captured_by,ip) VALUES (%s,'offer',true,%s,'applicant_checkbox',%s,%s)", [application["id"], f"split:{id}:K{drift['now']['additionalFunds']}", viewer["id"], consent])
        status = "approved" if agreed else "refused"
        updated = update("loan_reapprovals", row["id"], {"status": status, "answered_at": now()})
        record_review(application["id"], "reapproval", row["id"], before="awaiting_applicant", after=status, comments="Answered by the applicant", officer=viewer)
        left = kwacha(float(row["proposed"]["split"]["additionalFunds"]))
        add_event(application_id=application["id"], actor=viewer, type="settlement", message=f"{'Accepted' if agreed else 'Refused'} receiving {left} after the settlements", detail={"reapprovalId": row["id"]}, visible_to_customer=True)
    return row, updated


def approving_state(flow):
    """Where this workflow approves a case: its approval stage, or the stage that does everything in one step."""
    found = [(bool(obj(action.get("options")).get("singleStep")), state["id"]) for state in flow["definition"]["states"] for action in state.get("actions") or [] if action["kind"] == "approve"]
    return min(found, key=lambda entry: entry[0])[1] if found else None


def reopen(viewer, application, value):
    """Takes the approval back, so the case can be approved again with other terms or sent back for more work. Only
    while no money has moved. The offer made on it no longer counts, and stays on file as replaced."""
    reason = why(value.get("reason"), "Say why the approval is being taken back.")
    with transaction.atomic():
        lock_case(application["id"])
        application, case = find_application(application["id"]), load_obligations(application["id"])
        target = approving_state(case_workflow(application)["flow"])
        if application["status"] not in ("approved", "accepted") or not target or not case["buyouts"]:
            fail(409, "Only an approved loan that settles others, and isn’t paid out yet, can be reopened here.", "invalid_state")
        if any(row["status"] in LIVE for row in case["settlements"]):
            fail(409, "A payment has been made or started on this case. Record it as failed or reversed first.", "settlement_started")
        if application.get("lmsSyncStatus") in ("sending", "synced", "uncertain"):
            fail(409, "This loan is in the LMS, or may be. Take it out there and reconcile the case first.", "lms_state")
        waiting = open_reapproval(application["id"])
        if waiting:
            superseded(waiting)
        execute("UPDATE application_documents SET slot='replaced.'||slot, label=label||' (replaced)' WHERE application_id=%s AND source='system' AND slot LIKE 'offer.%%'", [application["id"]])
        approved = {"amount": application["approvedAmount"], "tenure": application["approvedTenure"]}
        price = {} if application.get("terms") else price_loan(application["amount"], application["tenure"], product_of(application))
        moved = system_transition(application, target, actor=viewer, settings={"offers": get_setting("offers")},
            changes={"approved_amount": None, "approved_tenure": None, "decided_at": None, "accepted_at": None, "offer_expires_at": None, **({"total_repayable": price["total"], "monthly_instalment": price["monthly"]} if price else {})},
            event={"type": "decision", "message": f"Approval taken back: {reason}", "customerMessage": "We are looking at your application again because a settlement amount changed. The earlier offer no longer stands.", "visible_to_customer": True})
        if not moved:
            fail(409, "Someone else has updated this case. Refresh and try again.", "stale")
        record_review(application["id"], "reapproval", application["id"], before=application["status"], after="reopened", comments=reason, officer=viewer, detail={"approved": approved})
    return {"approved": approved, "status": application["status"]}, {"status": moved["application"]["status"], "reason": reason}
