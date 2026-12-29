"""Who may see and do what with buyouts and clearance letters, and what happens when two people do it at once.

The race tests use real threads and committed rows, as tests/test_draft_concurrency.py does."""
import re
import uuid
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.test import Client

from applications import obligation_routes, obligations, settlements
from staff.db import execute, fetch_all, fetch_one
from .buyout_case import Person, audits_of, blobs, bureau_account, day, declared, external, file_report, new_role, office, row_of, rows_of, set_policy, submit, told  # noqa: F401
from .test_draft_concurrency import together

ANY = str(uuid.uuid4())
# Every route for staff, with the permissions that open it. Anyone else is refused before anything is looked up.
STAFF_ROUTES = [
    ("get", "/obligations", {"cases.work", "obligations.verify", "cases.decide", "cases.disburse"}), ("put", "/purpose", {"cases.work"}), ("post", "/buyouts", {"cases.work"}), ("post", f"/buyouts/{ANY}/quotation", {"cases.work", "cases.disburse"}),
    ("put", f"/buyouts/{ANY}/figures", {"cases.work", "cases.disburse"}), ("post", f"/buyouts/{ANY}/decision", {"obligations.verify"}), ("post", f"/buyouts/{ANY}/release", {"cases.work"}), ("post", f"/buyouts/{ANY}/close", {"cases.disburse"}),
    ("post", "/non-performing-accounts", {"cases.work"}), ("post", f"/non-performing-accounts/{ANY}/letters", {"cases.work"}), ("post", f"/non-performing-accounts/{ANY}/assessment", {"cases.work"}), ("post", f"/clearance-letters/{ANY}/decision", {"obligations.verify"}),
    ("get", "/own-loans", {"cases.work"}), ("get", "/affordability", {"cases.work", "obligations.verify", "cases.decide"}), ("post", "/settlements", {"cases.disburse"}), ("post", f"/settlements/{ANY}/documents", {"cases.disburse"}), ("post", f"/settlements/{ANY}/confirm", {"cases.disburse"}),
    ("post", f"/settlements/{ANY}/fail", {"cases.disburse"}), ("post", f"/settlements/{ANY}/reconcile", {"cases.disburse"}), ("post", "/policy", {"cases.decide"}), ("post", "/reapprovals", {"cases.work", "cases.disburse"}),
    ("post", f"/reapprovals/{ANY}/decision", {"cases.decide"}), ("post", "/reopen-approval", {"cases.decide"}), ("post", "/lms/bookings", {"cases.disburse"}), ("post", f"/lms/bookings/{ANY}/decision", {"cases.disburse"})]
APPLICANT_ROUTES = [("post", f"/reapprovals/{ANY}/answer"), ("get", "/obligations"), ("post", f"/buyouts/{ANY}/quotation"), ("post", f"/non-performing-accounts/{ANY}/letters")]


def call(person, method, path):
    return person.read(path) if method == "get" else person.send(path, {"x": 1}, method=method)


def refused(answer, status, code):
    assert (answer.status_code, answer.json().get("code")) == (status, code), answer.content


def ok(answer):
    assert answer.status_code == 200, answer.content
    return answer.json()


def test_the_lists_above_are_every_route():
    staff = {(method.lower(), re.sub(r":\w+", ANY, path.replace("/applications/:id", ""))) for method, path, _ in obligation_routes.ROUTES if path.startswith("/applications")}
    assert staff == {(method, path) for method, path, _ in STAFF_ROUTES} and len(obligation_routes.ROUTES) == len(STAFF_ROUTES) + len(APPLICANT_ROUTES)


