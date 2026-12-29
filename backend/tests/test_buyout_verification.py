"""Checking what was stated: settlement figures, clearance letters, accounts on the credit report and their risk, and
changes to what a loan is for (applications/buyouts.py, non_performing.py)."""
from decimal import Decimal

import pytest

from applications import credit_pull, non_performing, own_loans
from applications.lms import LmsError
from applications.loan_purposes import get_policy
from applications.records import find_application
from core.json import dumps
from staff.db import execute, fetch_all, fetch_one
from .buyout_case import PDF, PNG, Person, audits_of, blobs, bureau_account, bureau_report, confirmation, day, declared, external, file_report, office, row_of, rows_of, set_policy, submit, told  # noqa: F401

pytestmark = pytest.mark.django_db


def refused(answer, status, code):
    assert (answer.status_code, answer.json().get("code")) == (status, code), answer.content
    return answer.json()["message"]


def ok(answer):
    assert answer.status_code == 200, answer.content
    return answer.json()


# --- settlement figures ----------------------------------------------------


def test_verified_figures_are_the_officers_not_the_applicants(office, told):  # noqa: F811
    case = office.external()
    told.clear()
    view = ok(case.verify(settlementAmount="64250.75", balance=64000, monthlyRepayment="2,950"))
    [buyout] = case.buyouts
    assert (buyout["verified_settlement"], buyout["verified_balance"], buyout["verified_repayment"], buyout["verification_status"]) == (Decimal("64250.75"), Decimal("64000.00"), Decimal("2950.00"), "VERIFIED")
    assert (buyout["stated_settlement"], str(buyout["verified_by"]), buyout["verified_by_name"], buyout["verification_note"]) == (Decimal("65000.00"), office.verifier.id, office.verifier.name, "Checked with the creditor by phone")
    # The whole decision is kept: what was stated, what was confirmed and how.
    [review] = rows_of("obligation_reviews", case.id)
    assert (review["subject"], review["from_status"], review["to_status"], str(review["officer_id"])) == ("buyout", "PENDING_VERIFICATION", "VERIFIED", office.verifier.id)
    assert review["detail"]["stated"] == {"settlement": 65000, "balance": 65000, "repayment": 3000} and review["detail"]["after"]["verifiedSettlement"] == 64250.75
    assert review["detail"]["confirmation"] == {"method": "phone", "contact": "Grace Phiri, settlements desk", "reference": None, "confirmedOn": day()}
    assert view["split"] == {"amount": 65000, "settlements": 64250.75, "deductions": [], "deductionsTotal": 0, "additionalFunds": 749.25, "complete": True, "usualCharges": 175,
        "problem": {"code": "settlement_surplus", "message": view["split"]["problem"]["message"]}}
    assert [message["headline"] for task, _, message in told if task == "customer_update"] == ["Your settlement quotation is verified"]


@pytest.mark.parametrize("change, code", [
    ({"settlementAmount": None}, "invalid_amount"), ({"settlementAmount": 0}, "invalid_amount"), ({"settlementAmount": -5}, "invalid_amount"), ({"balance": "unknown"}, "invalid_amount"), ({"monthlyRepayment": []}, "invalid_amount"),
    ({"confirmation": None}, "confirmation_required"), ({"confirmation": {"method": "letterhead", "contact": "the stamp"}}, "confirmation_required"), ({"confirmation": {"method": "phone", "contact": ""}}, "confirmation_required"),
    ({"confirmation": {"method": "phone", "contact": "Grace Phiri", "confirmedOn": "2999-01-01"}}, "invalid_date"), ({"comments": " "}, "reason_required"), ({"decision": "verified"}, "invalid_input"), ({"decision": None}, "invalid_input")])
def test_a_verification_needs_its_figures_comments_and_the_creditors_own_word(office, change, code):  # noqa: F811
    case = office.external()
    refused(case.verify(**change), 400, code)
    assert case.buyouts[0]["verification_status"] == "PENDING_VERIFICATION" and rows_of("obligation_reviews", case.id) == []


