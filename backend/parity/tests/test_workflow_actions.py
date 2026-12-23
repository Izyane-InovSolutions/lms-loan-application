"""POST /applications/{id}/actions, one action type at a time: its allowed use and its own refusals.
(Shared refusals — stale, read_only, not_taken, hidden — are in test_workflow_refusals.py; the
pre-approval actions in test_case_pre_approval.py; complete_stage, reopen_stage and approve_offer's
allowed use in test_workflow_custom_flow.py.)"""

import pytest

from harness import config, db, mail, people
from harness.client import Api

from tests import _workflow_helpers as h

CUSTOMER = people.email("customer")
OFFICER = people.email("loan_officer")


@pytest.fixture
def staff(anon, signed_in):
    admin, officer, manager = signed_in("admin"), signed_in("loan_officer"), signed_in("sales_manager")
    case = h.new_case(anon, admin)
    return admin, officer, manager, case, case["application"]["id"]


def extra_staff(recorder, *, email, name, role="sales_manager", **columns) -> Api:
    """Another staff member, made in the database (with an approval band, say), signed in."""
    db.create_user(db.connect(), email=email, name=name, role=role, **columns)
    api = Api(recorder, email.split("@")[0])
    api.login(email)
    return api


# --- start_review ---------------------------------------------------------------


def test_start_review(staff):
    admin, officer, manager, case, cid = staff
    r = h.act(officer, cid, "start_review").json()
    assert r["application"]["assignedOfficer"] and r["application"]["stateAssignee"] is None
    r = h.act(officer, cid, "start_review", expect=409).json()
    assert r == {"code": "invalid_state", "message": "Only a newly submitted case can be started."}


def test_start_review_outside_the_officers_amount_range(staff):
    admin, officer, manager, case, cid = staff
    db.connect().execute("UPDATE users SET approval_max = 1000 WHERE email = %s", (OFFICER,))
    r = h.act(officer, cid, "start_review", expect=403).json()
    assert r == {"code": "outside_approval_range", "message": "Oscar Officer cannot be assigned applications outside K0 to K1,000."}


# --- transition and save_terms ----------------------------------------------------


def test_transition_waits_for_the_stage_work(staff):
    admin, officer, manager, case, cid = staff
    h.to_appraisal(officer, cid)
    r = h.act(officer, cid, "transition", actionId="appraised", expect=409).json()
    assert r == {"code": "terms_incomplete", "message": "Moving on waits for the loan terms."}
    h.act(officer, cid, "save_terms")
    r = h.act(officer, cid, "transition", actionId="appraised").json()
    assert r["application"]["state"] == "in_review"
    r = h.act(officer, cid, "transition", actionId="underwritten", expect=409).json()
    assert r["code"] == "underwriting_incomplete"
    assert r["message"] == ("Moving on waits for: verification of Latest three payslips, Bank statements (3 months), NRC copy, "
                            "TPIN certificate, Passport-sized photo.")
    r = h.act(officer, cid, "transition", actionId="appraised", expect=400).json()
    assert r == {"code": "invalid_input", "message": "Unknown action."}


def test_save_terms(staff):
    admin, officer, manager, case, cid = staff
    h.to_appraisal(officer, cid)
    r = h.act(officer, cid, "save_terms", expect=400, terms={"amount": 1, "tenure": 0, "annualRate": -5}).json()
    assert r["code"] == "invalid_terms" and r["message"] == "Check the loan terms." and r["errors"]
    terms = {"amount": 6000, "tenure": 12, "annualRate": 24, "calculation": "reducing", "frequency": "monthly", "effectiveDate": "2026-12-01",
             "interestType": "fixed", "charges": [{"name": "Facility fee", "type": "percent", "value": 2}]}
    r = h.act(officer, cid, "save_terms", terms=terms).json()
    saved = r["application"]["terms"]
    assert (saved["amount"], saved["tenure"], saved["calculation"], saved["savedByName"]) == (6000, 12, "reducing", "Oscar Officer")
    assert r["events"][0]["message"].startswith("Loan terms saved: K6,000 over 12 months, 24% a year (reducing balance)")
    h.act(officer, cid, "transition", actionId="appraised")
    r = h.act(officer, cid, "save_terms", expect=409).json()
    assert r == {"code": "invalid_state", "message": "The loan terms are set at the appraisal stage."}


