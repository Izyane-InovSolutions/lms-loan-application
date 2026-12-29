"""Applying for a loan that settles others, or with a clearance letter: POST /api/v1/applications with a `purpose`,
GET /loan-purposes and GET /own-loans. Without a purpose an application is filed exactly as before."""
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.test import Client

from applications import own_loans, purpose_submission
from applications.lms import LmsError
from core.kv import kv
from core.settings_store import set_setting
from staff.db import execute, fetch_all, fetch_one
from .buyout_case import NRC, PDF, Person, audits_of, blobs, day, declared, external, office, row_of, rows_of, set_policy, start_draft, submit, told  # noqa: F401

pytestmark = pytest.mark.django_db
TABLES = ("application_purposes", "loan_buyouts", "non_performing_accounts", "clearance_letters", "loan_settlements", "obligation_reviews", "affordability_assessments")


def address():
    return f"applicant-{uuid.uuid4().hex[:10]}@unit.test"


def refused(answer, status, code):
    assert (answer.status_code, answer.json().get("code")) == (status, code), answer.content
    return answer.json()["message"]


def nothing_stored():
    assert fetch_one("SELECT count(*)::int AS n FROM applications")["n"] == 0
    assert all(fetch_one(f"SELECT count(*)::int AS n FROM {table}")["n"] == 0 for table in TABLES)


# --- A. normal loans -------------------------------------------------------


@pytest.mark.parametrize("purpose", [None, {"type": "NORMAL_LOAN"}, {}], ids=["no purpose", "a normal loan", "an empty purpose"])
def test_a_normal_loan_is_filed_as_before_and_leaves_nothing_of_this(office, purpose):  # noqa: F811
    case = office.file(purpose, amount=5000, tenure=6)
    assert (case.row["status"], case.row["state"], float(case.row["amount"])) == ("submitted", "submitted", 5000)
    assert all(rows_of(table, case.id, "application_id") == [] for table in TABLES)
    [audit] = audits_of(case.id, "submitted")
    assert set(audit["detail"]) == {"reference", "channel"}
    view = case.view()
    assert (view["purpose"], view["buyouts"], view["accounts"], view["requirements"], view["split"], view["affordability"]) == ("NORMAL_LOAN", [], [], [], None, None)


def test_a_normal_loan_goes_from_approval_to_payout_untouched(office):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).accepted()
    paid = case.move(office.payer, "pay_out", reference="BANK-1")
    assert paid.status_code == 200, paid.content
    assert case.row["status"] == "disbursed"
    assert rows_of("affordability_assessments", case.id) == []


def test_while_it_is_switched_off_no_other_purpose_can_be_chosen(office):  # noqa: F811
    set_setting("loanPurposes", {"enabled": False})
    refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external()]}), 400, "purpose_unavailable")
    assert submit(amount=5000, tenure=6).status_code == 200
    body = Client().get("/api/v1/loan-purposes").json()
    assert body["enabled"] is False and [purpose["key"] for purpose in body["purposes"]] == ["NORMAL_LOAN"]


def test_the_purposes_say_what_they_settle_and_for_which_products(office):  # noqa: F811
    set_policy(purposes={"EXTERNAL_LOAN_BUYOUT": {"products": ["business"]}})
    purposes = {purpose["key"]: purpose for purpose in Client().get("/api/v1/loan-purposes").json()["purposes"]}
    assert len(purposes) == 7 and purposes["EXTERNAL_LOAN_BUYOUT"]["products"] == ["business"] and "personal" in purposes["BUYOUT_WITH_TOPUP"]["products"]
    assert purposes["BUYOUT_WITH_TOPUP"]["settles"] == ["internal", "external"] and purposes["NORMAL_LOAN"]["settles"] == []
    refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external()]}), 400, "purpose_unavailable")


# --- C. external buyouts ---------------------------------------------------