def test_the_policy_can_do_without_the_creditors_confirmation(office):  # noqa: F811
    set_policy(buyouts={"requireCreditorConfirmation": False})
    case = office.external()
    ok(case.verify(confirmation=None))
    assert rows_of("obligation_reviews", case.id)[0]["detail"]["confirmation"] is None


@pytest.mark.parametrize("decision, needed", [("REJECTED", "quotation_rejected"), ("MORE_INFORMATION_REQUIRED", "quotation_more_information"), ("EXPIRED", "quotation_expired")])
def test_a_quotation_that_isnt_accepted_leaves_no_figures_and_asks_the_applicant(office, told, decision, needed):  # noqa: F811
    case = office.external().verified()
    told.clear()
    ok(case.verify(decision=decision, comments="The account number differs"))
    [buyout] = case.buyouts
    assert buyout["verification_status"] == decision and [buyout[key] for key in ("verified_settlement", "verified_balance", "verified_repayment")] == [None] * 3
    assert case.needs() == [needed]
    # The applicant is told what to do, never why in the officer's words.
    [message] = [message for task, _, message in told if task == "customer_update"]
    assert "Zambezi Bank" in message["body"] and "account number differs" not in str(message)
    # A new quotation starts the check again, and the earlier one stays on file.
    first = buyout["quotation_document_id"]
    view = ok(case.applicant.upload(f"/me/applications/{case.id}/buyouts/{buyout['id']}/quotation", quotationIssuedOn=day(), settlementAmount="64000", quotationExpiresOn=day(9)))
    assert view["loans"][0]["verification"] == "PENDING_VERIFICATION" and view["loans"][0]["statedSettlement"] == 64000
    assert case.buyouts[0]["quotation_document_id"] != first and row_of(first, "application_documents") is not None
    assert case.needs() == ["quotation_unverified"]
    [audit] = audits_of(case.id, "quotation_uploaded")
    assert audit["detail"]["before"]["verificationStatus"] == decision and audit["detail"]["after"]["statedSettlement"] == 64000


def test_a_verified_quotation_runs_out_and_cant_be_used_until_replaced(office):  # noqa: F811
    case = office.external().verified()
    refused(case.applicant.upload(f"/me/applications/{case.id}/buyouts/{case.buyouts[0]['id']}/quotation", quotationIssuedOn=day()), 409, "already_verified")
    execute("UPDATE loan_buyouts SET quotation_expires_on=%s", [day(-1)])
    view = case.view()
    assert view["buyouts"][0]["verification"]["status"] == "EXPIRED" and case.needs() == ["quotation_expired"]
    refused(case.verify(), 409, "quotation_expired")
    refused(case.to_approval().approve(), 409, "obligations_open")