# --- recommend and decide ------------------------------------------------------------


def test_recommend_needs_a_verdict_and_a_reason(staff):
    admin, officer, manager, case, cid = staff
    h.to_decision(officer, cid, case)
    r = h.act(officer, cid, "recommend", expect=400, rationale="Fine by me.").json()
    assert r == {"code": "invalid_input", "message": "Choose approve or decline."}
    r = h.act(officer, cid, "recommend", expect=400, verdict="approve", rationale="ok").json()
    assert r == {"code": "invalid_input", "message": "Explain the recommendation for the approver."}
    r = h.act(officer, cid, "recommend", verdict="decline", rationale="The bureau score is too low.").json()
    assert r["application"]["state"] == "pending_approval"
    assert r["events"][0]["message"] == "Recommended decline: The bureau score is too low."
    assert (r["appraisals"][0]["verdict"], r["appraisals"][0]["amount"]) == ("decline", None)


def test_decide_four_eyes_and_verdicts(staff):
    admin, officer, manager, case, cid = staff
    h.act(officer, cid, "decide", expect=409, verdict="approve", rationale="Agreed.", record=False)
    h.to_pending_approval(officer, cid, case)
    r = h.act(officer, cid, "decide", expect=403, verdict="approve", rationale="Agreed.").json()
    assert r == {"code": "four_eyes", "message": "A different person must decide a case you recommended."}
    r = h.act(manager, cid, "decide", expect=400, verdict="maybe", rationale="Agreed.").json()
    assert r == {"code": "invalid_input", "message": "Choose approve, decline or send back."}
    r = h.act(manager, cid, "decide", expect=400, verdict="return").json()
    assert r == {"code": "invalid_input", "message": "Say why the case is being sent back."}
    # Sent back to Underwriting.
    r = h.act(manager, cid, "decide", verdict="return", rationale="Check the employer letter.").json()
    assert (r["application"]["state"], r["application"]["status"]) == ("in_review", "in_review")
    event = r["events"][0]
    assert (event["type"], event["message"]) == ("decision", "Sent back for more work: Check the employer letter.")
    r = h.act(manager, cid, "decide", expect=409, verdict="approve", rationale="Agreed.").json()
    assert r == {"code": "invalid_state", "message": "This case is not waiting for a decision."}


def test_decide_within_the_approvers_band(recorder, staff):
    admin, officer, manager, case, cid = staff
    h.to_pending_approval(officer, cid, case)
    small = extra_staff(recorder, email="small@parity.test", name="Sipho Small", approval_max=1000)
    r = h.act(small, cid, "decide", expect=403, verdict="approve", rationale="Agreed.").json()
    assert r == {"code": "over_limit", "message": "Approvals above K1,000 are outside your limit."}
    big = extra_staff(recorder, email="big@parity.test", name="Bwalya Big", approval_min=10000)
    r = h.act(big, cid, "decide", expect=403, verdict="approve", rationale="Agreed.").json()
    assert r == {"code": "under_limit", "message": "You can only approve amounts of K10,000 or more."}
    # A decline has no band.
    r = h.act(small, cid, "decide", verdict="decline", rationale="Too much existing debt.").json()
    assert r["application"]["state"] == "declined"


# --- conditions and mark_disbursed ------------------------------------------------------


