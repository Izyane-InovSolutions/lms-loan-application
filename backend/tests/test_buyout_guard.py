"""What the database itself refuses (migration 0003), whichever backend or script asks, and the newer steps when two
people take them at the same moment, on real connections."""
import uuid
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from applications import lms_sync, loan_policy
from applications.obligations import checked
from core.settings_store import set_setting
from staff.db import execute, fetch_all, fetch_one
from .buyout_case import Person, audits_of, blobs, day, declared, external, office, rows_of, set_policy, told  # noqa: F401
from .lms_simulator import LmsSimulator
from .test_buyout_payments import ok, refused
from .test_buyout_security import quiet, together  # noqa: F401

race = pytest.mark.django_db(transaction=True)


def refuses(name, sql, params=()):
    with pytest.raises(IntegrityError, match=name if name.startswith("los_") else None) as caught, transaction.atomic():
        execute(sql, list(params))
    assert caught.value.__cause__.diag.constraint_name == name


# --- the guard -------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("change", ["status='approved', state='approved'", "status='accepted'", "status='disbursed'", "lms_sync_status='sending'"])
@pytest.mark.parametrize("kind", ["buyout", "clearance"])
def test_no_statement_moves_such_a_case_past_its_checks(office, kind, change):  # noqa: F811
    """As Node, a script or somebody at a database prompt would."""
    case = office.external() if kind == "buyout" else office.clearance(amount=5000, tenure=6)
    refuses("los_obligations_guard", f"UPDATE applications SET {change} WHERE id=%s", [case.id])
    with transaction.atomic():
        checked(case.id)
        execute(f"UPDATE applications SET {change} WHERE id=%s", [case.id])


@pytest.mark.django_db
def test_having_checked_one_case_lets_no_other_through(office):  # noqa: F811
    first, second = office.external(), office.external(external("Copper Bank", "CB-1001"))
    with pytest.raises(IntegrityError), transaction.atomic():
        checked(first.id)
        execute("UPDATE applications SET status='approved' WHERE id=%s", [second.id])


@race
def test_a_check_ends_with_its_transaction(office, quiet):  # noqa: F811
    case = office.external()
    with transaction.atomic():
        checked(case.id)
    refuses("los_obligations_guard", "UPDATE applications SET status='approved' WHERE id=%s", [case.id])


@pytest.mark.django_db
def test_an_ordinary_loan_is_never_stopped(office):  # noqa: F811
    case = office.file()
    for status in ("in_review", "approved", "accepted", "disbursed"):
        execute("UPDATE applications SET status=%s, lms_sync_status='sending' WHERE id=%s", [status, case.id])
    other = office.external()
    for status in ("in_review", "info_requested", "pending_approval", "declined"):
        execute("UPDATE applications SET status=%s WHERE id=%s", [status, other.id])


@pytest.mark.django_db
def test_a_case_with_a_payment_cant_be_closed_by_a_statement(office):  # noqa: F811
    case = office.external().verified().accepted()
    case.started()
    for status in ("withdrawn", "declined", "expired"):
        refuses("los_obligations_guard", "UPDATE applications SET status=%s WHERE id=%s", [status, case.id])


@pytest.mark.django_db
def test_history_payments_and_saved_rules_cant_be_rewritten(office):  # noqa: F811
    case = office.external().verified().accepted()
    case.settle()
    for table in ("obligation_reviews", "affordability_assessments"):
        assert rows_of(table, case.id)
        refuses("los_added_only", f"DELETE FROM {table} WHERE application_id=%s", [case.id])
    refuses("los_added_only", "UPDATE obligation_reviews SET comments='Nothing to see' WHERE application_id=%s", [case.id])
    for change in ("amount=1", "beneficiary='Somebody else'", "confirmed_amount=1", "initiated_by=gen_random_uuid()", "idempotency_key='another-key'"):
        refuses("los_payment_fixed", f"UPDATE loan_settlements SET {change} WHERE application_id=%s", [case.id])
    ok(office.checker.send(case.path(f"/settlements/{case.payments[0]['id']}/fail"), {"outcome": "reversed", "reason": "Returned by the bank"}))
    refuses("los_payment_fixed", "UPDATE loan_settlements SET status='confirmed' WHERE application_id=%s", [case.id])
    refuses("los_policy_fixed", "UPDATE loan_policy_versions SET policy='{}'::jsonb")
    refuses("los_policy_fixed", "DELETE FROM loan_policy_versions")


# --- at the same moment ----------------------------------------------------


def statuses(answers):
    return sorted(answer.status_code for answer in answers)


@race
def test_one_approval_counts(office, quiet):  # noqa: F811
    case = office.external().verified().to_approval()
    people, version = [Person("admin") for _ in range(5)], case.row["version"]
    answers = together([lambda person=person: person.send(case.path("/actions"), {"action": "transition", "actionId": "approve", "version": version, "rationale": "Within policy"}) for person in people])
    assert statuses(answers) == [200] + [409] * 4
    assert [row["stage"] for row in rows_of("affordability_assessments", case.id)].count("approval") == 1