def test_an_external_buyout_keeps_what_was_stated_and_marks_none_of_it_verified(office, told):  # noqa: F811
    case = office.external()
    [purpose] = rows_of("application_purposes", case.id, "application_id")
    [buyout] = case.buyouts
    assert purpose["purpose"] == "EXTERNAL_LOAN_BUYOUT" and purpose["stated"] == {"income": 25000, "commitments": 3000}
    assert (buyout["kind"], buyout["status"], buyout["verification_status"], buyout["institution"], buyout["account_reference"]) == ("external", "active", "PENDING_VERIFICATION", "Zambezi Bank", "ZB-100200")
    assert (buyout["original_amount"], buyout["stated_balance"], buyout["stated_settlement"], buyout["stated_repayment"], buyout["remaining_tenure"]) == (Decimal("90000.00"), Decimal("65000.00"), Decimal("65000.00"), Decimal("3000.00"), 18)
    assert buyout["institution_contact"] == {"name": "Settlements desk", "phone": "0211000000", "email": "settlements@zambezi.test"}
    assert [buyout[key] for key in ("verified_settlement", "verified_balance", "verified_repayment", "verified_by", "recorded")] == [None] * 5
    document = row_of(buyout["quotation_document_id"], "application_documents")
    assert (document["slot"], document["doc_type"], document["label"], str(document["application_id"])) == ("buyout.0.quotation", "settlementQuotation", "Settlement quotation, Zambezi Bank", case.id)
    [assessment] = rows_of("affordability_assessments", case.id)
    assert (assessment["stage"], assessment["passes"], assessment["result"]["commitments"]) == ("submission", True, {"stated": 3000, "bureau": None, "counted": 3000, "removed": 0, "remaining": 3000})
    [audit] = audits_of(case.id, "submitted")
    assert audit["detail"]["purpose"] == "EXTERNAL_LOAN_BUYOUT" and "ZB-100200" not in str(audit["detail"])
    # The verification officer is told, and no one else.
    [(task, people, message)] = told
    assert (task, {str(id) for id in people}, message["type"]) == ("notify_staff", {office.verifier.id, office.admin.id}, "verification_pending")


@pytest.mark.parametrize("change, code", [
    ({"institution": ""}, "invalid_loan"), ({"accountReference": "12"}, "invalid_loan"), ({"contact": {"name": "Nobody"}}, "invalid_loan"), ({"remainingTenure": 2.5}, "invalid_loan"), ({"remainingTenure": None}, "invalid_loan"),
    ({"settlementAmount": 0}, "invalid_amount"), ({"settlementAmount": "lots"}, "invalid_amount"), ({"settlementAmount": None}, "invalid_amount"), ({"outstandingBalance": True}, "invalid_amount"), ({"monthlyRepayment": {}}, "invalid_amount"), ({"originalAmount": 1e12}, "invalid_amount"),
    ({"quotationIssuedOn": None}, "invalid_date"), ({"quotationIssuedOn": "2026-02-31"}, "invalid_date"), ({"quotationIssuedOn": "FUTURE"}, "invalid_date"), ({"quotationExpiresOn": "BEFORE"}, "invalid_date"), ({"quotationExpiresOn": "YESTERDAY"}, "quotation_expired"),
    ({"kind": "internal"}, "invalid_loan"), ({"kind": "non_performing"}, "invalid_loan")])
def test_a_loan_that_lacks_something_is_refused_and_nothing_is_stored(office, change, code):  # noqa: F811
    dates = {"FUTURE": day(1), "BEFORE": day(-3), "YESTERDAY": day(-1)}
    loan = external(**{key: dates.get(value, value) if isinstance(value, str) else value for key, value in change.items()})
    refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": [loan]}, files={"buyout.0.quotation": PDF}), 400, code)
    nothing_stored()


def test_a_quotation_without_an_expiry_date_gets_the_policys_and_an_old_one_is_refused(office):  # noqa: F811
    set_policy(buyouts={"quotationDays": 10})
    case = office.external(external(quotationExpiresOn=None))
    assert case.buyouts[0]["quotation_expires_on"].isoformat() == day(8)  # issued two days ago
    refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external(account="ZB-9", quotationIssuedOn=day(-11), quotationExpiresOn=None, accountReference="ZB-99999")]}), 400, "quotation_expired")


