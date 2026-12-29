"""Approving a loan that settles others and paying it out: creditors first, then the top-up
(applications/obligations.py, settlements.py and the points where the workflow waits for them)."""
import uuid
from decimal import Decimal

import pytest

from applications import lms_sync, obligation_routes, operations, own_loans
from staff.db import execute, fetch_all, fetch_one
from workflow import action_routes
from .buyout_case import FLAGGED, audits_of, blobs, bureau_account, day, declared, external, file_report, office, row_of, rows_of, set_policy, submit, told  # noqa: F401

pytestmark = pytest.mark.django_db


def refused(answer, status, code):
    assert (answer.status_code, answer.json().get("code")) == (status, code), answer.content
    return answer.json()["message"]


def ok(answer):
    assert answer.status_code == 200, answer.content
    return answer.json()


def stages(case):
    return {entry["stage"]: entry["done"] for entry in case.view()["lifecycle"]["stages"]}


@pytest.fixture
def top_up(office):  # noqa: F811
    """K100,000 settling K65,000: the brief's own example, accepted and ready to be paid out."""
    return office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified().accepted()


@pytest.fixture
def buyout(office):  # noqa: F811
    return office.external().verified().accepted()


# --- approval --------------------------------------------------------------


def test_approval_waits_for_every_settlement_to_be_verified(office):  # noqa: F811
    case = office.external(external(settlement=40000), external("Copperbelt Credit", "CC-77001", 25000, 500), commitments="3500")
    ok(case.verify(0))
    case.to_approval()
    said = refused(case.approve(), 409, "obligations_open")
    assert "Copperbelt Credit" in said and "Zambezi" not in said
    assert case.row["status"] == "pending_approval" and rows_of("affordability_assessments", case.id)[-1]["stage"] == "submission"
    # The case page says why, before anyone tries.
    action = next(entry for entry in ok(office.approver.read(case.path()))["workflow"]["actions"] if entry["id"] == "approve")
    assert "Copperbelt Credit" in action["blocked"]
    ok(case.verify(1))
    ok(case.approve())
    assert case.row["status"] == "approved"


