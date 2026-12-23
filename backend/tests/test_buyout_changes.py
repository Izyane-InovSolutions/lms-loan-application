"""What happens when something changes after it was checked: verified figures that run out, a settlement amount that
moves after the approval (reapprovals.py), an approval taken back, and evidence that turns up twice (evidence.py)."""
from decimal import Decimal

import pytest

from staff.db import execute, fetch_all, fetch_one
from .buyout_case import PDF, Person, audits_of, blobs, day, declared, external, new_role, office, row_of, rows_of, set_policy, told  # noqa: F401
from .test_buyout_payments import buyout, ok, refused, top_up  # noqa: F401

pytestmark = pytest.mark.django_db


def changed(case, settlement):
    """The creditor's figure, verified again after the approval."""
    ok(case.verify(settlementAmount=settlement))
    return case


def ask(case, person=None, reason="The bank added interest to the day of payment"):
    return (person or case.office.payer).send(case.path("/reapprovals"), {"reason": reason})


def latest(case):
    return rows_of("loan_reapprovals", case.id)[-1]


def decide(case, decision="approve", person=None, note="Within my limit"):
    return (person or case.office.approver).send(case.path(f"/reapprovals/{latest(case)['id']}/decision"), {"decision": decision, "note": note})


def answer(case, accept, person=None):
    return (person or case.applicant).send(f"/me/applications/{case.id}/reapprovals/{latest(case)['id']}/answer", {"accept": accept})


# --- a settlement that changes after the approval --------------------------


def test_a_smaller_top_up_waits_for_an_approver_and_then_for_the_applicant(office, top_up, told):  # noqa: F811
    case = changed(top_up, 68000)
    refused(case.pay(), 409, "reapproval_needed")
    told.clear()
    ok(ask(case))
    assert (latest(case)["status"], latest(case)["before"]["split"]["additionalFunds"], latest(case)["proposed"]["split"]["additionalFunds"]) == ("pending", 35000, 32000)
    refused(case.pay(), 409, "reapproval_needed")
    ok(decide(case))
    assert latest(case)["status"] == "awaiting_applicant" and "answer" in str(told).lower()
    refused(case.pay(), 409, "reapproval_needed")  # approved, but not yet agreed to
    question = ok(case.applicant.read(f"/me/applications/{case.id}/obligations"))["question"]
    assert (question["youReceive"], question["insteadOf"], question["settlements"]) == (32000, 35000, 68000)
    ok(answer(case, True))
    assert latest(case)["status"] == "approved"
    consent = fetch_one("SELECT type, granted, notice_version FROM consents WHERE application_id=%s AND notice_version LIKE 'split:%%'", [case.id])
    assert (consent["type"], consent["granted"]) == ("offer", True) and consent["notice_version"].endswith(":K32000.00")
    case.settle()
    case.settle("top_up")
    assert [row["amount"] for row in case.payments] == [Decimal("68000.00"), Decimal("32000.00")]
    assert case.row["approved_amount"] == 100000  # the loan itself never changed
    assert [entry["action"].removeprefix("application.split_reapproval_") for entry in audits_of(case.id) if "reapproval" in entry["action"]] == ["asked", "decided", "answered"]


def test_a_larger_top_up_needs_the_approver_only(office, top_up):  # noqa: F811
    case = changed(top_up, 64000)
    ok(ask(case))
    ok(decide(case))
    assert latest(case)["status"] == "approved"
    case.settle()
    case.settle("top_up")
    assert [row["amount"] for row in case.payments] == [Decimal("64000.00"), Decimal("36000.00")]


def test_the_applicant_can_refuse_and_then_nothing_is_paid(office, top_up):  # noqa: F811
    case = changed(top_up, 68000)
    ok(ask(case))
    ok(decide(case))
    refused(answer(case, "yes"), 400, "invalid_input")
    assert answer(case, True, Person("customer")).status_code == 404
    ok(answer(case, False))
    assert latest(case)["status"] == "refused"
    refused(answer(case, True), 409, "invalid_state")
    refused(case.pay(), 409, "reapproval_needed")


def test_whoever_asked_verified_or_lacks_the_authority_cant_approve_the_change(office, top_up):  # noqa: F811
    case = changed(top_up, 68000)
    refused(ask(case, reason=""), 400, "reason_required")
    ok(ask(case, office.approver))
    refused(ask(case), 409, "in_progress")
    refused(decide(case), 403, "four_eyes")
    refused(decide(case, person=office.officer), 403, "four_eyes")  # they recommended the case
    assert decide(case, person=office.verifier).status_code in (403, 404)
    low = Person("loan_officer", approval_max=99999)
    refused(decide(case, person=low), 403, "over_limit")
    assert latest(case)["status"] == "pending" and len(audits_of(case.id, "split_reapproval_decided")) == 0
    ok(decide(case, person=office.checker))