def test_our_own_loans_are_verified_against_what_the_lms_shows(office):  # noqa: F811
    email = "own@unit.test"
    loan = office.own_loan(email)
    case = office.file({"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}, email=email, amount=20000, files={}).taken()
    path = case.path(f"/buyouts/{case.buyouts[0]['id']}")
    figures = {"settlementAmount": 19000, "balance": 18500, "monthlyRepayment": 1764.58}
    assert case.needs() == ["figures_missing"]
    refused(case.verify(**figures), 409, "figures_missing")
    # Someone reads them in the LMS, and somebody else checks them there.
    refused(office.officer.send(path + "/figures", {**figures, "reference": ""}, method="put"), 400, "reference_required")
    ok(office.officer.send(path + "/figures", {**figures, "reference": "LN-1 statement"}, method="put"))
    assert case.needs() == ["figures_unverified"]
    refused(case.verify(**{**figures, "settlementAmount": 18999}), 409, "figures_differ")
    ok(case.verify(**figures, confirmation=None))
    assert case.buyouts[0]["verified_settlement"] == Decimal("19000.00") and case.needs() == []
    # Our own loan has no quotation to upload.
    refused(office.officer.upload(path + "/quotation", quotationIssuedOn=day()), 409, "invalid_state")
    refused(office.officer.send(case.path("/buyouts/nope/figures"), figures, method="put"), 404, "not_found")


def test_whoever_recorded_our_figures_cant_verify_them(office):  # noqa: F811
    email = "own2@unit.test"
    loan = office.own_loan(email)
    case = office.file({"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}, email=email, amount=20000, files={})
    figures = {"settlementAmount": 19000, "balance": 18500, "monthlyRepayment": 1764.58}
    ok(office.admin.send(case.path(f"/buyouts/{case.buyouts[0]['id']}/figures"), {**figures, "reference": "LN-1 statement"}, method="put"))
    refused(case.verify(person=office.admin, **figures), 403, "four_eyes")  # an administrator included


def test_the_lms_itself_is_asked_again_when_it_can_answer(office, monkeypatch):  # noqa: F811
    set_policy(lms={"balanceMethod": "/balance"})
    owed = {"outstanding_balance": 18500, "settlement_amount": 19000, "monthly_repayment": 1764.58}
    monkeypatch.setattr(own_loans, "get_lms", lambda: type("Lms", (), {"request": lambda self, path, params=None: {"message": dict(owed)}})())
    email = "own3@unit.test"
    loan = office.own_loan(email)
    case = office.file({"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}, email=email, amount=20000, files={})
    figures = {"settlementAmount": 19000, "balance": 18500, "monthlyRepayment": 1764.58}
    owed["settlement_amount"] = 19400  # interest since it was submitted
    refused(case.verify(**figures), 409, "figures_differ")
    ok(case.verify(**{**figures, "settlementAmount": 19400}))
    assert case.buyouts[0]["recorded"]["settlement"] == 19400

    def down(self, path, params=None):
        raise LmsError("no answer")
    monkeypatch.setattr(own_loans, "get_lms", lambda: type("Lms", (), {"request": down})())
    refused(case.verify(**figures), 503, "lms_unavailable")


# --- the credit report -----------------------------------------------------


def account(status, balance=100.0):
    row = non_performing.account_row(bureau_account(status, balance))
    return non_performing.classify(row)


@pytest.mark.parametrize("status, category", [("CURRENT", "performing"), ("ACCOUNT ACTIVE", "performing"), ("ACCOUNT CLOSED", "settled"), ("EARLY SETTLEMENT", "settled"), ("WRITTEN OFF", "written_off"), ("Write-off", "written_off"), ("CHARGE OFF", "written_off"),
    ("RESTRUCTURED", "restructured"), ("RE-STRUCTURED LOAN", "restructured"), ("DEFAULT", "non_performing"), ("LOSS", "non_performing"), ("", "non_performing"), (None, "non_performing")])
def test_every_account_is_classified_and_an_unknown_status_isnt_taken_as_good(status, category):
    assert account(status) == category


def test_accounts_that_need_clearing_are_copied_and_the_report_is_never_changed(office):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).taken()
    stored = file_report(case.id, [bureau_account(), bureau_account("CURRENT", 900, "201XXXX111"), bureau_account("ACCOUNT CLOSED", 0, "202XXXX222"), bureau_account("DEFAULT", 1200, "203XXXX333")])
    view = ok(office.officer.send(case.path("/non-performing-accounts")))
    assert [(entry["accountReference"], entry["classification"], entry["category"], entry["balance"], entry["standing"], entry["source"], entry["institution"]) for entry in view["accounts"]] == [
        ("106XXXX579", "WRITTEN OFF", "written_off", 7388, "UNRESOLVED", "bureau", None), ("203XXXX333", "DEFAULT", "non_performing", 1200, "UNRESOLVED", "bureau", None)]
    assert row_of(stored["id"], "crb_reports") == stored
    # Looking again finds nothing new, and adds nothing.
    ok(office.officer.send(case.path("/non-performing-accounts")))
    assert len(case.accounts) == 2 and [audit["detail"]["found"] for audit in audits_of(case.id, "bureau_accounts_checked")] == [2, 0]


def test_a_later_report_is_kept_beside_the_original(office):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).taken()
    first = file_report(case.id, [bureau_account()])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    second = file_report(case.id, [bureau_account("ACCOUNT CLOSED", 0)])
    execute("UPDATE crb_reports SET created_at=now() + interval '1 second' WHERE id=%s", [second["id"]])
    view = ok(office.officer.send(case.path("/non-performing-accounts")))
    [entry] = view["accounts"]
    assert (entry["classification"], entry["balance"], entry["crbReportId"], entry["standing"]) == ("WRITTEN OFF", 7388, str(first["id"]), "UPDATED_AT_BUREAU")
    assert (entry["latest"]["classification"], entry["latest"]["category"], entry["latest"]["reportId"]) == ("ACCOUNT CLOSED", "settled", str(second["id"]))
    assert view["requirements"] == []


def test_an_account_missing_from_a_later_report_still_needs_clearing(office):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).taken()
    file_report(case.id, [bureau_account()])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    later = file_report(case.id, [bureau_account("CURRENT", 900, "201XXXX111")])
    execute("UPDATE crb_reports SET created_at=now() + interval '1 second' WHERE id=%s", [later["id"]])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    assert case.needs() == ["letter_missing"]


def test_a_report_about_someone_else_says_nothing_about_the_applicant(office):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).taken()
    built = bureau_report([bureau_account()], nrc="999999/99/9")
    report = {**built["report"], "identity": {"mismatch": True, "requested": "123456/10/1", "returned": "999999/99/9"}}
    execute("INSERT INTO crb_reports (application_id, provider, score, report) VALUES (%s, 'product109', NULL, %s::jsonb)", [case.id, dumps(report)])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    assert case.accounts == []


def test_the_policy_says_which_accounts_need_clearing(office):  # noqa: F811
    set_policy(nonPerforming={"treatment": {"non_performing": "ignore", "restructured": "ignore"}, "minimumBalance": 1000})
    case = office.file(None, amount=5000, tenure=6).taken()
    file_report(case.id, [bureau_account(), bureau_account("WRITTEN OFF", 999.99, "204XXXX444"), bureau_account("DEFAULT", 5000, "203XXXX333")])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    assert [entry["account_reference"] for entry in case.accounts] == ["106XXXX579"]


def test_an_account_the_applicant_declared_is_recognised_on_the_report(office):  # noqa: F811
    case = office.clearance(amount=5000, tenure=6).taken()  # Kafue Finance, 1064567579
    report = file_report(case.id, [bureau_account()])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    [entry] = case.accounts
    assert (entry["institution"], entry["account_reference"], entry["source"], entry["classification"], entry["category"], entry["crb_report_id"]) == ("Kafue Finance", "1064567579", "declared", "WRITTEN OFF", "written_off", report["id"])
    assert entry["bureau"]["accountRef"] == "106XXXX579" and case.letters[0]["account_id"] == entry["id"]


@pytest.mark.parametrize("masked, full, same", [("106XXXX579", "1064567579", True), ("106XXXX579", "106-456-7579", True), ("106XXXX579", "1064567570", False), ("106XXXX579", "10645675790", False), ("XXXXXXXX79", "1064567579", False), ("X579", "1579", False), (None, "1064567579", False), ("106XXXX579", None, False)])
def test_a_masked_number_matches_only_a_number_that_could_be_it(masked, full, same):
    assert non_performing.same_account(masked, full) is same


def test_a_new_credit_check_flags_the_accounts_and_tells_the_applicant(office, told, monkeypatch):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).taken()
    application = find_application(case.id)
    file_report(case.id, [bureau_account()])
    told.clear()
    credit_pull.note_bureau_accounts(application)
    assert len(case.accounts) == 1 and case.row["status"] == application["status"]  # flagged, not rejected
    update = next(message for task, _, message in told if task == "customer_update")
    assert "clearance letter" in update["body"] and "stays open" in update["body"]
    # A fault here never loses the credit check itself.
    monkeypatch.setattr("applications.obligation_notices.record_reported", lambda *args: 1 / 0)
    credit_pull.note_bureau_accounts(application)
    assert fetch_one("SELECT source, message FROM error_reports ORDER BY id DESC LIMIT 1")["source"] == "crb"


def test_while_switched_off_a_report_flags_nothing(office):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).taken()
    file_report(case.id, [bureau_account()])
    execute("UPDATE settings SET value = value || '{\"enabled\": false}'::jsonb WHERE key='loanPurposes'")
    assert get_policy()["enabled"] is False
    credit_pull.note_bureau_accounts(find_application(case.id))
    refused(office.officer.send(case.path("/non-performing-accounts")), 409, "purpose_unavailable")
    assert case.accounts == []
    assert case.to_approval().approve().status_code == 200


