"""Loan buyouts and the LMS, against a disposable one (lms_simulator.py): balances, loans only the LMS knows, booking
the new loan once its creditors are paid, and recovery when that goes wrong (docs/LOAN_BUYOUT_LMS_INTEGRATION.md)."""
from decimal import Decimal

import pytest

from applications import lms_sync
from applications.own_loans import LMS_ONLY
from core.settings_store import set_setting
from staff.db import execute, fetch_one
from .buyout_case import NRC, Person, audits_of, blobs, day, external, office, rows_of, set_policy, start_draft, told  # noqa: F401
from .lms_simulator import BALANCE, LOANS, LmsSimulator
from .test_buyout_payments import ok, refused

pytestmark = pytest.mark.django_db
METHODS = {"loansMethod": LOANS, "balanceMethod": BALANCE}


@pytest.fixture
def lms(office):  # noqa: F811
    with LmsSimulator() as simulator:
        simulator.connect()
        set_policy(lms=METHODS)
        yield simulator


@pytest.fixture
def paid(office, lms, quiet):  # noqa: F811
    """K100,000 settling K65,000 elsewhere, its creditor paid: only the booking and the top-up are left."""
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified().accepted()
    case.settle()
    return case


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr("core.after.dispatch", lambda *args, **kwargs: None)


def loans_offered(client, token):
    return ok(client.get("/api/v1/own-loans", HTTP_AUTHORIZATION=f"Bearer {token}"))["loans"]


def book_by_hand(case, reference="LN-9001", person=None, **changes):
    return (person or case.office.payer).upload(case.path("/lms/bookings"), lmsReference=reference, bookedOn=day(), amount="100000", **changes)


def decide(case, decision="confirm", person=None, **changes):
    booking = rows_of("lms_manual_bookings", case.id)[-1]["id"]
    return (person or case.office.checker).send(case.path(f"/lms/bookings/{booking}/decision"), {"decision": decision, "note": "Looked it up in the LMS", **changes})


# --- loans and balances ----------------------------------------------------


def test_balances_and_loans_only_the_lms_knows_are_offered_to_their_borrower(office, lms, client):  # noqa: F811
    email = "lms-only@unit.test"
    office.own_loan(email, lms_reference="LN-1")
    lms.lend("LN-1", NRC, outstanding_balance="18400.505", settlement_amount=18900)
    lms.lend("LN-2", NRC, product="Salary advance")
    lms.lend("LN-3", "999999/99/1")
    found = loans_offered(client, start_draft(email))
    assert {loan["lmsReference"]: (loan["balance"], loan["settlementAmount"]) for loan in found}["LN-1"] == (18400.51, 18900)
    assert {loan["id"] for loan in found if loan["id"].startswith(LMS_ONLY)} == {LMS_ONLY + "LN-2"}  # LN-3 is somebody else's
    assert lms.called("list_loans")[0]["query"]["id_number"] == NRC  # as the LMS writes it, not as we match it
    assert len([loan for loan in found if loan["lmsReference"] == "LN-1"]) == 1