@pytest.mark.django_db
def test_each_route_opens_only_to_the_permissions_it_names(office):  # noqa: F811
    case = office.external()
    people = {permission: Person(new_role(f"only_{permission.replace('.', '_')}", [permission])) for permission in ("cases.work", "cases.recommend", "cases.decide", "cases.disburse", "obligations.verify", "offers.issue", "reports.team", "applications.note")}
    customer, partner, nobody = case.applicant, Person("partner_staff"), Client()
    for method, path, allowed in STAFF_ROUTES:
        for permission, person in people.items():
            answer = call(person, method, case.path(path))
            # Past this door there are others: the case must be one they can see, at their stage and taken by them.
            closed = answer.status_code == 403 and answer.json()["code"] == "forbidden"
            assert closed == (permission not in allowed), (method, path, permission, answer.status_code, answer.content)
        for outsider in (customer, partner):
            assert call(outsider, method, case.path(path)).status_code == 403, (method, path)
        assert nobody.generic(method.upper(), f"/api/v1{case.path(path)}", data="{}", content_type="application/json").status_code == 401
    for method, path in APPLICANT_ROUTES:
        assert call(office.admin, method, f"/me/applications/{case.id}{path}").status_code == 403
        assert nobody.generic(method.upper(), f"/api/v1/me/applications/{case.id}{path}", data="{}", content_type="application/json").status_code == 401


@pytest.mark.django_db
def test_approving_doesnt_come_with_verifying_and_verifying_doesnt_come_with_approving(office):  # noqa: F811
    case = office.external()
    for person in (office.officer, office.approver, office.payer):
        refused(case.verify(person=person), 403, "forbidden")
    ok(case.verify())
    case.to_approval()
    assert case.approve(office.verifier).status_code == 403
    assert case.pay(person=office.verifier).status_code == 403
    assert case.row["status"] == "pending_approval"


@pytest.mark.django_db
def test_no_built_in_role_but_the_administrator_can_verify():
    from core.roles import roles_with
    assert roles_with("obligations.verify") == ["admin"]


@pytest.mark.django_db
def test_a_verification_officer_sees_only_the_cases_with_something_to_verify(office):  # noqa: F811
    plain, buyout, clearance = office.file(None, amount=5000, tenure=6), office.external(), office.clearance(amount=5000, tenure=6)
    for case, status in ((plain, 404), (buyout, 200), (clearance, 200)):
        assert office.verifier.read(case.path("/obligations")).status_code == status
    # The letter itself can be opened, and that it was opened is recorded.
    letter = clearance.letters[0]["document_id"]
    answer = office.verifier.read(clearance.path(f"/documents/{letter}"))
    assert answer.status_code == 200 and answer["Cache-Control"] == "private, no-store" and answer.content.startswith(b"%PDF")
    assert audits_of(clearance.id, "document_viewed")[0]["detail"] == {"document": "Clearance letter, Kafue Finance"}
    # Someone who sees only their own branch doesn't see another's.
    execute("UPDATE applications SET branch_id='lusaka' WHERE id=%s", [buyout.id])
    elsewhere = Person("verification_officer", branch_id="ndola")
    assert elsewhere.read(buyout.path("/obligations")).status_code == 404
    refused(buyout.verify(person=elsewhere), 404, "not_found")


@pytest.mark.django_db
def test_an_applicant_reaches_only_their_own_application_and_documents(office):  # noqa: F811
    mine, theirs = office.clearance(amount=5000, tenure=6), office.clearance(declared("Luapula Savings", "LS-20-3344"), amount=5000, tenure=6)
    buyout = office.external()
    me = mine.applicant
    assert me.read(f"/me/applications/{theirs.id}/obligations").status_code == 404
    assert me.read(f"/applications/{theirs.id}/documents/{theirs.letters[0]['document_id']}").status_code == 404
    letter = {"referenceNo": "A-1", "issuedOn": day(-1), "clearedOn": day(-2)}
    assert me.upload(f"/me/applications/{theirs.id}/non-performing-accounts/{theirs.accounts[0]['id']}/letters", **letter).status_code == 404
    # Their account, or their loan, under my application is not found either.
    refused(me.upload(f"/me/applications/{mine.id}/non-performing-accounts/{theirs.accounts[0]['id']}/letters", **letter), 404, "not_found")
    refused(me.upload(f"/me/applications/{mine.id}/buyouts/{buyout.buyouts[0]['id']}/quotation", quotationIssuedOn=day()), 404, "not_found")
    assert len(theirs.letters) == 1 and len(mine.letters) == 1
    assert me.read(f"/applications/{mine.id}/documents/{mine.letters[0]['document_id']}").status_code == 200