# --- clearance letters -----------------------------------------------------


def test_a_letter_counts_only_once_verified_with_its_issuer(office, told):  # noqa: F811
    case = office.clearance(amount=5000, tenure=6)
    told.clear()
    refused(case.judge_letter(confirmation=None), 400, "confirmation_required")
    view = ok(case.judge_letter())
    [letter] = case.letters
    assert (letter["status"], str(letter["verified_by"]), letter["verified_by_name"], letter["expires_on"].isoformat()) == ("VERIFIED", office.verifier.id, office.verifier.name, day(85))  # 90 days from its date
    assert view["accounts"][0]["standing"] == "CLEARED" and view["requirements"] == []
    assert case.row["status"] == "submitted" and case.row["approved_amount"] is None  # verified is not approved
    assert "isn’t an approval" in next(message["body"] for task, _, message in told if task == "customer_update")


@pytest.mark.parametrize("decision, needed, standing", [("REJECTED", "letter_rejected", "LETTER_REJECTED"), ("MORE_INFORMATION_REQUIRED", "letter_more_information", "LETTER_MORE_INFORMATION_REQUIRED"), ("EXPIRED", "letter_expired", "LETTER_EXPIRED")])
def test_a_letter_that_isnt_accepted_can_be_replaced_and_stays_on_file(office, decision, needed, standing):  # noqa: F811
    case = office.clearance(amount=5000, tenure=6)
    ok(case.judge_letter(decision, comments="The issuer has no record of it", confirmation=None))
    view = case.view()
    assert view["accounts"][0]["standing"] == standing and [need["code"] for need in view["requirements"]] == [needed]
    refused(case.to_approval().approve(), 409, "obligations_open")
    path = f"/me/applications/{case.id}/non-performing-accounts/{case.accounts[0]['id']}/letters"
    mine = ok(case.applicant.upload(path, referenceNo="KF/CL/99", issuedOn=day(-1), clearedOn=day(-9)))
    assert (mine["accounts"][0]["letter"]["status"], mine["accounts"][0]["letter"]["referenceNo"]) == ("PENDING_VERIFICATION", "KF/CL/99")
    assert "no record" not in str(mine)
    # The old letter can't be decided again, and both are in the history.
    refused(case.judge_letter(index=0), 409, "replaced")
    assert [letter["status"] for letter in case.letters] == [decision, "PENDING_VERIFICATION"]
    [audit] = audits_of(case.id, "clearance_letter_replaced")
    assert audit["detail"]["replaces"] == str(case.letters[0]["id"])