def test_the_rules_can_name_who_approves_a_change(office):  # noqa: F811
    new_role("credit_manager", ["cases.decide"])
    set_policy(settlements={"reapprovalRoles": ["credit_manager"]})
    case = changed(office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified().accepted(), 68000)
    manager = Person("credit_manager")  # works on no stage of a case ready to be paid out
    assert manager.read(case.path("/obligations")).status_code == 404
    ok(ask(case))
    refused(decide(case), 403, "approver_role")
    ok(manager.read(case.path("/obligations")))
    ok(decide(case, person=manager))


def test_figures_that_change_again_make_the_request_out_of_date(office, top_up):  # noqa: F811
    case = changed(top_up, 68000)
    ok(ask(case))
    changed(case, 69000)
    refused(decide(case), 409, "stale")
    ok(ask(case))
    assert [row["status"] for row in rows_of("loan_reapprovals", case.id)] == ["superseded", "pending"]
    ok(decide(case))
    changed(case, 70000)
    refused(answer(case, True), 409, "stale")
    refused(case.pay(), 409, "reapproval_needed")


def test_going_back_to_the_approved_figure_needs_nobody(office, top_up):  # noqa: F811
    case = changed(changed(top_up, 68000), 65000)
    refused(ask(case), 409, "invalid_state")
    ok(case.pay())


def test_a_shortfall_cant_be_approved_only_the_loan_approved_again(office, buyout):  # noqa: F811
    case = changed(buyout, 66000)
    assert "take the approval back" in refused(ask(case), 409, "settlement_shortfall")
    refused(case.pay(), 409, "settlement_shortfall")


# --- taking an approval back -----------------------------------------------


def reopen(case, person=None, reason="The settlement is K1,000 higher"):
    return (person or case.office.approver).send(case.path("/reopen-approval"), {"reason": reason})


def test_an_approval_taken_back_is_decided_again_and_the_old_offer_is_void(office, buyout):  # noqa: F811
    case = changed(buyout, 66000)
    execute("INSERT INTO application_documents (application_id, slot, doc_type, label, pathname, url, filename, source) VALUES (%s, 'offer.offer_letter', 'offer_letter', 'Offer letter', 'unit/offer.pdf', 'unit/offer.pdf', 'offer.pdf', 'system')", [case.id])
    refused(reopen(case, reason=""), 400, "reason_required")
    ok(reopen(case))
    row = case.row
    assert (row["status"], row["approved_amount"], row["approved_tenure"], row["accepted_at"], row["offer_expires_at"]) == ("pending_approval", None, None, None, None)
    refused(case.pay(), 409, "invalid_state")
    refused(case.approve(person=office.checker), 409, "settlement_shortfall")
    assert audits_of(case.id, "approval_reopened")[0]["detail"]["approved"] == {"amount": 65000, "tenure": 24}
    assert fetch_one("SELECT slot, label FROM application_documents WHERE application_id=%s AND pathname='unit/offer.pdf'", [case.id]) == {"slot": "replaced.offer.offer_letter", "label": "Offer letter (replaced)"}
    # Approved again for what it now has to cover, and offered and accepted anew.
    ok(case.approve(person=office.checker, amount=66000, tenure=24))
    refused(case.pay(), 409, "invalid_state")
    ok(case.applicant.send(f"/me/applications/{case.id}/accept", {"agreed": True}))
    case.settle()
    assert [row["amount"] for row in case.payments] == [Decimal("66000.00")]


def test_an_approval_isnt_taken_back_once_money_may_have_moved(office, buyout):  # noqa: F811
    payment = buyout.started()
    refused(reopen(buyout), 409, "settlement_started")
    ok(office.checker.send(buyout.path(f"/settlements/{payment}/fail"), {"outcome": "failed", "reason": "The bank refused it"}))
    execute("UPDATE applications SET lms_sync_status='uncertain' WHERE id=%s", [buyout.id])
    refused(reopen(buyout), 409, "lms_state")
    execute("UPDATE applications SET lms_sync_status='waiting' WHERE id=%s", [buyout.id])
    ok(reopen(buyout))


def test_a_normal_approval_cant_be_taken_back_here(office):  # noqa: F811
    case = office.file().to_approval()
    ok(case.approve())
    refused(reopen(case), 409, "invalid_state")
    assert case.row["status"] == "approved"


# --- verified figures that run out -----------------------------------------


def test_verified_figures_are_good_until_the_earlier_of_the_quotation_and_the_rules(office):  # noqa: F811
    set_policy(buyouts={"verificationDays": 7})
    case = office.external(external(quotationExpiresOn=day(20)), external("Copper Bank", "CB-1001", 5000, quotationExpiresOn=day(3)), amount=70000).verified()
    assert [str(row["verified_until"])[:10] for row in case.buyouts] == [day(7), day(3)]