@pytest.mark.django_db
def test_something_from_another_case_is_never_found_through_this_one(office):  # noqa: F811
    one, other = office.external().verified().accepted(), office.external(external("Other Bank", "OB-12345")).verified().accepted()
    clearance = office.clearance(amount=5000, tenure=6)
    payment = other.started()
    figures = {"decision": "VERIFIED", "comments": "Checked it", "settlementAmount": 1, "balance": 1, "monthlyRepayment": 1}
    refused(office.verifier.send(one.path(f"/buyouts/{other.buyouts[0]['id']}/decision"), figures), 404, "not_found")
    refused(office.verifier.send(one.path(f"/clearance-letters/{clearance.letters[0]['id']}/decision"), {"decision": "REJECTED", "comments": "Not ours"}), 404, "not_found")
    refused(office.payer.send(one.path("/settlements"), {"component": "settlement", "buyoutId": str(other.buyouts[0]["id"]), "idempotencyKey": uuid.uuid4().hex}), 404, "not_found")
    for rest, body in (("confirm", {"paymentReference": "BANK-1", "paymentDate": day()}), ("fail", {"outcome": "failed", "reason": "Not ours"})):
        refused(office.checker.send(one.path(f"/settlements/{payment}/{rest}"), body), 404, "not_found")
    refused(office.payer.upload(one.path(f"/settlements/{payment}/documents?kind=payment_proof")), 404, "not_found")
    refused(office.checker.send(one.path(f"/buyouts/{other.buyouts[0]['id']}/close"), {"reference": "GL-1", "note": "Not ours"}), 404, "not_found")
    assert row_of(payment, "loan_settlements")["status"] == "initiated"


@pytest.mark.django_db
def test_the_applicant_sees_their_progress_and_no_staff_notes(office):  # noqa: F811
    case = office.clearance(declared(), amount=5000, tenure=6)
    file_report(case.id, [bureau_account(), bureau_account("DEFAULT", 1200, "203XXXX333")])
    execute("UPDATE applications SET assigned_officer=%s, state_assignee=%s WHERE id=%s", [office.officer.id, office.officer.id, case.id])
    execute("UPDATE applications SET state='in_review', status='in_review' WHERE id=%s", [case.id])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    ok(office.officer.send(case.path(f"/non-performing-accounts/{case.accounts[1]['id']}/assessment"), {"outcome": "unacceptable", "note": "SECRET-RISK-NOTE"}))
    ok(case.judge_letter("REJECTED", comments="SECRET-OFFICER-COMMENT"))
    mine = ok(case.applicant.read(f"/me/applications/{case.id}/obligations"))
    said = str(mine)
    for hidden in ("SECRET", office.verifier.name, office.officer.name, "bureau", "crbReportId", "assessment", "reviews"):
        assert hidden not in said, hidden
    assert [need["kind"] for need in mine["needed"]] == ["letter_rejected"]
    assert mine["letterRules"] == {"maximumFileKb": 4608, "fileTypes": ["application/pdf", "image/jpeg", "image/png"], "validityDays": 90}
    # Nor do the application's own pages give them away.
    for path in (f"/me/applications/{case.id}", "/me/applications"):
        assert "SECRET" not in case.applicant.read(path).content.decode()


@pytest.mark.django_db
def test_whoever_only_pays_loans_out_isnt_shown_the_bureaus_data(office):  # noqa: F811
    case = office.external().verified().accepted()
    cashier = Person(new_role("cashier", ["cases.disburse"]))
    view = case.view(cashier)
    assert len(view["buyouts"]) == 1 and view["split"]["settlements"] == 65000
    assert (view["accounts"], view["affordability"], view["reviews"], view["assessments"]) == ([], None, [], [])
    assert cashier.read(case.path("/affordability")).status_code == 403