def test_a_verified_letter_cant_be_replaced_and_runs_out(office):  # noqa: F811
    case = office.clearance(amount=5000, tenure=6)
    ok(case.judge_letter())
    path = f"/me/applications/{case.id}/non-performing-accounts/{case.accounts[0]['id']}/letters"
    refused(case.applicant.upload(path, referenceNo="KF/CL/99", issuedOn=day(-1), clearedOn=day(-9)), 409, "already_verified")
    execute("UPDATE clearance_letters SET expires_on=%s", [day(-1)])
    assert case.needs() == ["letter_expired"]
    assert case.applicant.upload(path, referenceNo="KF/CL/99", issuedOn=day(-1), clearedOn=day(-9)).status_code == 200


def test_a_letter_too_old_for_the_policy_cant_be_verified(office):  # noqa: F811
    old = {"issuer": "Kafue Finance", "referenceNo": "KF/1", "issuedOn": day(-91), "clearedOn": day(-95)}
    case = office.clearance(declared(letter=old), amount=5000, tenure=6)
    refused(case.judge_letter(), 409, "letter_expired")
    set_policy(clearanceLetters={"validityDays": None})
    refused(case.judge_letter(), 409, "letter_expired")  # a case keeps the rules it was filed under
    case.under_current_rules()
    ok(case.judge_letter())
    assert case.letters[0]["expires_on"] is None