def test_figures_out_of_date_hold_the_approval_and_the_payment(office, buyout):  # noqa: F811
    execute("UPDATE loan_buyouts SET verified_until=%s", [day(-1)])
    refused(buyout.pay(), 409, "quotation_expired")
    assert buyout.payments == []
    fresh = office.external(external("Copper Bank", "CB-1001")).verified().to_approval()
    execute("UPDATE loan_buyouts SET verified_until=%s", [day(-1)])
    refused(fresh.approve(), 409, "obligations_open")
    assert fresh.needs() == ["quotation_expired"]


def test_the_rest_of_a_part_paid_loan_needs_figures_still_good(office, buyout):  # noqa: F811
    payment = buyout.started()
    buyout.prove(payment)
    ok(buyout.confirm(payment, confirmedAmount=40000))
    execute("UPDATE loan_buyouts SET verified_until=%s", [day(-1)])
    refused(buyout.pay(), 409, "quotation_expired")
    ok(office.payer.upload(buyout.path(f"/buyouts/{buyout.buyouts[0]['id']}/quotation"), quotationIssuedOn=day(), settlementAmount="65000"))
    refused(buyout.verify(settlementAmount=39000), 409, "invalid_amount")  # less than is already paid
    ok(buyout.verify(settlementAmount=65000))
    buyout.settle()
    assert [(row["status"], row["confirmed_amount"]) for row in buyout.payments] == [("partial", Decimal("40000.00")), ("confirmed", Decimal("25000.00"))]


def test_every_amount_a_loan_ever_had_stays_in_its_history(office, top_up):  # noqa: F811
    changed(changed(top_up, 68000), 66000)
    reviews = fetch_all("SELECT detail FROM obligation_reviews WHERE application_id=%s AND subject='buyout' AND to_status='VERIFIED' ORDER BY created_at", [top_up.id])
    assert [(review["detail"]["before"]["verifiedSettlement"], review["detail"]["after"]["verifiedSettlement"]) for review in reviews] == [(None, 65000), (65000, 68000), (68000, 66000)]


# --- evidence used twice ---------------------------------------------------


def test_the_same_quotation_for_another_loan_needs_a_reason(office):  # noqa: F811
    same = {"files": {"buyout.0.quotation": PDF}}
    office.external(**same).verified()
    case = office.external(external("Copper Bank", "CB-1001"), **same)
    said = refused(case.verify(), 409, "evidence_reused")
    assert "a settlement quotation" in said
    assert case.buyouts[0]["verification_status"] == "PENDING_VERIFICATION"
    ok(case.verify(reuseReason="One statement from the bank lists both loans"))
    review = rows_of("obligation_reviews", case.id)[-1]
    assert review["detail"]["concerns"]["reason"] == "One statement from the bank lists both loans" and len(review["detail"]["concerns"]["concerns"]) == 1


def test_an_account_number_under_another_lenders_name_is_pointed_out(office):  # noqa: F811
    office.external()
    case = office.file({"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external("Zambesi Bank Ltd", "zb 100200")]}, files={"buyout.0.quotation": PDF + b"% another\n"})
    assert "Zambezi Bank" in refused(case.verify(), 409, "evidence_reused")


def test_one_proof_of_payment_for_two_creditors_needs_a_reason(office):  # noqa: F811
    case = office.external(external(), external("Copper Bank", "CB-1001", 5000), amount=70000)
    case.verified().accepted()
    for index in range(2):
        payment = case.started(index=index)
        for kind in ("payment_proof", "settlement_confirmation"):
            ok(office.payer.upload(case.path(f"/settlements/{payment}/documents?kind={kind}"), data=PDF + b"% one receipt\n" if kind == "payment_proof" else None))
        if not index:
            ok(case.confirm(payment))
    refused(case.confirm(payment), 409, "evidence_reused")
    refused(case.confirm(payment, paymentReference=case.payments[0]["payment_reference"]), 409, "evidence_reused")
    assert case.payments[1]["status"] == "initiated"
    ok(case.confirm(payment, reuseReason="One transfer list covers both payments"))


def test_another_branchs_case_isnt_named_to_somebody_who_cant_open_it(office):  # noqa: F811
    same = {"files": {"buyout.0.quotation": PDF}}
    first, case = office.external(**same), office.external(external("Copper Bank", "CB-1001"), **same)
    execute("UPDATE applications SET branch_id='ndola' WHERE id=%s", [first.id])
    reference, local = row_of(first.id)["reference"], Person("verification_officer", branch_id="lusaka")
    assert reference in refused(case.verify(), 409, "evidence_reused")
    said = refused(case.verify(person=local), 409, "evidence_reused")
    assert reference not in said and "on another application" in said