def test_the_quotation_itself_must_be_uploaded(office):  # noqa: F811
    message = refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external(), external("Copperbelt Credit", "CC-77001", 10000, 500)]}, amount=80000, files={"buyout.0.quotation": PDF}), 400, "missing_documents")
    assert "Copperbelt Credit" in message and "Zambezi" not in message
    nothing_stored()


@pytest.mark.parametrize("loans, code", [([], "loans_required"), ("all of them", "loans_required"), (None, "loans_required"), (["x"], "invalid_loan")])
def test_a_buyout_needs_its_loans(office, loans, code):  # noqa: F811
    refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": loans}, files={}), 400, code)


def test_there_is_a_limit_to_the_loans_and_each_is_listed_once(office):  # noqa: F811
    set_policy(buyouts={"maximumLoans": 2})
    loans = [external(f"Lender number {index}", f"AC-10{index}00", 5000, 100) for index in range(3)]
    refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": loans}), 400, "too_many_loans")
    # Written another way, it is still the same loan.
    refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external(), external("ZAMBEZI  bank", "zb 100200")]}, amount=100000), 400, "duplicate_loan")


@pytest.mark.parametrize("purpose", ["EXTERNAL_LOAN_BUYOUT", {"type": "SOMETHING_ELSE"}, {"type": 3}, ["EXTERNAL_LOAN_BUYOUT"], True])
def test_a_purpose_that_isnt_one_is_refused(office, purpose):  # noqa: F811
    refused(submit(purpose=purpose, files={}), 400, "purpose_unavailable")