def test_each_account_needs_its_own_letter(office):  # noqa: F811
    case = office.clearance(declared(), declared("Luapula Savings", "LS-20-3344"), amount=5000, tenure=6)
    ok(case.judge_letter(index=0))
    view = case.view()
    assert [entry["standing"] for entry in view["accounts"]] == ["CLEARED", "LETTER_PENDING_VERIFICATION"]
    refused(case.to_approval().approve(), 409, "obligations_open")


@pytest.mark.parametrize("data, name, code", [(b"MZ\x90\x00 an executable", "letter.pdf", "unsupported_type"), (b"<html><script>1</script></html>", "letter.html", "unsupported_type"), (b"PK\x03\x04 a zip", "letter.docx", "unsupported_type"), (b"", "letter.pdf", None)])
def test_only_the_allowed_files_are_taken_by_their_content(office, data, name, code, blobs):  # noqa: F811
    case = office.clearance(declared(letter=False), amount=5000, tenure=6)
    kept = {path for path in blobs.rglob("*") if path.is_file()}
    answer = case.applicant.upload(f"/me/applications/{case.id}/non-performing-accounts/{case.accounts[0]['id']}/letters", data=data, name=name, referenceNo="A-1", issuedOn=day(-1), clearedOn=day(-2))
    assert answer.status_code == 400 and (code is None or answer.json()["code"] == code), answer.content
    assert case.letters == [] and {path for path in blobs.rglob("*") if path.is_file()} == kept


def test_a_refused_upload_leaves_neither_file_nor_document(office, blobs):  # noqa: F811
    set_policy(clearanceLetters={"maximumFileKb": 50, "fileTypes": ["application/pdf"]})
    case = office.clearance(declared(letter=False), amount=5000, tenure=6)
    path, kept = f"/me/applications/{case.id}/non-performing-accounts/{case.accounts[0]['id']}/letters", {path for path in blobs.rglob("*") if path.is_file()}
    documents = len(rows_of("application_documents", case.id))
    letter = {"referenceNo": "A-1", "issuedOn": day(-1), "clearedOn": day(-2)}
    refused(case.applicant.upload(path, data=PDF + b"%" * 60000, **letter), 413, "file_too_large")
    refused(case.applicant.upload(path, data=PNG, name="a.png", **letter), 400, "unsupported_type")
    refused(case.applicant.upload(path, **{**letter, "issuedOn": day(2)}), 400, "invalid_date")  # refused after the file was stored
    assert {path for path in blobs.rglob("*") if path.is_file()} == kept and len(rows_of("application_documents", case.id)) == documents
    assert audits_of(case.id, "clearance_letter_uploaded") == []


# --- risk ------------------------------------------------------------------


def test_an_officers_assessment_can_stand_in_for_a_letter_and_anothers_approval_is_still_needed(office):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).taken()
    file_report(case.id, [bureau_account()])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    path = case.path(f"/non-performing-accounts/{case.accounts[0]['id']}/assessment")
    refused(office.officer.send(path, {"outcome": "acceptable", "note": ""}), 400, "reason_required")
    refused(office.officer.send(path, {"outcome": "fine", "note": "Paid in 2024"}), 400, "invalid_input")
    ok(office.officer.send(path, {"outcome": "unacceptable", "note": "Still disputed"}))
    assert case.needs() == ["risk_unacceptable"]
    view = ok(office.officer.send(path, {"outcome": "acceptable", "note": "Settled in court in 2025"}))
    assert view["accounts"][0]["standing"] == "ASSESSED" and case.needs() == []
    assert [(review["from_status"], review["to_status"]) for review in rows_of("obligation_reviews", case.id)] == [(None, "unacceptable"), ("unacceptable", "acceptable")]
    case.to_approval()
    refused(case.approve(office.officer), 403, "four_eyes")
    assert case.approve().status_code == 200