@race
def test_one_changed_split_is_asked_for_and_decided_once(office, quiet):  # noqa: F811
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified().accepted()
    ok(case.verify(settlementAmount=64000))
    people = [Person("admin") for _ in range(5)]
    assert statuses(together([lambda person=person: person.send(case.path("/reapprovals"), {"reason": "The bank lowered it"}) for person in people])) == [200] + [409] * 4
    [asked] = rows_of("loan_reapprovals", case.id)
    deciders = [person for person in people if person.id != str(asked["requested_by"])]
    answers = together([lambda person=person, index=index: person.send(case.path(f"/reapprovals/{asked['id']}/decision"), {"decision": "reject" if index % 2 else "approve", "note": "Looked at it"}) for index, person in enumerate(deciders)])
    assert statuses(answers) == [200] + [409] * 3 and len(audits_of(case.id, "split_reapproval_decided")) == 1


@race
def test_an_approval_taken_back_and_a_payment_cant_both_happen(office, quiet):  # noqa: F811
    for _ in range(3):
        case = office.external(external(account=f"ZB-{uuid.uuid4().hex[:8]}")).verified().accepted()
        answers = together([lambda: office.approver.send(case.path("/reopen-approval"), {"reason": "Wrong amount"}), lambda: case.pay()])
        assert (case.row["status"] == "pending_approval") != (len(case.payments) == 1), [answer.content for answer in answers]


@race
def test_new_figures_and_a_payment_of_the_old_ones_cant_both_count(office, quiet):  # noqa: F811
    for _ in range(3):
        case = office.external(external(account=f"ZB-{uuid.uuid4().hex[:8]}"), purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified().accepted()
        together([lambda: case.verify(settlementAmount=70000), lambda: case.pay()])
        verified = case.buyouts[0]["verified_settlement"]
        assert (verified, len(case.payments)) in ((Decimal("70000.00"), 0), (Decimal("65000.00"), 1))


@race
def test_one_booking_by_hand_is_recorded_and_checked_once(office, quiet):  # noqa: F811
    set_policy(lms={"bookBeforeTopUp": "always"})
    case = office.external().verified().accepted()
    case.settle()
    people = [Person("admin") for _ in range(5)]
    assert statuses(together([lambda person=person: person.upload(case.path("/lms/bookings"), lmsReference="LN-9001", bookedOn=day(), amount="65000") for person in people])) == [200] + [409] * 4
    [booking] = rows_of("lms_manual_bookings", case.id)
    others = [person for person in people if person.id != str(booking["recorded_by"])]
    answers = together([lambda person=person: person.send(case.path(f"/lms/bookings/{booking['id']}/decision"), {"decision": "confirm", "note": "Seen in the LMS"}) for person in others])
    assert statuses(answers) == [200] + [409] * 3 and case.row["lms_reference"] == "LN-9001"


@race
def test_one_lms_number_goes_to_one_application(office, quiet):  # noqa: F811
    set_policy(lms={"bookBeforeTopUp": "always"})
    cases = [office.external(external(account=f"ZB-{uuid.uuid4().hex[:8]}")).verified().accepted() for _ in range(3)]
    for case in cases:
        case.settle()
    answers = together([lambda case=case: Person("admin").upload(case.path("/lms/bookings"), lmsReference="LN-9001", bookedOn=day(), amount="65000") for case in cases])
    assert statuses(answers) == [200, 409, 409] and {answer.json()["code"] for answer in answers if answer.status_code == 409} == {"reference_used"}


@race
def test_several_workers_book_a_loan_once(office, quiet):  # noqa: F811
    with LmsSimulator() as lms:
        lms.connect()
        case = office.external().verified().accepted()
        case.settle()
        together([lambda: lms_sync.sync_application(case.id) for _ in range(5)])
        assert len(lms.booked) == 1 and case.row["lms_sync_status"] == "synced"
    set_setting("lmsConnection", {"enabled": False})


@race
def test_one_draft_of_the_rules_waits_and_is_approved_once(office, quiet):  # noqa: F811
    people = [Person("admin") for _ in range(4)]
    together([lambda person=person, index=index: person.send("/settings/loanPurposes", {"buyouts": {"maximumLoans": 6 + index}}, method="put") for index, person in enumerate(people)])
    [draft] = fetch_all("SELECT version, created_by FROM loan_policy_versions WHERE status='draft'")
    deciders = [person for person in people if person.id != str(draft["created_by"])]
    answers = together([lambda person=person: person.send(f"/settings/loanPurposes/versions/{draft['version']}/decision", {"decision": "approve", "note": "Credit committee"}) for person in deciders])
    assert statuses(answers) == [200, 409, 409]
    assert fetch_one("SELECT version FROM loan_policy_versions WHERE status='current'")["version"] == draft["version"] == loan_policy.current_version()