@pytest.mark.django_db
def test_payment_evidence_stays_with_staff(office):  # noqa: F811
    case = office.external().verified().accepted()
    case.settle()
    proof = case.payments[0]["proof_document_id"]
    assert case.applicant.read(f"/applications/{case.id}/documents/{proof}").status_code == 404
    assert str(proof) not in case.applicant.read(f"/me/applications/{case.id}").content.decode()
    assert office.checker.read(case.path(f"/documents/{proof}")).status_code == 200


@pytest.mark.django_db
def test_whoever_brought_the_case_in_or_recommended_it_verifies_nothing_on_it(office):  # noqa: F811
    case = office.external()
    execute("UPDATE applications SET sourced_by=%s WHERE id=%s", [office.verifier.id, case.id])
    refused(case.verify(), 403, "four_eyes")
    execute("UPDATE applications SET sourced_by=NULL WHERE id=%s", [case.id])
    execute("INSERT INTO appraisals (application_id, kind, verdict, rationale, officer_id, officer_name) VALUES (%s, 'recommendation', 'approve', 'x', %s, 'x')", [case.id, office.verifier.id])
    refused(case.verify(), 403, "four_eyes")


@pytest.mark.django_db
def test_whoever_uploads_a_letter_cant_verify_it(office):  # noqa: F811
    case = office.clearance(declared(letter=False), amount=5000, tenure=6)
    path = case.path(f"/non-performing-accounts/{case.accounts[0]['id']}")
    ok(office.admin.upload(path + "/letters", referenceNo="KF/1", issuedOn=day(-3), clearedOn=day(-4)))
    refused(case.judge_letter(person=office.admin), 403, "four_eyes")
    ok(case.judge_letter())


# --- audit -----------------------------------------------------------------


@pytest.mark.django_db
def test_the_audit_entry_and_the_change_are_kept_together_or_not_at_all(office, monkeypatch):  # noqa: F811
    case = office.external().verified().accepted()
    before, payer = audits_of(case.id), office.payer
    payer.raise_request_exception = False

    def broken(**kwargs):
        raise RuntimeError("the audit table is full")
    with monkeypatch.context() as patched:
        patched.setattr(obligation_routes, "record_audit", broken)
        assert case.pay().status_code == 500
    assert case.payments == [] and audits_of(case.id) == before
    ok(case.pay())
    [audit] = audits_of(case.id, "settlement_started")
    assert (str(audit["actor_id"]), audit["detail"]["reference"], audit["detail"]["after"]["amount"], audit["detail"]["after"]["status"]) == (payer.id, case.row["reference"], 65000, "initiated") and audit["at"]


@pytest.mark.django_db
def test_an_entry_says_what_changed_without_account_numbers(office):  # noqa: F811
    case = office.external()
    ok(case.verify(settlementAmount=64000))
    [audit] = audits_of(case.id, "settlement_verification")
    assert (audit["detail"]["before"]["verifiedSettlement"], audit["detail"]["after"]["verifiedSettlement"], audit["detail"]["decision"]) == (None, 64000, "VERIFIED")
    assert (audit["detail"]["before"]["verificationStatus"], audit["detail"]["after"]["verificationStatus"]) == ("PENDING_VERIFICATION", "VERIFIED")
    assert "ZB-100200" not in str(audits_of(case.id)) and "settlements@zambezi.test" not in str(audits_of(case.id))


@pytest.mark.django_db
def test_a_refusal_changes_nothing(office):  # noqa: F811
    case = office.external().verified().accepted()
    payment = case.started()
    kept = (case.row, case.buyouts, case.payments, audits_of(case.id), fetch_all("SELECT id FROM application_events WHERE application_id=%s", [case.id]))
    refused(case.confirm(payment), 409, "proof_missing")
    refused(case.close(), 409, "settlement_incomplete")
    refused(case.pay("top_up"), 409, "settlement_incomplete")
    refused(case.verify(), 409, "settlement_started")
    assert kept == (case.row, case.buyouts, case.payments, audits_of(case.id), fetch_all("SELECT id FROM application_events WHERE application_id=%s", [case.id]))