def test_conditions_hold_the_payout(anon, signed_in, staff):
    admin, officer, manager, case, cid = staff
    customer = signed_in("customer")
    h.to_pending_approval(officer, cid, case)
    h.setup_act(manager, cid, "decide", verdict="approve", rationale="Agreed.", conditions="Signed payroll deduction form\nCopy of the employment contract")
    h.settled_case(manager, cid, h.offer_ready)
    r = h.act(officer, cid, "mark_disbursed", expect=409).json()
    assert r == {"code": "invalid_state", "message": "The customer must accept the offer before it is paid out."}
    customer.post(f"/api/v1/me/applications/{cid}/accept", json={"agreed": True, "signature": h.SIGNATURE}, record=False, expect=200)
    settled = h.settled_case(officer, cid, h.accepted_ready)
    conditions = settled["application"]["checks"]["conditions"]
    assert [c["text"] for c in conditions] == ["Signed payroll deduction form", "Copy of the employment contract"]
    assert settled["application"]["checks"]["lmsWaitsForConditions"] is True
    assert "Booking in the LMS waits for the offer’s conditions: Signed payroll deduction form; Copy of the employment contract" in h.messages(settled)

    r = h.act(officer, cid, "mark_disbursed", expect=409).json()
    assert r == {"code": "conditions_open",
                 "message": "Tick off the offer’s conditions first: Signed payroll deduction form; Copy of the employment contract."}
    first, second = (c["id"] for c in conditions)
    officer.post(h.case_path(cid, "/conditions/no-such-condition"), json={"met": True}, expect=404)
    r = officer.post(h.case_path(cid, f"/conditions/{first}"), json={"met": True, "note": "Seen the original."}, expect=200,
                     mask=h.CASE_MASK).json()
    assert r["events"][0]["message"] == "Condition met: Signed payroll deduction form (Seen the original.)"
    r = officer.post(h.case_path(cid, f"/conditions/{first}"), json={"met": False}, expect=200, mask=h.CASE_MASK).json()
    assert r["events"][0]["message"] == "Condition reopened: Signed payroll deduction form"
    officer.post(h.case_path(cid, f"/conditions/{first}"), json={}, expect=200, record=False)
    r = officer.post(h.case_path(cid, f"/conditions/{second}"), json={"met": True}, expect=200, mask=h.CASE_MASK).json()
    assert h.messages(r)[:2] == ["Every condition is met: booking the loan in the LMS", "Condition met: Copy of the employment contract"]
    assert r["application"]["checks"]["lmsWaitsForConditions"] is False
    r = h.act(officer, cid, "mark_disbursed", note="Paid by EFT.").json()
    assert r["application"]["state"] == "paid_out" and r["events"][0]["message"] == "Paid out (Paid by EFT.)"
    assert h.audit_actions(admin, cid)[-5:] == [
        "application.condition_met", "application.condition_reopened", "application.condition_met",
        "application.condition_met", "application.mark_disbursed",
    ]
    # On a closed case nobody holds it any more.
    officer.post(h.case_path(cid, f"/conditions/{first}"), json={"met": False}, expect=403)


# --- assign and take ---------------------------------------------------------------


def test_assign(recorder, staff):
    admin, officer, manager, case, cid = staff
    ref = case["application"]["reference"]
    r = h.act(manager, cid, "assign", expect=400, officerId="00000000-0000-4000-8000-000000000000").json()
    assert r == {"code": "invalid_officer", "message": "Choose an active member of staff."}
    legal_id = db.connect().execute("SELECT id FROM users WHERE email = 'legal@parity.test'").fetchone()[0]
    r = h.act(manager, cid, "assign", expect=400, officerId=str(legal_id)).json()
    assert r == {"code": "invalid_officer",
                 "message": "Lungu Legal can’t act on “Pre-screening” for this case. Choose someone who works on this stage."}
    capped = extra_staff(recorder, email="capped@parity.test", name="Chanda Capped", role="loan_officer", approval_max=1000)
    capped_id = capped.get("/api/v1/auth/me", record=False, expect=200).json()["user"]["id"]
    r = h.act(manager, cid, "assign", expect=403, officerId=capped_id).json()
    assert r == {"code": "outside_approval_range", "message": "Chanda Capped cannot be assigned applications outside K0 to K1,000."}
    officer_id = officer.get("/api/v1/auth/me", record=False, expect=200).json()["user"]["id"]
    manager_id = manager.get("/api/v1/auth/me", record=False, expect=200).json()["user"]["id"]
    # Handing a case to someone else is a manager's (cases.assign).
    r = h.act(officer, cid, "assign", expect=403, officerId=manager_id).json()
    assert r == {"code": "forbidden", "message": "Your role can’t do this on a case."}
    r = h.act(manager, cid, "assign", officerId=officer_id).json()
    assert (r["application"]["assignedOfficer"], r["application"]["stateAssignee"]) == (officer_id, officer_id)
    assert r["events"][0]["message"] == "Assigned to Oscar Officer"
    assert h.subjects_to(OFFICER) == [f"{ref} was assigned to you"]
    officer.get("/api/v1/notifications", expect=200)
    # Taking it back themselves.
    r = h.act(manager, cid, "assign").json()
    assert r["events"][0]["message"] == "Mapalo Manager took the case"
    assert h.audit_actions(admin, cid)[-2:] == ["application.assign", "application.assign"]