def test_a_loan_only_the_lms_knows_is_settled_like_any_other(office, lms, client):  # noqa: F811
    lms.lend("LN-2", NRC, outstanding_balance=12000, settlement_amount=12500)
    case = office.file({"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"kind": "internal", "loanId": LMS_ONLY + "LN-2"}]}, amount=12500)
    [buyout] = case.buyouts
    assert (buyout["kind"], buyout["lms_reference"], buyout["facility_key"], buyout["recorded"]["settlement"]) == ("internal", "LN-2", "internal:LN-2", 12500)
    [loan] = loans_offered(client, start_draft("second@unit.test"))
    assert loan["available"] is False


def test_somebody_elses_lms_loan_cant_be_named(office, lms):  # noqa: F811
    from .buyout_case import submit
    lms.lend("LN-3", "999999/99/1")
    refused(submit(purpose={"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"kind": "internal", "loanId": LMS_ONLY + "LN-3"}]}, amount=12500), 400, "loan_not_found")
    assert fetch_one("SELECT count(*)::int AS n FROM applications")["n"] == 0


@pytest.mark.parametrize("how", ["refuse", "garbage", "lost"])
def test_an_lms_that_fails_gives_no_figure_rather_than_a_wrong_one(office, lms, client, how, monkeypatch):  # noqa: F811
    monkeypatch.setattr("applications.lms.time.sleep", lambda _: None)
    email = "broken@unit.test"
    office.own_loan(email)
    lms.lend("LN-1", NRC)
    lms.fail("balance", how, times=3)
    [loan] = loans_offered(client, start_draft(email))
    assert (loan["balance"], loan["settlementAmount"]) == (None, None)


# --- booking ---------------------------------------------------------------


def test_the_loan_is_booked_after_its_creditors_and_before_the_top_up(paid, lms):
    assert paid.row["lms_sync_status"] == "pending" and lms.booked == []
    refused(paid.pay("top_up"), 409, "not_booked")
    assert lms_sync.sync_application(paid.id) == "synced"
    assert (paid.row["lms_reference"], [row["los_reference"] for row in lms.booked]) == ("SIM-0001", [paid.row["reference"]])
    paid.settle("top_up")
    assert [(row["component"], row["status"], row["amount"]) for row in paid.payments] == [("settlement", "confirmed", Decimal("65000.00")), ("top_up", "confirmed", Decimal("35000.00"))]


def test_a_refused_booking_is_sent_again_and_books_one_loan(paid, lms):
    lms.fail("create", "refuse")
    assert lms_sync.sync_application(paid.id) == "failed"
    assert paid.row["lms_error"] == "The LMS refused this." and lms.booked == []
    assert [row["status"] for row in paid.payments] == ["confirmed"]  # the creditor stays paid
    refused(paid.pay("top_up"), 409, "not_booked")
    lms_sync.retry_due_syncs()
    assert paid.row["lms_sync_status"] == "synced" and len(lms.booked) == 1


def test_a_lost_answer_is_never_sent_again_by_itself(paid, lms):
    """The LMS booked the loan, but its answer never arrived."""
    lms.fail("create", "lost")
    assert lms_sync.sync_application(paid.id) == "uncertain"
    for _ in range(3):
        lms_sync.retry_due_syncs()
    refused(paid.office.payer.send(paid.path("/lms/send")), 409, "lms_state")
    assert len(lms.booked) == 1 and paid.row["lms_sync_status"] == "uncertain"
    refused(paid.pay("top_up"), 409, "not_booked")
    # One person's word that it is there isn't enough for a loan that settles others.
    refused(paid.office.payer.send(paid.path("/lms/reconcile"), {"found": True, "reference": "SIM-0001"}), 409, "manual_booking_required")
    ok(book_by_hand(paid, "SIM-0001"))
    ok(decide(paid))
    assert (paid.row["lms_sync_status"], paid.row["lms_reference"]) == ("synced", "SIM-0001")
    paid.settle("top_up")
    assert len(lms.booked) == 1


def test_a_lost_request_found_missing_is_sent_again_after_looking(paid, lms):
    execute("UPDATE applications SET lms_sync_status='uncertain', lms_attempts=1 WHERE id=%s", [paid.id])
    ok(paid.office.payer.send(paid.path("/lms/reconcile"), {"found": False}))
    lms_sync.retry_due_syncs()
    assert paid.row["lms_sync_status"] == "synced" and len(lms.booked) == 1


def test_a_loan_already_booked_is_found_by_its_reference_and_not_sent_twice(paid, lms):
    lms.booked.append({"name": "SIM-0077", "los_reference": paid.row["reference"], "email": paid.row["applicant_email"], "status": "Open"})
    execute("UPDATE applications SET lms_sync_status='failed', lms_attempts=1 WHERE id=%s", [paid.id])
    assert lms_sync.sync_application(paid.id) == "synced"
    assert paid.row["lms_reference"] == "SIM-0077" and len(lms.booked) == 1 and not lms.called("create")


# --- booking by hand -------------------------------------------------------


@pytest.fixture
def unconnected(office, quiet):  # noqa: F811
    """No LMS, and rules that still want the loan booked before the top-up."""
    set_setting("lmsConnection", {"enabled": False})
    set_policy(lms={"bookBeforeTopUp": "always"})
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified().accepted()
    return case


def test_a_booking_by_hand_waits_for_the_creditors_and_for_a_second_person(unconnected):
    case = unconnected
    refused(book_by_hand(case), 409, "settlement_incomplete")
    case.settle()
    refused(case.pay("top_up"), 409, "not_booked")
    ok(book_by_hand(case))
    assert case.row["lms_sync_status"] == "uncertain" and case.row["lms_reference"] is None
    refused(case.pay("top_up"), 409, "not_booked")
    refused(book_by_hand(case, "LN-9002"), 409, "in_progress")
    refused(decide(case, person=case.office.payer), 403, "four_eyes")
    refused(decide(case, note=""), 400, "reason_required")
    ok(decide(case))
    assert (case.row["lms_sync_status"], case.row["lms_reference"]) == ("synced", "LN-9001")
    assert [entry["action"] for entry in audits_of(case.id) if "lms_booking" in entry["action"]] == ["application.lms_booking_recorded", "application.lms_booking_confirmed"]
    refused(decide(case), 409, "invalid_state")
    refused(book_by_hand(case, "LN-9003"), 409, "invalid_state")
    case.settle("top_up")


@pytest.mark.parametrize("change, status, code", [({"amount": "90000"}, 409, "amount_differs"), ({"bookedOn": day(2)}, 400, "invalid_date"), ({"reference": "-"}, 400, "reference_required")])
def test_a_booking_that_doesnt_match_is_refused(unconnected, change, status, code):
    unconnected.settle()
    values = {"lmsReference": change.pop("reference", "LN-9001"), "bookedOn": day(), "amount": "100000", **change}
    refused(unconnected.office.payer.upload(unconnected.path("/lms/bookings"), **values), status, code)
    assert rows_of("lms_manual_bookings", unconnected.id) == [] and unconnected.row["lms_sync_status"] != "uncertain"


def test_another_applications_loan_number_is_refused(unconnected, office):  # noqa: F811
    office.own_loan("someone@unit.test", lms_reference="LN-1")
    unconnected.settle()
    refused(book_by_hand(unconnected, "LN-1"), 409, "reference_used")


def test_a_rejected_booking_leaves_the_loan_to_be_booked(unconnected):
    unconnected.settle()
    ok(book_by_hand(unconnected))
    ok(decide(unconnected, "reject"))
    assert unconnected.row["lms_sync_status"] == "not_configured" and unconnected.row["lms_reference"] is None
    refused(unconnected.pay("top_up"), 409, "not_booked")
    ok(book_by_hand(unconnected, "LN-9002"))
    ok(decide(unconnected))
    assert unconnected.row["lms_reference"] == "LN-9002"


def test_while_a_booking_by_hand_is_checked_nothing_is_sent(paid, lms):
    ok(book_by_hand(paid))
    assert lms_sync.sync_application(paid.id) is None
    lms_sync.retry_due_syncs()
    refused(paid.office.payer.send(paid.path("/lms/reconcile"), {"found": False}), 409, "manual_booking_pending")
    assert lms.booked == []


def test_the_rules_can_forbid_booking_by_hand(paid, lms):
    set_policy(lms={**METHODS, "manualBooking": False})
    refused(book_by_hand(paid), 409, "invalid_state")


def test_only_people_who_pay_loans_out_can_book(unconnected):
    unconnected.settle()
    for person in (unconnected.applicant, unconnected.office.verifier, Person("customer")):
        assert book_by_hand(unconnected, person=person).status_code in (403, 404)
    assert rows_of("lms_manual_bookings", unconnected.id) == []