# --- the database's own rules ----------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("change", ["kind='gift'", "status='maybe'", "verification_status='FINE'", "verified_settlement=-1", "stated_balance=-1", "verification_status='VERIFIED'"])
def test_the_database_refuses_what_makes_no_sense(office, change):  # noqa: F811
    from django.db import IntegrityError
    case = office.external()
    with pytest.raises(IntegrityError), transaction.atomic():
        execute(f"UPDATE loan_buyouts SET {change} WHERE application_id=%s", [case.id])


@pytest.mark.django_db
def test_the_database_allows_one_live_payment_for_each_creditor_and_one_top_up(office):  # noqa: F811
    from django.db import IntegrityError
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified().accepted()
    payment, insert = case.started(), "INSERT INTO loan_settlements (application_id, buyout_id, component, status, idempotency_key, amount, beneficiary) VALUES (%s, %s, %s, 'initiated', %s, 1, 'x')"
    with pytest.raises(IntegrityError, match="loan_settlements_in_flight_key"), transaction.atomic():
        execute(insert, [case.id, case.buyouts[0]["id"], "settlement", uuid.uuid4().hex])
    with pytest.raises(IntegrityError, match="loan_settlements_within_amount_check"), transaction.atomic():
        execute("UPDATE loan_settlements SET confirmed_amount=65000.01 WHERE id=%s", [payment])
    case.prove(payment)
    ok(case.confirm(payment))
    case.started("top_up")
    with pytest.raises(IntegrityError, match="loan_settlements_top_up_key"), transaction.atomic():
        execute(insert, [case.id, None, "top_up", uuid.uuid4().hex])


# --- at the same moment ----------------------------------------------------


@pytest.fixture
def quiet(monkeypatch):
    """Committed requests would queue emails and bell rows: nothing is sent here."""
    monkeypatch.setattr("core.after.dispatch", lambda *args, **kwargs: None)


race = pytest.mark.django_db(transaction=True)