@pytest.mark.skipif(config.TARGET != "node", reason="Django emails staff before it answers the submit")
def test_new_case_waits_for_the_staff_emails(anon, signed_in):
    """Setup check for new_case (test_assign once found a stray "New application" email): Node
    emails staff about a new case after its response and after the credit report, so a settled
    case doesn't mean they went out. Holding the notifications table makes them late on purpose."""
    admin = signed_in("admin")
    blocker = db.connect()
    blocker.execute("BEGIN")
    blocker.execute("LOCK TABLE notifications IN SHARE MODE")
    try:
        created = h.submit(anon)
        h.settled_case(admin, created["id"], lambda c: bool(c["crbReports"]))
        assert mail.messages_to(OFFICER, wait=0) == []
        # Settled, but the emails can't have gone out: new_case must not go on (and clear) yet.
        with pytest.raises(AssertionError, match="not emailed"):
            h.staff_emails_sent(admin, created["id"], timeout=1.0)
    finally:
        blocker.execute("COMMIT")
        blocker.close()
    h.staff_emails_sent(admin, created["id"])
    # Already delivered, so the mail.clear() that follows in new_case can't miss it.
    assert [m["Subject"] for m in mail.messages_to(OFFICER, wait=0)] == [f"New application {created['reference']}"]


def test_assign_and_take_on_a_closed_case(staff):
    admin, officer, manager, case, cid = staff
    h.setup_act(admin, cid, "withdraw", reason="The customer asked us to stop.")
    r = h.act(admin, cid, "assign", expect=409).json()
    assert r == {"code": "invalid_state", "message": "This case is closed."}
    h.act(admin, cid, "take", expect=409)
    # Staff who never worked on it don't see a closed case at all.
    h.act(officer, cid, "assign", expect=404)


def test_take(signed_in, staff):
    admin, officer, manager, case, cid = staff
    r = h.act(officer, cid, "take").json()
    assert r["events"][0]["message"] == "Oscar Officer took the case (Pre-screening)"
    assert r["application"]["stateAssignee"] == r["application"]["assignedOfficer"]
    r = h.act(manager, cid, "take", expect=409).json()
    assert r == {"code": "taken", "message": "Someone else has taken this case here."}
    # A legal officer takes the legal checks, leaving the case with its holder.
    h.setup_act(officer, cid, "start_review")
    h.setup_act(officer, cid, "save_terms")
    h.setup_act(officer, cid, "transition", actionId="appraised")
    legal = signed_in("legal_officer")
    r = h.act(legal, cid, "take").json()
    assert r["events"][0]["message"] == "Lungu Legal took the legal checks (Underwriting)"
    assert r["application"]["checks"]["legalHolder"]["state"] == "in_review"
    assert r["application"]["assignedOfficerName"] == "Oscar Officer"
    h.act(legal, cid, "take")


# --- note and check -------------------------------------------------------------------


def test_note(signed_in, staff):
    admin, officer, manager, case, cid = staff
    r = h.act(officer, cid, "note", expect=400, message="hi").json()
    assert r == {"code": "invalid_input", "message": "Write the note."}
    h.act(signed_in("rm"), cid, "note", expect=404, message="Called the applicant.")
    r = h.act(officer, cid, "note", message="Called the applicant about the payslips.").json()
    event = r["events"][0]
    assert (event["type"], event["message"], event["visibleToCustomer"], event["actorLabel"]) == (
        "note", "Called the applicant about the payslips.", False, "Oscar Officer")
    # Still open on a closed case.
    h.setup_act(admin, cid, "withdraw", reason="The customer asked us to stop.")
    h.act(officer, cid, "note", message="The customer may apply again in March.")