def test_a_loan_for_a_non_performing_account_needs_acceptance_and_a_risk_assessment(office):  # noqa: F811
    case = office.external({**external("Kafue Finance", "1064567579", 7388, 0), "kind": "non_performing"}, purpose="NON_PERFORMING_ACCOUNT_BUYOUT", amount=7400, tenure=12, commitments="0").taken()
    refused(case.verify(creditorAccepts=False), 400, "acceptance_required")
    ok(case.verify())
    assert case.buyouts[0]["creditor_accepts"] is True and case.needs() == ["risk_assessment_missing"]
    ok(office.officer.send(case.path(f"/non-performing-accounts/{case.accounts[0]['id']}/assessment"), {"outcome": "unacceptable", "note": "Two other defaults"}))
    assert case.needs() == ["risk_unacceptable"]
    ok(office.officer.send(case.path(f"/non-performing-accounts/{case.accounts[0]['id']}/assessment"), {"outcome": "acceptable", "note": "One default, employed since"}))
    assert case.needs() == [] and case.view()["accounts"][0]["standing"] == "BEING_SETTLED"


# --- changing what a loan is for -------------------------------------------


def test_an_officer_can_change_the_purpose_before_anyone_recommends(office):  # noqa: F811
    case = office.external().taken()
    refused(office.officer.send(case.path("/purpose"), {"purpose": "BUYOUT_WITH_TOPUP"}, method="put"), 400, "reason_required")
    refused(office.officer.send(case.path("/purpose"), {"purpose": "EXTERNAL_LOAN_BUYOUT", "reason": "the same"}, method="put"), 409, "invalid_state")
    refused(office.officer.send(case.path("/purpose"), {"purpose": "NORMAL_LOAN", "reason": "Changed their mind"}, method="put"), 409, "loans_remain")
    view = ok(office.officer.send(case.path("/purpose"), {"purpose": "BUYOUT_WITH_TOPUP", "reason": "Asked to borrow more"}, method="put"))
    assert view["purpose"] == "BUYOUT_WITH_TOPUP"
    [audit] = audits_of(case.id, "purpose_changed")
    assert audit["detail"] == {"reference": case.row["reference"], "before": {"purpose": "EXTERNAL_LOAN_BUYOUT", "reason": None}, "after": {"purpose": "BUYOUT_WITH_TOPUP", "reason": "Asked to borrow more"}}
    [purpose] = rows_of("application_purposes", case.id, "application_id")
    assert (str(purpose["set_by"]), purpose["stated"]) == (office.officer.id, {"income": 25000, "commitments": 3000})  # what the applicant said is kept
    case.to_approval()
    refused(office.admin.send(case.path("/purpose"), {"purpose": "EXTERNAL_LOAN_BUYOUT", "reason": "Too late"}, method="put"), 409, "invalid_state")


def test_loans_are_added_and_taken_off_with_a_reason(office):  # noqa: F811
    case = office.external().taken()
    ok(office.officer.send(case.path("/buyouts"), external("Copperbelt Credit", "CC-77001", 500, 100)))
    assert [(row["institution"], str(row["created_by"]) if row["created_by"] else None) for row in case.buyouts] == [("Zambezi Bank", None), ("Copperbelt Credit", office.officer.id)]
    assert case.needs() == ["quotation_unverified", "quotation_missing"]
    added = case.buyouts[1]["id"]
    refused(office.officer.send(case.path(f"/buyouts/{added}/release"), {"reason": ""}), 400, "reason_required")
    ok(office.officer.send(case.path(f"/buyouts/{added}/release"), {"reason": "Paid off already"}))
    refused(office.officer.send(case.path(f"/buyouts/{added}/release"), {"reason": "Paid off already"}), 409, "invalid_state")
    assert row_of(added, "loan_buyouts")["status"] == "released" and len(case.view()["buyouts"]) == 1
    refused(office.officer.send(case.path("/buyouts"), external()), 409, "loan_in_use")
    refused(office.officer.send(case.path("/buyouts"), {"kind": "internal", "loanId": str(office.own_loan("other@unit.test")["id"])}), 400, "invalid_loan")
    assert [audit["action"] for audit in audits_of(case.id) if "buyout" in audit["action"]] == ["application.buyout_added", "application.buyout_released"]
    normal = office.file(None, amount=5000, tenure=6).taken()
    refused(office.officer.send(normal.path("/buyouts"), external("Other", "OT-1234")), 409, "invalid_state")