@race
def test_two_applications_for_one_loan_at_the_same_moment_file_one(office, quiet):  # noqa: F811
    answers = together([lambda index=index: submit(f"race-{index}@unit.test", {"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external()]}) for index in range(5)])
    assert sorted(answer.status_code for answer in answers) == [200, 409, 409, 409, 409]
    assert {answer.json()["code"] for answer in answers if answer.status_code == 409} == {"loan_in_use"}
    assert fetch_one("SELECT count(*)::int AS n FROM applications")["n"] == fetch_one("SELECT count(*)::int AS n FROM loan_buyouts WHERE status='active'")["n"] == 1


@race
@pytest.mark.parametrize("same_key", [True, False], ids=["the same request again", "two people"])
def test_one_payment_is_started_however_many_ask(office, quiet, same_key):  # noqa: F811
    case, key = office.external().verified().accepted(), uuid.uuid4().hex
    buyout = str(case.buyouts[0]["id"])
    people = [Person("admin") for _ in range(6)]
    answers = together([lambda person=person: person.send(case.path("/settlements"), {"component": "settlement", "buyoutId": buyout, "idempotencyKey": key if same_key else uuid.uuid4().hex}) for person in people])
    assert len(case.payments) == 1 and len(audits_of(case.id, "settlement_started")) == 1
    if same_key:
        assert [answer.status_code for answer in answers] == [200] * 6 and len({answer.json()["payment"]["id"] for answer in answers}) == 1
    else:
        assert sorted(answer.status_code for answer in answers) == [200] + [409] * 5


@race
def test_one_confirmation_counts_and_one_top_up_is_paid(office, quiet):  # noqa: F811
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified().accepted()
    payment = case.started()
    case.prove(payment)
    people = [Person("admin") for _ in range(5)]
    body = {"paymentReference": "BANK-778", "paymentDate": day(), "confirmationReference": "ZB-1"}
    answers = together([lambda person=person: person.send(case.path(f"/settlements/{payment}/confirm"), body) for person in people])
    assert [answer.status_code for answer in answers] == [200] * 5 and len(audits_of(case.id, "settlement_confirmed")) == 1
    answers = together([lambda person=person: person.send(case.path("/settlements"), {"component": "top_up", "idempotencyKey": uuid.uuid4().hex}) for person in people])
    assert sorted(answer.status_code for answer in answers) == [200] + [409] * 4
    assert [(row["component"], row["amount"]) for row in case.payments] == [("settlement", Decimal("65000.00")), ("top_up", Decimal("35000.00"))]


@race
def test_a_payment_and_a_withdrawal_at_the_same_moment_cant_both_happen(office, quiet):  # noqa: F811
    case = office.external().verified().accepted()
    execute("UPDATE applications SET status='approved' WHERE id=%s", [case.id])  # withdrawable, at a stage that pays out
    applicant, buyout = case.applicant, str(case.buyouts[0]["id"])
    answers = together([lambda: applicant.send(f"/me/applications/{case.id}/withdraw", {}), lambda: office.payer.send(case.path("/settlements"), {"component": "settlement", "buyoutId": buyout, "idempotencyKey": uuid.uuid4().hex})])
    withdrawn, paid = (answer.status_code for answer in answers)
    assert (withdrawn == 200) != (paid == 200), [answer.content for answer in answers]
    assert (case.row["status"] == "withdrawn") == (len(case.payments) == 0)


@race
def test_the_check_before_a_withdrawal_holds_the_case_until_it_is_closed(office, quiet):  # noqa: F811
    import threading
    case = office.external().verified().accepted()
    buyout, done = str(case.buyouts[0]["id"]), []

    def pay():
        try:
            done.append(office.payer.send(case.path("/settlements"), {"component": "settlement", "buyoutId": buyout, "idempotencyKey": uuid.uuid4().hex}).status_code)
        finally:
            connection.close()
    with transaction.atomic():
        obligations.require_no_payment({"id": case.id})
        thread = threading.Thread(target=pay)
        thread.start()
        thread.join(1.5)
        assert done == [] and fetch_one("SELECT count(*)::int AS n FROM loan_settlements")["n"] == 0  # it waits
        execute("UPDATE applications SET status='withdrawn', state='withdrawn', version=version+1 WHERE id=%s", [case.id])
    thread.join(30)
    assert done == [409] and case.payments == []


@race
def test_two_decisions_on_one_letter_are_taken_one_after_the_other(office, quiet):  # noqa: F811
    case = office.clearance(amount=5000, tenure=6)
    people = [Person("verification_officer") for _ in range(4)]
    letter = case.letters[0]["id"]
    answers = together([lambda person=person, index=index: person.send(case.path(f"/clearance-letters/{letter}/decision"), {"decision": "REJECTED" if index % 2 else "MORE_INFORMATION_REQUIRED", "comments": f"Officer {index}"}) for index, person in enumerate(people)])
    assert [answer.status_code for answer in answers] == [200] * 4
    reviews = rows_of("obligation_reviews", case.id)
    # Each decision started from the one before it, so the history reads as a chain.
    assert [review["from_status"] for review in reviews] == ["PENDING_VERIFICATION", *[review["to_status"] for review in reviews[:-1]]] and case.letters[0]["status"] == reviews[-1]["to_status"]


@race
def test_a_failure_halfway_through_a_confirmation_leaves_the_payment_waiting(office, quiet, monkeypatch):  # noqa: F811
    case = office.external().verified().accepted()
    payment = case.started()
    case.prove(payment)
    office.checker.raise_request_exception = False
    with monkeypatch.context() as patched:
        patched.setattr(settlements, "add_event", lambda **kwargs: 1 / 0)
        assert case.confirm(payment).status_code == 500
    [row] = case.payments
    assert (row["status"], row["confirmed_amount"], row["confirmed_by"]) == ("initiated", None, None) and audits_of(case.id, "settlement_confirmed") == []
    ok(case.confirm(payment))