def test_check(staff):
    admin, officer, manager, case, cid = staff
    h.to_appraisal(officer, cid)
    r = h.act(officer, cid, "check", expect=400, check="horoscope", done=True).json()
    assert r == {"code": "invalid_input", "message": "Unknown check."}
    r = h.act(officer, cid, "check", check="identity", done=True, note="Seen in branch.").json()
    entry = r["application"]["checks"]["identity"]
    assert (entry["done"], entry["note"], entry["by"]) == (True, "Seen in branch.", "Oscar Officer")
    assert r["events"][0]["message"] == "Identity verified: done (Seen in branch.)"
    r = h.act(officer, cid, "check", check="identity", done=False).json()
    assert r["events"][0]["message"] == "Identity verified: reopened"
    h.setup_act(officer, cid, "save_terms")
    h.setup_act(officer, cid, "transition", actionId="appraised")
    h.verify_documents(officer, cid, case)
    h.setup_act(officer, cid, "transition", actionId="underwritten")
    h.setup_act(officer, cid, "recommend", verdict="approve", rationale="Affordable and well documented.")
    r = h.act(officer, cid, "check", expect=409, check="crb", done=True).json()
    assert r == {"code": "invalid_state", "message": "The checklist is locked once a recommendation is made."}


# --- request_info and cancel_request -------------------------------------------------------


def test_request_info_and_cancel_it(staff):
    admin, officer, manager, case, cid = staff
    ref = case["application"]["reference"]
    h.to_appraisal(officer, cid)
    r = h.act(officer, cid, "cancel_request", expect=409).json()
    assert r == {"code": "invalid_state", "message": "Nothing is waiting on the applicant."}
    r = h.act(officer, cid, "request_info", expect=400, message="hi").json()
    assert r == {"code": "invalid_input", "message": "Say what the applicant needs to send or explain."}
    r = h.act(officer, cid, "request_info", documents=["payslips", "notASlot"]).json()
    app = r["application"]
    assert app["status"] == "info_requested" and app["state"] == "appraisal"
    assert app["infoRequest"]["message"] == "Please send a new copy of: Latest three payslips."
    assert app["infoRequest"]["documents"] == [{"slot": "payslips", "label": "Latest three payslips"}]
    assert (r["events"][0]["fromStatus"], r["events"][0]["toStatus"]) == ("in_review", "info_requested")
    assert h.subjects_to(CUSTOMER) == [f"We need something from you — application {ref}"]
    r = h.act(officer, cid, "request_info", expect=409, message="And your bank statements please.").json()
    assert r == {"code": "invalid_state", "message": "Information can only be requested while a case is being reviewed."}
    r = h.act(officer, cid, "transition", actionId="appraised", expect=409).json()
    assert r == {"code": "invalid_state", "message": "This case is waiting on the applicant. Cancel the request, or wait for their reply."}
    mail.clear()
    r = h.act(officer, cid, "cancel_request", reason="Found it in the file.").json()
    assert (r["application"]["status"], r["application"]["infoRequest"]) == ("in_review", None)
    event = r["events"][0]
    assert event["message"] == "Request to the applicant withdrawn: Found it in the file."
    assert event["detail"] == {"customerMessage": "We no longer need anything from you for now."}
    assert mail.messages_to(CUSTOMER, wait=1) == []


# --- withdraw (by staff) ------------------------------------------------------------------


def test_withdraw_for_the_customer(staff):
    admin, officer, manager, case, cid = staff
    h.to_appraisal(officer, cid)
    r = h.act(officer, cid, "withdraw", expect=400, reason="no").json()
    assert r == {"code": "invalid_input", "message": "Note why the customer is withdrawing."}
    r = h.act(officer, cid, "withdraw", reason="Found a cheaper loan elsewhere.").json()
    app = r["application"]
    assert (app["state"], app["status"], app["closedReason"]) == ("withdrawn", "withdrawn", "Found a cheaper loan elsewhere.")
    event = r["events"][0]
    assert event["message"] == "Withdrawn at the customer’s request: Found a cheaper loan elsewhere."
    assert event["detail"]["customerMessage"] == "The application was withdrawn at your request."
    assert mail.messages_to(CUSTOMER, wait=1) == []
    r = h.act(admin, cid, "withdraw", expect=409, reason="Asked again.").json()
    assert r == {"code": "invalid_state", "message": "This application can no longer be withdrawn."}