def test_an_approval_pays_nobody_and_settles_nothing(office):  # noqa: F811
    email = "held@unit.test"
    loan = office.own_loan(email)
    case = office.file({"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}, email=email, amount=20000, files={})
    figures = {"settlementAmount": 19950, "balance": 18500, "monthlyRepayment": 1764.58}
    ok(office.officer.send("/applications/%s/actions" % case.id, {"action": "transition", "actionId": "start_review", "version": case.row["version"]}))
    ok(office.officer.send(case.path(f"/buyouts/{case.buyouts[0]['id']}/figures"), {**figures, "reference": "LN-1"}, method="put"))
    ok(case.verify(**figures))
    case.accepted()
    assert (case.buyouts[0]["status"], case.payments) == ("active", []) and row_of(loan["id"]) == loan
    assert stages(case) == {"APPLICATION_SUBMITTED": True, "BUYOUT_INFORMATION_VERIFIED": True, "CREDIT_ASSESSMENT_COMPLETED": True, "APPROVED": True, "SETTLEMENT_INITIATED": False, "SETTLEMENT_CONFIRMED": False, "EXISTING_FACILITY_UPDATED": False}


def test_the_amount_approved_must_fit_what_it_settles(office):  # noqa: F811
    case = office.external().verified().to_approval()
    refused(case.approve(amount=60000), 409, "settlement_shortfall")
    refused(case.approve(amount=70000), 409, "settlement_surplus")  # the rest would be cash nobody asked for
    ok(case.approve(amount=65100))  # within the K100 the policy lets a buyout leave over
    set_policy(buyouts={"maximumTopUp": 20000})
    other = office.external(external("Other Bank", "OB-12345"), purpose="BUYOUT_WITH_TOPUP", amount=90000, income="40000").verified().to_approval()
    refused(other.approve(), 409, "top_up_limit")
    ok(other.approve(amount=85000))


def test_approval_works_affordability_out_again_with_what_is_still_owed(office):  # noqa: F811
    # Provisional treatment let it be submitted: the K4,200 being settled isn't counted once it is verified.
    set_policy(affordability={"provisionalTreatment": "after_verification"})
    case = office.external(external(repayment=4200), income="16000", commitments="4200").verified().to_approval()
    set_policy()  # the credit department changes its mind: nothing comes off before it is settled
    assert ok(office.officer.read(case.path("/affordability")))["affordability"]["passes"] is True  # not for a case already filed
    case.under_current_rules()
    assert "affordable" in refused(case.approve(), 409, "not_affordable")
    preview = ok(office.officer.read(case.path("/affordability")))
    assert preview["affordability"]["passes"] is False and preview["affordability"]["commitments"]["remaining"] == 4200
    set_policy(affordability={"provisionalTreatment": "after_verification"})
    case.under_current_rules()
    shown = ok(office.officer.read(case.path("/affordability")))["affordability"]
    assert shown["passes"] is True and shown["conditional"] is True  # only because what is still owed was taken off
    assert {name: view["commitments"] for name, view in shown["views"].items()} == {"current": 4200, "projected": 0, "verified": 0, "actual": 4200}
    ok(case.approve())
    kept = rows_of("affordability_assessments", case.id)[-1]
    assert (kept["stage"], kept["passes"], str(kept["assessed_by"])) == ("approval", True, office.approver.id)
    assert kept["result"]["commitments"] == {"stated": 4200, "bureau": None, "counted": 4200, "removed": 4200, "remaining": 0} and kept["result"]["loans"][0]["treatment"] == "provisional"
    assert kept["result"]["split"]["settlements"] == 65000


def test_an_unverified_loan_is_never_taken_off_the_commitments(office):  # noqa: F811
    set_policy(affordability={"provisionalTreatment": "after_verification"})
    case = office.external()
    assert case.view()["affordability"]["loans"][0]["treatment"] == "counted"
    case.verified()
    assert case.view()["affordability"]["loans"][0]["treatment"] == "provisional"


def test_the_preview_approval_and_case_page_agree(office):  # noqa: F811
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified()
    preview, page = ok(office.officer.read(case.path("/affordability"))), case.view()
    assert preview["affordability"] == page["affordability"] and preview["split"] == page["split"]
    assert (preview["split"]["settlements"], preview["split"]["additionalFunds"]) == (65000, 35000)
    ok(case.to_approval().approve())
    kept = rows_of("affordability_assessments", case.id)[-1]["result"]
    assert {key: kept[key] for key in page["affordability"]} == page["affordability"]
    tried = ok(office.officer.read(case.path("/affordability?amount=80000&tenure=12")))
    assert (tried["split"]["additionalFunds"], tried["affordability"]["tenure"]) == (15000, 12)
    for query in ("amount=-1", "amount=ten", "tenure=1.5", "tenure=0", "tenure=601"):
        assert office.officer.read(case.path(f"/affordability?{query}")).status_code == 400


def test_the_bureaus_commitments_can_be_made_to_count(office):  # noqa: F811
    set_policy(affordability={"commitmentsFrom": "higher_of_stated_and_bureau"}, nonPerforming=FLAGGED)
    case = office.external(income="25000").verified()
    file_report(case.id, [bureau_account("CURRENT", 50000, "201XXXX111", scheduledPaymentAmount=9500.0)])
    result = case.view()["affordability"]
    assert (result["commitments"]["bureau"], result["commitments"]["counted"], result["passes"]) == (9500, 9500, False)
    refused(case.to_approval().approve(), 409, "not_affordable")


def test_charges_agreed_in_the_terms_come_out_of_the_additional_funds(office):  # noqa: F811
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified().taken()
    terms = {"amount": 100000, "tenure": 24, "frequency": "monthly", "annualRate": 2.5, "interestType": "fixed", "calculation": "flat", "effectiveDate": day(), "charges": [{"name": "Facility fee", "type": "fixed", "value": 175}, {"name": "Insurance", "type": "percent", "value": 1.5}]}
    ok(case.act(office.officer, "save_terms", terms=terms))
    split = case.view()["split"]
    assert split["deductions"] == [{"name": "Facility fee", "amount": 175}, {"name": "Insurance", "amount": 1500}]
    assert (split["deductionsTotal"], split["additionalFunds"]) == (1675, 33325)  # 100,000 - 65,000 - 1,675


def test_a_loan_that_is_right_once_its_terms_are_saved_isnt_called_too_large(office):  # noqa: F811
    case = office.external(external(settlement=5000, repayment=300), amount=5175, tenure=6, income="40000").verified()
    split = case.view()["split"]
    assert (split["deductionsTotal"], split["additionalFunds"], split["usualCharges"], split["problem"]["code"]) == (0, 175, 175, "terms_needed")  # K175 is the product's facility fee
    mine = ok(case.applicant.read(f"/me/applications/{case.id}/obligations"))["split"]
    assert (mine["youReceive"], mine["usualCharges"]) == (175, 175)
    late = office.external(external(account="AC-5175", settlement=5000, repayment=300), amount=5175, tenure=6, income="40000").verified().to_approval()
    assert "send the case back" in refused(late.approve(), 409, "terms_needed")
    case.taken()
    terms = {"amount": 5175, "tenure": 6, "frequency": "monthly", "annualRate": 2.5, "interestType": "fixed", "calculation": "flat", "effectiveDate": day(), "charges": [{"name": "Facility fee", "type": "fixed", "value": 175}]}
    ok(case.act(office.officer, "save_terms", terms=terms))
    split = case.view()["split"]
    assert (split["additionalFunds"], split["usualCharges"], split["problem"]) == (0, None, None)
    # A loan that is too large whatever it is charged is still called that.
    ok(case.act(office.officer, "save_terms", terms={**terms, "charges": []}))
    assert case.view()["split"]["problem"]["code"] == "settlement_surplus"


def test_a_report_seen_for_the_first_time_at_approval_still_holds_it(office, told):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).to_approval()
    file_report(case.id, [bureau_account()])  # pulled before the feature was switched on, or by Node
    refused(case.approve(), 409, "obligations_open")
    # The refusal keeps the account it found, so a letter can be sent for it, and the applicant is told once.
    [account] = case.accounts
    refused(case.approve(), 409, "obligations_open")
    assert case.needs() == ["letter_missing"] and [message["headline"] for task, _, message in told if task == "customer_update"] == ["Your credit report needs a clearance letter"]
    ok(case.applicant.upload(f"/me/applications/{case.id}/non-performing-accounts/{account['id']}/letters", referenceNo="KF/1", issuedOn=day(-3), clearedOn=day(-4), institution="Kafue Finance"))
    refused(case.approve(), 409, "obligations_open")  # sent is not verified
    ok(case.judge_letter())
    ok(case.approve())


def test_the_policy_can_flag_accounts_without_holding_normal_loans(office):  # noqa: F811
    set_policy(nonPerforming=FLAGGED)
    case = office.file(None, amount=5000, tenure=6).to_approval()
    file_report(case.id, [bureau_account()])
    ok(case.approve())
    assert len(case.accounts) == 1 and case.view()["requirements"][0]["blocksApproval"] is False
    # An application made to clear an account is held all the same.
    clearance = office.clearance(amount=5000, tenure=6).to_approval()
    refused(clearance.approve(), 409, "obligations_open")


def test_a_clearance_application_waits_for_the_credit_report_itself(office, monkeypatch):  # noqa: F811
    case = office.clearance(amount=5000, tenure=6)
    ok(case.judge_letter())
    monkeypatch.setattr("applications.obligations.get_crb", lambda: object())  # a bureau is connected
    assert case.needs() == ["bureau_report_missing"]
    refused(case.to_approval().approve(), 409, "obligations_open")
    file_report(case.id, [bureau_account()])
    ok(case.approve())
    assert case.accounts[0]["classification"] == "WRITTEN OFF"


def test_whoever_verified_something_on_the_case_cant_approve_it(office):  # noqa: F811
    case = office.external()
    ok(case.verify(person=office.admin))
    case.to_approval()
    refused(case.approve(office.admin), 403, "four_eyes")
    ok(case.approve())


def test_the_approval_tells_the_applicant_what_the_loan_settles(office, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(action_routes, "enqueue", lambda task, *args: sent.append((task.name.rsplit(".", 1)[-1], args)))
    case = office.external().verified().to_approval()
    ok(case.approve())
    [message] = [args[1]["body"] for name, args in sent if name == "customer_update"]
    assert "settles Zambezi Bank (ZB-100200): we pay that directly" in message
    plain = office.file(None, amount=5000, tenure=6).to_approval()
    sent.clear()
    ok(plain.approve())
    assert "settles" not in [args[1]["body"] for name, args in sent if name == "customer_update"][0]


# --- payments --------------------------------------------------------------


def test_nothing_is_paid_before_the_offer_is_accepted(office):  # noqa: F811
    case = office.external()
    refused(case.pay(person=office.admin), 409, "invalid_state")
    ok(case.verified().to_approval().approve())
    refused(case.pay(person=office.admin), 409, "invalid_state")
    assert case.payments == []


def test_a_settlement_is_started_proved_confirmed_by_another_and_then_reconciled(office, buyout, told):  # noqa: F811
    case = buyout
    started = ok(case.pay())
    payment = started["payment"]
    assert (payment["amount"], payment["beneficiary"], payment["beneficiaryAccount"], payment["status"], started["duplicate"]) == (65000, "Zambezi Bank", "ZB-100200", "initiated", False)
    refused(case.move(office.payer, "pay_out"), 409, "settlement_incomplete")
    refused(case.confirm(payment["id"]), 409, "proof_missing")
    case.prove(payment["id"], "payment_proof")
    refused(case.confirm(payment["id"]), 409, "confirmation_missing")  # our own proof isn't the creditor's word
    case.prove(payment["id"], "settlement_confirmation")
    refused(case.confirm(payment["id"], confirmationReference=""), 409, "confirmation_missing")
    refused(case.confirm(payment["id"], person=office.payer), 403, "four_eyes")
    refused(case.close(), 409, "settlement_incomplete")
    ok(case.confirm(payment["id"]))
    [row] = case.payments
    assert (row["status"], row["confirmed_amount"], row["payment_reference"], row["payment_date"].isoformat(), row["confirmation_reference"], str(row["initiated_by"]), str(row["confirmed_by"])) == (
        "confirmed", Decimal("65000.00"), f"BANK-{payment['id']}", day(), "ZB-CLEAR-1", office.payer.id, office.checker.id)
    # Paid, but the old loan stays open until somebody has reconciled it.
    assert case.buyouts[0]["status"] == "active" and stages(case)["SETTLEMENT_CONFIRMED"] and not stages(case)["EXISTING_FACILITY_UPDATED"]
    assert case.view()["affordability"]["commitments"]["remaining"] == 0
    refused(case.close(person=office.payer), 403, "four_eyes")
    refused(case.close(reference=""), 400, "reference_required")
    ok(case.close())
    [closed] = case.buyouts
    assert (closed["status"], closed["closing_reference"], str(closed["closed_by"])) == ("settled", "GL-2026-118", office.checker.id) and all(stages(case).values())
    refused(case.close(), 409, "invalid_state")
    ok(case.move(office.payer, "pay_out", reference="BANK-778"))
    assert case.row["status"] == "disbursed"
    actions = [audit["action"].split(".")[1] for audit in audits_of(case.id) if "settle" in audit["action"]]
    assert actions == ["settlement_verification", "settlement_started", "settlement_evidence_added", "settlement_evidence_added", "settlement_confirmed", "facility_settled"]
    assert [message["headline"] for task, _, message in told if task == "customer_update"][-2:] == ["We are settling your loan", "Your loan has been settled"]


def test_our_own_loan_closes_only_once_the_lms_shows_nothing_owing(office, monkeypatch):  # noqa: F811
    email = "internal@unit.test"
    loan = office.own_loan(email)
    case = office.file({"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}, email=email, amount=20000, files={})
    execute("UPDATE loan_buyouts SET recorded=%s::jsonb", ['{"balance": 19900, "settlement": 19950, "repayment": 1764.58, "source": "officer", "reference": "LN-1"}'])
    ok(case.verify(settlementAmount=19950, balance=19900, monthlyRepayment=1764.58))
    case.accepted()
    payment = case.started()
    case.prove(payment, "payment_proof")
    ok(case.confirm(payment, confirmationReference=None))  # ours, so there is no outside creditor to confirm it
    set_policy(lms={"balanceMethod": "/balance"})
    owed = {"outstanding_balance": 19900, "settlement_amount": 19950, "monthly_repayment": 1764.58}
    monkeypatch.setattr(own_loans, "get_lms", lambda: type("Lms", (), {"request": lambda self, path, params=None: {"message": dict(owed)}})())
    refused(case.close(), 409, "still_owing")
    owed.update(outstanding_balance=0, settlement_amount=0, monthly_repayment=0)
    ok(case.close())
    events = fetch_all("SELECT message, detail FROM application_events WHERE application_id=%s", [loan["id"]])
    assert events == [{"message": f"Loan settled by {case.row['reference']} (GL-2026-118)", "detail": {"settledBy": case.id}}]
    assert row_of(loan["id"])["status"] == "disbursed"  # its own record isn't rewritten
    # Settled, it can't be settled again.
    again = submit(email, {"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}, amount=20000, files={})
    refused(again, 400, "loan_not_found")


def test_the_top_up_waits_for_every_creditor_and_is_recorded_apart(office, top_up, told):  # noqa: F811
    case = top_up
    refused(case.pay("top_up"), 409, "settlement_incomplete")
    assert "Zambezi Bank" in refused(case.move(office.payer, "pay_out"), 409, "settlement_incomplete")
    case.settle()
    assert "top-up" in refused(case.move(office.payer, "pay_out"), 409, "settlement_incomplete")
    payment = case.started("top_up")
    row = row_of(payment, "loan_settlements")
    assert (row["component"], row["buyout_id"], row["amount"], row["beneficiary"]) == ("top_up", None, Decimal("35000.00"), "Thandiwe Banda")
    refused(case.pay("top_up"), 409, "already_paid")
    case.prove(payment, "payment_proof")
    refused(case.confirm(payment, confirmedAmount=34000), 409, "partial_top_up")
    ok(case.confirm(payment))
    assert [(entry["component"], entry["confirmed_amount"]) for entry in case.payments] == [("settlement", Decimal("65000.00")), ("top_up", Decimal("35000.00"))]
    assert stages(case)["TOP_UP_DISBURSED"] and "K35,000" in told[-2][2]["body"]
    mine = ok(case.applicant.read(f"/me/applications/{case.id}/obligations"))
    assert mine["topUp"] == {"amount": 35000, "paidOn": day()} and mine["loans"][0]["payment"] == "paid"
    ok(case.move(office.payer, "pay_out", reference="BANK-9"))
    assert [audit["action"] for audit in audits_of(case.id, "top_up_paid")] == ["application.top_up_paid"]


def test_the_amounts_are_worked_out_here_whatever_is_sent(office, top_up):  # noqa: F811
    case = top_up
    payment = ok(case.pay(amount=1, beneficiary="Me", component="settlement"))["payment"]
    assert (payment["amount"], payment["beneficiary"]) == (65000, "Zambezi Bank")
    case.prove(payment["id"])
    refused(case.confirm(payment["id"], confirmedAmount=65000.01), 400, "invalid_amount")
    refused(case.confirm(payment["id"], paymentDate=day(1)), 400, "invalid_date")
    refused(case.confirm(payment["id"], paymentReference=""), 400, "reference_required")
    ok(case.confirm(payment["id"]))


def test_the_same_request_twice_is_one_payment(office, buyout):  # noqa: F811
    case, key = buyout, uuid.uuid4().hex
    first, again = ok(case.pay(key=key)), ok(case.pay(key=key))
    assert (first["duplicate"], again["duplicate"]) == (False, True) and first["payment"]["id"] == again["payment"]["id"]
    refused(case.pay(), 409, "in_progress")  # another key is another payment
    refused(case.pay("top_up", key=key), 409, "key_used")
    refused(case.pay(key="short"), 400, "invalid_input")
    assert len(case.payments) == 1 and len(audits_of(case.id, "settlement_started")) == 1
    case.prove(first["payment"]["id"])
    ok(case.confirm(first["payment"]["id"]))
    ok(case.confirm(first["payment"]["id"]))  # sent again: nothing happens twice
    refused(case.confirm(first["payment"]["id"], paymentReference="BANK-999"), 409, "invalid_state")
    refused(case.pay(), 409, "already_paid")
    assert len(audits_of(case.id, "settlement_confirmed")) == 1


def test_a_partial_payment_leaves_the_rest_to_be_paid(office, buyout):  # noqa: F811
    case = buyout
    payment = case.started()
    case.prove(payment)
    ok(case.confirm(payment, confirmedAmount=60000))
    view = case.view()
    assert (view["buyouts"][0]["paid"], view["buyouts"][0]["owing"], view["lifecycle"]["needsReconciliation"]) == (60000, 5000, [payment])
    assert view["affordability"]["loans"][0]["treatment"] == "counted"  # still owed
    refused(case.close(), 409, "settlement_incomplete")
    execute("UPDATE loan_buyouts SET quotation_expires_on=%s", [day(-1)])
    refused(case.pay(), 409, "quotation_expired")  # the rest is paid on figures in date too
    ok(office.payer.upload(case.path(f"/buyouts/{case.buyouts[0]['id']}/quotation"), quotationIssuedOn=day(), settlementAmount="65000"))
    refused(case.verify(settlementAmount=59999), 409, "invalid_amount")  # the whole settlement, not the rest of it
    ok(case.verify(settlementAmount=65000))
    rest = ok(case.pay())["payment"]
    assert rest["amount"] == 5000
    case.prove(rest["id"])
    ok(case.confirm(rest["id"]))
    assert case.view()["lifecycle"]["needsReconciliation"] == [] and stages(case)["SETTLEMENT_CONFIRMED"]


def test_a_failed_payment_stays_on_file_and_is_made_again(office, buyout, told):  # noqa: F811
    case = buyout
    payment = case.started()
    path = case.path(f"/settlements/{payment}/fail")
    refused(office.checker.send(path, {"outcome": "failed", "reason": ""}), 400, "reason_required")
    refused(office.checker.send(path, {"outcome": "lost", "reason": "Somewhere"}), 400, "invalid_input")
    refused(office.checker.send(path, {"outcome": "reversed", "reason": "Not confirmed yet"}), 409, "invalid_state")
    told.clear()
    ok(office.checker.send(path, {"outcome": "failed", "reason": "Wrong branch code"}))
    ok(office.checker.send(path, {"outcome": "failed", "reason": "Wrong branch code"}))  # twice is once
    assert case.view()["lifecycle"]["needsReconciliation"] == [payment] and len(audits_of(case.id, "settlement_failed")) == 1
    applicant = next(message for task, _, message in told if task == "customer_update")
    assert "delayed" in applicant["headline"] and "branch code" not in applicant["body"]
    refused(case.move(office.payer, "pay_out"), 409, "settlement_incomplete")
    case.settle()
    assert [row["status"] for row in case.payments] == ["failed", "confirmed"] and case.view()["lifecycle"]["needsReconciliation"] == []


def test_a_reversal_reopens_the_loan_and_holds_everything_again(office, top_up):  # noqa: F811
    case = top_up
    payment = case.settle()
    ok(case.close())
    ok(office.checker.send(case.path(f"/settlements/{payment}/fail"), {"outcome": "reversed", "reason": "Returned by the bank"}))
    [loan] = case.buyouts
    assert (loan["status"], loan["closed_at"], loan["closing_reference"]) == ("active", None, None)
    view = case.view()
    assert view["affordability"]["loans"][0]["treatment"] == "counted" and view["lifecycle"]["needsReconciliation"] == [payment]
    refused(case.pay("top_up"), 409, "settlement_incomplete")
    refused(case.move(office.payer, "pay_out"), 409, "settlement_incomplete")
    case.settle()
    ok(case.pay("top_up"))


def test_a_payment_that_comes_back_after_payout_can_be_made_again(office, buyout):  # noqa: F811
    case = buyout
    payment = case.settle()
    ok(case.close())
    ok(case.move(office.payer, "pay_out", reference="BANK-778"))
    ok(office.checker.send(case.path(f"/settlements/{payment}/fail"), {"outcome": "reversed", "reason": "Returned by the bank"}))
    assert case.row["status"] == "disbursed" and case.view()["lifecycle"]["needsReconciliation"] == [payment]
    case.settle()
    ok(case.close())


def test_an_expired_quotation_isnt_paid_until_a_new_one_is_verified(office, buyout):  # noqa: F811
    case = buyout
    execute("UPDATE loan_buyouts SET quotation_expires_on=%s", [day(-1)])
    refused(case.pay(), 409, "quotation_expired")
    ok(office.payer.upload(case.path(f"/buyouts/{case.buyouts[0]['id']}/quotation"), quotationIssuedOn=day(), settlementAmount="66000"))
    refused(case.pay(), 409, "not_verified")
    # It went up meanwhile: the approved loan no longer covers it, so nothing is paid.
    ok(case.verify(settlementAmount=66000))
    refused(case.pay(), 409, "settlement_shortfall")
    ok(case.verify(settlementAmount=65000))
    ok(case.pay())


def test_figures_cant_change_once_a_payment_has_started(office, buyout):  # noqa: F811
    case = buyout
    case.started()
    refused(case.verify(settlementAmount=1), 409, "settlement_started")
    refused(office.payer.upload(case.path(f"/buyouts/{case.buyouts[0]['id']}/quotation"), quotationIssuedOn=day()), 409, "settlement_started")


def test_once_a_payment_has_started_the_case_cant_be_withdrawn_or_sent_back(office, buyout):  # noqa: F811
    case = buyout
    payment = case.started()
    execute("UPDATE applications SET state='pending_approval', status='pending_approval', version=version+1 WHERE id=%s", [case.id])  # however it got back there
    refused(case.applicant.send(f"/me/applications/{case.id}/withdraw", {}), 409, "settlement_started")
    refused(case.move(office.approver, "reject", rationale="Changed our mind"), 409, "settlement_started")
    refused(case.move(office.approver, "return", rationale="Look again"), 409, "settlement_started")
    ok(office.checker.send(case.path(f"/settlements/{payment}/fail"), {"outcome": "failed", "reason": "Stopped before it left"}))
    ok(case.move(office.approver, "reject", rationale="Changed our mind"))
    assert case.buyouts[0]["status"] == "released"


def test_open_offer_conditions_hold_the_payments_too(office, buyout):  # noqa: F811
    case = buyout
    execute("UPDATE applications SET checks=%s::jsonb WHERE id=%s", ['{"conditions": [{"id": "c1", "text": "Signed letter of undertaking", "done": false}]}', case.id])
    assert "undertaking" in refused(case.pay(), 409, "conditions_open")


def test_a_normal_loan_has_no_payments_of_this_kind(office):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).accepted()
    refused(case.pay("top_up"), 409, "invalid_state")


def test_evidence_with_the_same_file_name_is_kept_apart(office, buyout):  # noqa: F811
    from configuration.blob import read_blob
    payment, files = buyout.started(), [b"%PDF-1.4\n% the bank\n%%EOF\n", b"%PDF-1.4\n% the creditor\n%%EOF\n"]
    for kind, data in zip(("payment_proof", "settlement_confirmation"), files):
        ok(office.payer.upload(buyout.path(f"/settlements/{payment}/documents?kind={kind}"), data=data, name="receipt.pdf"))
    ok(buyout.confirm(payment))
    refused(office.payer.upload(buyout.path(f"/settlements/{payment}/documents?kind=payment_proof"), name="receipt.pdf"), 409, "invalid_state")
    stored = [row_of(buyout.payments[0][column], "application_documents") for column in ("proof_document_id", "confirmation_document_id")]
    assert [read_blob(document)["data"] for document in stored] == files and [document["filename"] for document in stored] == ["receipt.pdf"] * 2


def test_only_files_in_the_allowed_formats_are_evidence(office, buyout):  # noqa: F811
    case = buyout
    payment = case.started()
    path = case.path(f"/settlements/{payment}/documents")
    assert office.payer.upload(path + "?kind=payment_proof", data=b"MZ\x90", name="proof.exe").status_code == 400
    refused(office.payer.upload(path + "?kind=anything"), 400, "invalid_input")
    case.prove(payment)
    # It is the lender's own record, so the applicant isn't shown it among their documents.
    document = row_of(case.payments[0]["proof_document_id"], "application_documents")
    assert (document["source"], document["doc_type"]) == ("system", "settlementEvidence")
    ok(case.confirm(payment))
    refused(office.payer.upload(path + "?kind=payment_proof"), 409, "invalid_state")


# --- the LMS ---------------------------------------------------------------


class Lms:
    """Takes loans, and says whether they were paid out."""
    config = {"referenceField": "los_reference"}

    def __init__(self):
        self.sent, self.status = [], None

    def upload_file(self, **file):
        return "/files/x"

    def create_application(self, payload):
        self.sent.append(payload)
        return {"reference": f"LMS-{len(self.sent)}"}

    def status_of(self, *args):
        return self.status


@pytest.fixture
def lms(monkeypatch, blobs):  # noqa: F811
    connected = Lms()
    for module in (lms_sync, action_routes, operations):
        monkeypatch.setattr(module, "get_lms", lambda: connected)
    monkeypatch.setattr("applications.submission.get_lms", lambda: connected)
    monkeypatch.setattr(lms_sync, "get_lms_config", lambda: {})
    return connected


def test_the_loan_isnt_booked_in_the_lms_until_its_creditors_are_paid(office, lms, monkeypatch):  # noqa: F811
    queued = []
    monkeypatch.setattr(action_routes, "enqueue", lambda task, *args: queued.append((task.name.rsplit(".", 1)[-1], args[0])))
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified().accepted()
    assert case.row["lms_sync_status"] == "waiting" and "lms" not in [name for name, _ in queued]
    assert fetch_one("SELECT count(*)::int AS n FROM application_events WHERE application_id=%s AND type='lms' AND message LIKE 'Booking in the LMS waits%%'", [case.id])["n"] == 1
    refused(office.payer.send(case.path("/lms/send")), 409, "settlement_incomplete")
    # Even put in the queue by hand it isn't sent.
    execute("UPDATE applications SET lms_sync_status='pending' WHERE id=%s", [case.id])
    assert lms_sync.sync_application(case.id) == "waiting" and lms.sent == [] and case.row["lms_sync_status"] == "waiting"
    set_policy(lms={"sendSplit": True})
    case.settle()
    assert ("lms", case.id) in queued and case.row["lms_sync_status"] == "pending"
    assert lms_sync.sync_application(case.id) == "synced"
    [payload] = lms.sent
    assert (payload["loan_purpose_type"], payload["additional_funds"]) == ("BUYOUT_WITH_TOPUP", 35000)
    assert payload["settlements"] == [{"institution": "Zambezi Bank", "account": "ZB-100200", "loan": None, "amount": 65000.0, "paid": 65000.0}]


def test_a_normal_loans_payload_and_hand_off_are_unchanged(office, lms, monkeypatch):  # noqa: F811
    queued = []
    monkeypatch.setattr(action_routes, "enqueue", lambda task, *args: queued.append(task.name.rsplit(".", 1)[-1]))
    set_policy(lms={"sendSplit": True})
    case = office.file(None, amount=5000, tenure=6).accepted()
    assert "lms" in queued and case.row["lms_sync_status"] == "pending"
    assert lms_sync.sync_application(case.id) == "synced"
    assert not {"loan_purpose_type", "additional_funds", "settlements"} & set(lms.sent[0])
    lms.status = {"disbursed": True, "status": "Disbursed"}
    assert lms_sync.pull_disbursements()["disbursed"] == 1 and case.row["status"] == "disbursed"


def test_an_lms_payout_ahead_of_the_settlements_is_flagged_once_and_moves_nothing(office, lms):  # noqa: F811
    case = office.external().verified().accepted()
    execute("UPDATE applications SET lms_sync_status='synced', lms_reference='LMS-1' WHERE id=%s", [case.id])
    lms.status = {"disbursed": True, "status": "Disbursed"}
    for _ in range(2):
        assert lms_sync.pull_disbursements() == {"checked": 1, "disbursed": 0}
    assert case.row["status"] == "accepted"
    assert fetch_one("SELECT count(*)::int AS n FROM application_events WHERE application_id=%s AND detail->>'problem'='lms_paid_out'", [case.id])["n"] == 1
    assert fetch_one("SELECT count(*)::int AS n FROM notifications WHERE application_id=%s AND type='settlement_problem'", [case.id])["n"] >= 4
    case.settle()
    assert lms_sync.pull_disbursements()["disbursed"] == 1 and case.row["status"] == "disbursed"


# --- the whole way ---------------------------------------------------------


def test_one_case_through_every_stage_of_the_workflow(office):  # noqa: F811
    """No step is skipped here: each person does what the screens would have them do."""
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").taken()
    terms = {"amount": 100000, "tenure": 24, "frequency": "monthly", "annualRate": 2.5, "interestType": "fixed", "calculation": "flat", "effectiveDate": day(), "charges": [{"name": "Facility fee", "type": "fixed", "value": 175}]}
    ok(case.act(office.officer, "save_terms", terms=terms))
    ok(case.move(office.officer, "appraised"))
    ok(case.act(office.officer, "take"))
    quotation = case.buyouts[0]["quotation_document_id"]
    for document in rows_of("application_documents", case.id):
        if document["id"] != quotation:
            ok(office.officer.send(case.path("/verifications"), {"target": "document", "id": str(document["id"]), "status": "verified"}))
    ok(case.move(office.officer, "underwritten"))
    ok(case.act(office.officer, "take"))
    ok(case.move(office.officer, "recommend", verdict="approve", rationale="Affordable, and it clears their other loan"))
    assert case.row["status"] == "pending_approval"
    refused(case.approve(), 409, "obligations_open")
    ok(case.verify())
    ok(case.approve())
    ok(case.applicant.send(f"/me/applications/{case.id}/accept", {"agreed": True}))
    refused(case.pay(), 403, "not_taken")
    ok(case.act(office.admin, "assign", officerId=office.payer.id))  # the officer who worked the case had it until now
    case.settle()
    ok(case.close())
    payment = case.started("top_up")
    assert row_of(payment, "loan_settlements")["amount"] == Decimal("34825.00")  # 100,000 - 65,000 - 175
    case.prove(payment, "payment_proof")
    ok(case.confirm(payment))
    ok(case.move(office.payer, "pay_out", reference="BANK-778"))
    assert case.row["status"] == "disbursed" and all(stages(case).values())
    assert case.view()["lifecycle"]["needsReconciliation"] == [] and case.view()["requirements"] == []