def test_the_loan_must_cover_the_settlements_and_be_affordable_with_them_still_owed(office):  # noqa: F811
    refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external(settlement=70000)]}, amount=65000), 400, "settlement_shortfall")
    # K4,200 is still owed until it is settled: 40% of K16,000 leaves K2,200 a month, too little for K65,000.
    stated = {"income": "16000", "commitments": "4200"}
    purpose = {"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external(repayment=4200)]}
    refused(submit(purpose=purpose, **stated), 400, "not_eligible")
    # A repayment left out of the commitments counts all the same.
    refused(submit(purpose=purpose, income="16000", commitments="0"), 400, "not_eligible")
    # Where the policy allows a provisional treatment, the applicant may apply; approval works it out again.
    set_policy(affordability={"provisionalTreatment": "after_verification"})
    case = office.external(external(repayment=4200), **stated)
    [assessment] = rows_of("affordability_assessments", case.id)
    assert assessment["result"]["loans"][0]["treatment"] == "provisional" and assessment["result"]["policy"]["provisionalTreatment"] == "after_verification"
    assert case.row["data"]["eligibility"]["commitments"] == 4200  # as stated: the assessment says what was counted


# --- B. internal buyouts ---------------------------------------------------


def test_an_internal_buyout_takes_every_figure_from_our_records(office):  # noqa: F811
    email = address()
    loan = office.own_loan(email)
    answer = submit(email, {"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"kind": "internal", "loanId": str(loan["id"]), "settlementAmount": 1, "outstandingBalance": 1, "monthlyRepayment": 1, "originalAmount": 1, "institution": "Someone else"}]}, amount=20000)
    assert answer.status_code == 200, answer.content
    [buyout] = rows_of("loan_buyouts", answer.json()["id"])
    assert (buyout["kind"], str(buyout["facility_application_id"]), buyout["lms_reference"], buyout["account_reference"], buyout["institution"]) == ("internal", str(loan["id"]), "LN-1", loan["reference"], "Our own loan")
    assert (buyout["original_amount"], buyout["stated_repayment"]) == (Decimal("20000.00"), Decimal("1764.58"))
    assert [buyout[key] for key in ("stated_settlement", "stated_balance", "verified_settlement", "recorded")] == [None] * 4
    assert row_of(loan["id"]) == loan  # the old loan is untouched


def test_several_of_our_loans_can_be_settled_together(office):  # noqa: F811
    email = address()
    loans = [office.own_loan(email, amount=amount) for amount in (10000, 12000)]
    answer = submit(email, {"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])} for loan in loans]}, amount=25000, files={})
    assert answer.status_code == 200, answer.content
    assert {str(row["facility_application_id"]) for row in rows_of("loan_buyouts", answer.json()["id"])} == {str(loan["id"]) for loan in loans}


def test_the_lms_figures_are_kept_when_it_can_give_them(office, monkeypatch):  # noqa: F811
    set_policy(lms={"balanceMethod": "/api/method/loan_balance"})
    asked = []
    class Lms:
        def request(self, path, *, params=None, **options):
            asked.append((path, params))
            return {"message": {"data": {"outstanding_balance": "18400.505", "settlement_amount": 18900, "monthly_repayment": 1764.58}}}
    monkeypatch.setattr(own_loans, "get_lms", lambda: Lms())
    email = address()
    loan = office.own_loan(email)
    answer = submit(email, {"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}, amount=20000, files={})
    assert answer.status_code == 200, answer.content
    [buyout] = rows_of("loan_buyouts", answer.json()["id"])
    assert asked == [("/api/method/loan_balance", {"loan": "LN-1"})]
    assert {key: buyout["recorded"][key] for key in ("balance", "settlement", "repayment", "source", "reference")} == {"balance": 18400.51, "settlement": 18900, "repayment": 1764.58, "source": "lms", "reference": "LN-1"}
    # Known to cost more than the loan being asked for, it is refused there and then.
    execute("UPDATE loan_buyouts SET status='released'")
    refused(submit(email, {"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}, amount=15000, files={}), 400, "settlement_shortfall")


@pytest.mark.parametrize("answer", [{}, {"message": None}, {"message": {"outstanding_balance": 5}}, {"message": {"outstanding_balance": -5, "settlement_amount": 1, "monthly_repayment": 1}}, {"message": {"outstanding_balance": "soon", "settlement_amount": 1, "monthly_repayment": 1}}])
def test_an_lms_answer_without_every_figure_is_an_error_never_a_zero(monkeypatch, answer):
    monkeypatch.setattr(own_loans, "get_lms", lambda: SimpleNamespace(request=lambda path, params=None: answer))
    with pytest.raises(LmsError):
        own_loans.lms_figures("LN-1", {"lms": {"balanceMethod": "/balance"}})


@pytest.mark.parametrize("theirs", ["another person's loan", "the same email with another ID", "the same ID with another contact", "a loan not paid out", "a made-up loan", "not an id"])
def test_a_loan_that_isnt_the_applicants_own_is_refused_alike(office, theirs):  # noqa: F811
    email, other = address(), address()
    loan = {"another person's loan": lambda: office.own_loan(other, nrc="999999/99/1"), "the same email with another ID": lambda: office.own_loan(email, nrc="999999/99/1"), "the same ID with another contact": lambda: office.own_loan(other),
        "a loan not paid out": lambda: office.own_loan(email, status="in_review"), "a made-up loan": lambda: {"id": uuid.uuid4()}, "not an id": lambda: {"id": "1 OR 1=1"}}[theirs]()
    refused(submit(email, {"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}, amount=20000, files={}), 400, "loan_not_found")


def test_one_loan_can_be_settled_by_one_open_application_only(office):  # noqa: F811
    email = address()
    loan = office.own_loan(email)
    body = {"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}
    first = submit(email, body, amount=20000, files={})
    assert first.status_code == 200
    refused(submit(email, body, amount=20000, files={}), 409, "loan_in_use")
    # Somebody else naming the same outside loan meets the database's own rule.
    office.external()
    refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external("Zambezi bank", "ZB100200")]}), 409, "loan_in_use")
    assert fetch_one("SELECT count(*)::int AS n FROM applications WHERE status<>'disbursed'")["n"] == 2  # the refused ones weren't filed
    # Once the first closes without paying, its loan is free again.
    withdrawn = Person("customer", email=email).send(f"/me/applications/{first.json()['id']}/withdraw", {})
    assert withdrawn.status_code == 200, withdrawn.content
    assert fetch_one("SELECT status FROM loan_buyouts WHERE application_id=%s", [first.json()["id"]])["status"] == "released"
    assert submit(email, body, amount=20000, files={}).status_code == 200


def test_a_case_node_closed_lets_its_loan_go_when_it_is_next_wanted(office):  # noqa: F811
    first = office.external()
    execute("UPDATE applications SET status='declined', state='declined' WHERE id=%s", [first.id])  # as Node leaves it: it knows nothing of loan_buyouts
    assert first.buyouts[0]["status"] == "active"
    second = office.external()
    assert (first.buyouts[0]["status"], second.buyouts[0]["status"]) == ("released", "active")


# --- own loans -------------------------------------------------------------


def own(token):
    return Client().get("/api/v1/own-loans", HTTP_AUTHORIZATION=f"Bearer {token}")


def test_own_loans_are_those_of_the_confirmed_contact_and_id(office):  # noqa: F811
    email = address()
    mine, _, _ = office.own_loan(email, amount=20000), office.own_loan(address()), office.own_loan(email, nrc="999999/99/1")
    office.own_loan(email, status="in_review")
    [loan] = own(start_draft(email)).json()["loans"]
    assert (loan["id"], loan["reference"], loan["originalAmount"], loan["monthlyRepayment"], loan["available"]) == (str(mine["id"]), mine["reference"], 20000, 1764.58, True)
    assert (loan["balance"], loan["settlementAmount"]) == (None, None)  # the LMS can't say yet, so nobody guesses
    submit(email, {"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(mine["id"])}]}, amount=20000, files={})
    [loan] = own(start_draft(email)).json()["loans"]
    assert loan["available"] is False and loan["unavailableReason"]


def test_own_loans_need_a_confirmed_contact_an_id_or_a_customers_sign_in(office):  # noqa: F811
    email = address()
    loan = office.own_loan(email)
    refused(own(start_draft(email, verified=False)), 409, "verification_required")
    refused(own(start_draft(email, nrc="")), 409, "identity_required")
    assert Client().get("/api/v1/own-loans").status_code == 401
    assert office.officer.read("/own-loans").status_code == 403
    assert [entry["id"] for entry in Person("customer", email=email).read("/own-loans").json()["loans"]] == [str(loan["id"])]
    assert Person("customer", email=address()).read("/own-loans").json()["loans"] == []


def test_the_same_id_written_differently_is_the_same_person(office):  # noqa: F811
    email = address()
    office.own_loan(email, nrc="123456-10-1")
    assert len(own(start_draft(email, nrc=NRC)).json()["loans"]) == 1


# --- D. with a top-up ------------------------------------------------------


def test_a_top_up_can_settle_both_kinds_of_loan(office):  # noqa: F811
    email = address()
    loan = office.own_loan(email)
    answer = submit(email, {"type": "BUYOUT_WITH_TOPUP", "loans": [{"kind": "internal", "loanId": str(loan["id"])}, external(settlement=40000)]}, amount=90000)
    assert answer.status_code == 200, answer.content
    assert sorted(row["kind"] for row in rows_of("loan_buyouts", answer.json()["id"])) == ["external", "internal"]
    refused(submit(purpose={"type": "BUYOUT_WITH_TOPUP", "loans": [{**external(), "kind": None}]}), 400, "invalid_loan")  # which kind it is can't be guessed


# --- E. non-performing accounts --------------------------------------------


def test_a_clearance_application_is_taken_in_with_its_letters_unverified(office, told):  # noqa: F811
    case = office.clearance(declared(), declared("Luapula Savings", "LS-20-3344", letter=False), amount=5000, tenure=6)
    first, second = case.accounts
    assert (first["institution"], first["source"], first["classification"], first["balance"], first["classified_on"].isoformat(), first["bureau"]) == ("Kafue Finance", "declared", "Written off", Decimal("7388.00"), day(-200), None)
    [letter] = case.letters
    assert (letter["account_id"], letter["status"], letter["reference_no"], letter["issuer"], letter["issued_on"].isoformat(), letter["cleared_on"].isoformat(), letter["verified_by"]) == (first["id"], "PENDING_VERIFICATION", "KF/CL/88", "Kafue Finance", day(-5), day(-9), None)
    assert row_of(letter["document_id"], "application_documents")["doc_type"] == "clearanceLetter"
    assert (case.row["status"], second["institution"]) == ("submitted", "Luapula Savings")
    assert case.needs() == ["letter_unverified", "letter_missing"]
    assert [kind for kind, *_ in told] == ["notify_staff"]


@pytest.mark.parametrize("change, status, code", [
    ({"institution": " "}, 400, "invalid_account"), ({"reference": "1"}, 400, "invalid_account"), ({"balance": "much"}, 400, "invalid_amount"), ({"classifiedOn": "FUTURE"}, 400, "invalid_date"),
    ({"letter": {"referenceNo": "A"}}, 400, "invalid_date"), ({"letter": {"issuedOn": "TODAY"}}, 400, "invalid_letter"), ({"letter": {"referenceNo": "A", "issuedOn": "FUTURE"}}, 400, "invalid_date")])
def test_an_account_or_letter_that_lacks_something_is_refused(office, change, status, code):  # noqa: F811
    when = {"FUTURE": day(1), "TODAY": day()}
    change = {key: {name: when.get(entry, entry) for name, entry in value.items()} if isinstance(value, dict) else when.get(value, value) for key, value in change.items()}
    refused(submit(purpose={"type": "NON_PERFORMING_ACCOUNT_CLEARANCE", "accounts": [declared(**change)]}, amount=5000, files={"npa.0.letter": PDF}), status, code)
    nothing_stored()


def test_a_letter_must_come_with_its_file_in_a_format_and_size_that_is_allowed(office):  # noqa: F811
    purpose = {"type": "NON_PERFORMING_ACCOUNT_CLEARANCE", "accounts": [declared()]}
    assert "Kafue Finance" in refused(submit(purpose=purpose, amount=5000, files={}), 400, "missing_documents")
    set_policy(clearanceLetters={"fileTypes": ["image/png"]})
    refused(submit(purpose=purpose, amount=5000), 400, "unsupported_type")
    set_policy(clearanceLetters={"maximumFileKb": 50})
    refused(submit(purpose=purpose, amount=5000, files={"npa.0.letter": PDF + b"%" * 60000}), 413, "file_too_large")
    refused(submit(purpose={**purpose, "accounts": []}, amount=5000), 400, "accounts_required")
    refused(submit(purpose={**purpose, "accounts": [declared(), declared("KAFUE FINANCE", "106 456 7579")]}, amount=5000), 400, "duplicate_account")


def test_a_loan_to_settle_a_non_performing_account_ties_the_two_together(office):  # noqa: F811
    case = office.external({**external("Kafue Finance", "1064567579", 7388, 0), "kind": "non_performing", "classification": "Written off", "classifiedOn": day(-90)}, purpose="NON_PERFORMING_ACCOUNT_BUYOUT", amount=7500, tenure=12, commitments="0")
    [buyout], [account] = case.buyouts, case.accounts
    assert (buyout["kind"], buyout["account_id"], account["institution"], account["classification"], account["balance"]) == ("non_performing", account["id"], "Kafue Finance", "Written off", Decimal("7388.00"))
    assert case.needs() == ["quotation_unverified", "risk_assessment_missing"]


# --- stored whole or not at all --------------------------------------------


def test_a_failure_while_saving_leaves_no_application_and_keeps_the_draft(office, monkeypatch):  # noqa: F811
    def broken(*args, **kwargs):
        raise RuntimeError("the database went away")
    monkeypatch.setattr(purpose_submission, "record_assessment", broken)
    email = address()
    token, client = start_draft(email, files={"buyout.0.quotation": PDF}), Client(raise_request_exception=False)
    assert submit(email, {"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external()]}, token=token, client=client).status_code == 500
    nothing_stored()
    assert kv.get(f"draft:{email}")["documents"]


def test_sending_the_same_submission_twice_files_it_once(office):  # noqa: F811
    email, key = address(), f"unit-{uuid.uuid4()}"
    purpose = {"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external()]}
    first = submit(email, purpose, submissionKey=key)
    again = submit(email, purpose, submissionKey=key)
    assert again.status_code == 200 and again.json()["duplicate"] is True and again.json()["id"] == first.json()["id"]
    assert len(fetch_all("SELECT id FROM loan_buyouts")) == 1