# --- record_acceptance (in person) ---------------------------------------------------------


def _offer_code(api) -> str:
    api.post("/api/otp/request", json={"email": CUSTOMER, "purpose": "offer"}, record=False, check_contract=False, expect=200)
    return mail.latest_code(CUSTOMER)


def test_record_acceptance_in_person(staff):
    admin, officer, manager, case, cid = staff
    h.to_offer(officer, manager, cid, case)
    r = h.act(officer, cid, "record_acceptance", expect=400).json()
    assert r == {"code": "invalid_input", "message": "Enter the code the customer received by email."}
    r = h.act(officer, cid, "record_acceptance", expect=400, code="000000", signature=h.SIGNATURE).json()
    assert r["code"] == "invalid_code"
    code = _offer_code(officer)
    r = h.act(officer, cid, "record_acceptance", expect=400, code=code, signature={"name": "Chipo Customer"}).json()
    assert r == {"code": "signature_required", "message": "Sign in the box first."}
    r = h.act(officer, cid, "record_acceptance", expect=400, code=code, signature={"name": "Ch", "image": h.SIGNATURE["image"]}).json()
    assert r == {"code": "signature_required", "message": "Type your full name as your signature."}
    r = h.act(officer, cid, "record_acceptance", expect=400, code=code,
              signature={"name": "Chipo Customer", "image": "data:image/png;base64,SGVsbG8="}).json()
    assert r == {"code": "invalid_signature", "message": "That signature could not be read. Clear it and sign again."}
    r = h.act(officer, cid, "record_acceptance", code=code, signature={**h.SIGNATURE, "method": "typed"}, mask=h.CASE_MASK + (
        "events", "documents", "stageDocuments")).json()
    assert (r["application"]["state"], r["application"]["status"]) == ("accepted", "accepted")
    [signature] = r["signatures"]
    assert (signature["sealValid"], signature["method"], signature["codeVerified"]) == (True, "typed", True)
    assert signature["capturedBy"] == r["application"]["assignedOfficer"]
    # No consent row for an in-person acceptance (only the customer's own and approve_offer write one).
    assert [c["type"] for c in r["consents"] if c["type"] == "offer"] == []
    settled = h.settled_case(officer, cid, h.accepted_ready)
    assert "Offer accepted and signed by Chipo Customer, in person with Oscar Officer" in h.messages(settled)
    # The code is used up.
    r = h.act(officer, cid, "record_acceptance", expect=400, code=code).json()
    assert r["code"] == "invalid_code"


def test_record_acceptance_needs_an_offer(staff):
    admin, officer, manager, case, cid = staff
    h.to_appraisal(officer, cid)
    code = _offer_code(officer)
    r = h.act(officer, cid, "record_acceptance", expect=409, code=code, signature=h.SIGNATURE).json()
    assert r == {"code": "invalid_state", "message": "There is no offer waiting to be accepted."}


def test_record_acceptance_of_an_expired_offer(staff):
    admin, officer, manager, case, cid = staff
    h.to_offer(officer, manager, cid, case)
    db.connect().execute("UPDATE applications SET offer_expires_at = now() - interval '1 day' WHERE id = %s", (cid,))
    code = _offer_code(officer)
    r = h.act(officer, cid, "record_acceptance", expect=409, code=code, signature=h.SIGNATURE).json()
    assert r == {"code": "offer_expired", "message": "This offer has expired."}


# --- approve_offer on the default workflow -------------------------------------------------


def test_approve_offer_is_for_stages_without_the_offer_letter(staff):
    admin, officer, manager, case, cid = staff
    h.to_appraisal(officer, cid)
    r = h.act(officer, cid, "approve_offer", expect=409).json()
    assert r == {"code": "invalid_state", "message": "There is no offer waiting here."}


def test_approve_offer_refused_where_the_customer_accepts(staff):
    admin, officer, manager, case, cid = staff
    h.to_offer(officer, manager, cid, case)
    r = h.act(officer, cid, "approve_offer", expect=409).json()
    assert r == {"code": "invalid_state",
                 "message": "This stage sends the offer letter: the customer accepts it (or record their acceptance)."}