def test_an_officer_adding_our_own_loan_finds_only_the_applicants(office):  # noqa: F811
    email = "mine@unit.test"
    first, second, other = office.own_loan(email), office.own_loan(email, amount=3000), office.own_loan("other@unit.test", nrc="999999/99/1")
    case = office.file({"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(first["id"])}]}, email=email, amount=25000, files={}).taken()
    refused(office.officer.send(case.path("/buyouts"), {"loanId": str(other["id"])}), 400, "loan_not_found")
    ok(office.officer.send(case.path("/buyouts"), {"loanId": str(second["id"])}))
    assert {str(row["facility_application_id"]) for row in case.buyouts} == {str(first["id"]), str(second["id"])}


def test_an_officer_sees_which_of_our_loans_can_be_added(office):  # noqa: F811
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").taken()
    mine, _ = office.own_loan(case.row["applicant_email"]), office.own_loan("other@unit.test")
    [loan] = ok(office.officer.read(case.path("/own-loans")))["loans"]
    assert (loan["id"], loan["available"], loan["balance"]) == (str(mine["id"]), True, None) and "borrower" not in loan
    ok(office.officer.send(case.path("/buyouts"), {"kind": "internal", "loanId": loan["id"]}))
    assert ok(office.officer.read(case.path("/own-loans")))["loans"][0]["available"] is False
    assert case.applicant.read(case.path("/own-loans")).status_code == 403


def test_staff_can_declare_an_account_once(office):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).taken()
    ok(office.officer.send(case.path("/non-performing-accounts"), declared(letter=False)))
    refused(office.officer.send(case.path("/non-performing-accounts"), declared("kafue finance", "106 4567579", letter=False)), 409, "account_exists")
    assert case.needs() == ["letter_missing"] and [audit["action"] for audit in audits_of(case.id, "bureau_account_added")] == ["application.bureau_account_added"]


def test_a_letter_names_the_lender_the_bureau_left_out_and_never_overwrites_it(office):  # noqa: F811
    case = office.file(None, amount=5000, tenure=6).taken()
    file_report(case.id, [bureau_account()])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    path = case.path(f"/non-performing-accounts/{case.accounts[0]['id']}/letters")
    ok(office.officer.upload(path, referenceNo="KF/1", issuedOn=day(-3), clearedOn=day(-4), institution="Kafue Finance", classifiedOn=day(-100)))
    ok(office.officer.upload(path, referenceNo="KF/2", issuedOn=day(-3), clearedOn=day(-4), institution="Somebody Else"))
    [entry] = case.accounts
    assert (entry["institution"], entry["classified_on"].isoformat(), entry["classification"], entry["balance"]) == ("Kafue Finance", day(-100), "WRITTEN OFF", Decimal("7388.00"))
    refused(case.judge_letter(person=office.officer), 403, "forbidden")
    ok(case.judge_letter())


def test_a_closed_case_takes_nothing_more(office):  # noqa: F811
    case = office.clearance(amount=5000, tenure=6)
    account = case.accounts[0]["id"]
    assert case.applicant.send(f"/me/applications/{case.id}/withdraw", {}).status_code == 200
    refused(case.applicant.upload(f"/me/applications/{case.id}/non-performing-accounts/{account}/letters", referenceNo="A-1", issuedOn=day(-1), clearedOn=day(-2)), 409, "invalid_state")
    refused(case.judge_letter(), 409, "invalid_state")
    assert ok(case.applicant.read(f"/me/applications/{case.id}/obligations"))["needed"] == []


def test_the_history_can_be_read_in_order(office):  # noqa: F811
    case = office.clearance(amount=5000, tenure=6)
    ok(case.judge_letter("MORE_INFORMATION_REQUIRED", comments="Page two is missing"))
    ok(case.judge_letter("REJECTED", comments="The issuer disowns it"))
    assert [(review["fromStatus"], review["toStatus"], review["comments"], review["officerName"]) for review in case.view()["reviews"]] == [
        ("PENDING_VERIFICATION", "MORE_INFORMATION_REQUIRED", "Page two is missing", office.verifier.name), ("MORE_INFORMATION_REQUIRED", "REJECTED", "The issuer disowns it", office.verifier.name)]
    events = fetch_all("SELECT message FROM application_events WHERE application_id=%s AND type='clearance_letter' ORDER BY id", [case.id])
    assert len(events) == 2
