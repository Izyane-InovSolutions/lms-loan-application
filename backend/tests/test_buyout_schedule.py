"""The scheduled work for loan buyouts (obligation_schedule.py): who is reminded, when, how often, and only once."""
import pytest

from applications import obligation_schedule
from core.kv import kv
from los.celery import app
from staff.db import execute, fetch_all
from .buyout_case import Person, blobs, declared, external, office, rows_of, set_policy, told  # noqa: F401
from .test_buyout_payments import ok

pytestmark = pytest.mark.django_db


@pytest.fixture
def run(office, told, monkeypatch):  # noqa: F811
    """One scheduled run, and what it told people."""
    monkeypatch.setattr(obligation_schedule, "recheck", lambda: None)
    kv.client.delete(obligation_schedule.RUN_KEY)

    def once():
        told.clear()
        assert "skipped" not in obligation_schedule.run()
        return list(told)
    return once


def pass_days(days):
    execute("UPDATE obligation_reminders SET first_seen_at=first_seen_at - %s * interval '1 day', last_sent_at=last_sent_at - %s * interval '1 day'", [days, days])


def words(sent):
    return str(sent)


def test_nobody_is_reminded_unless_the_rules_say_when(office, run):  # noqa: F811
    office.external()
    assert run() == []
    pass_days(60)
    assert run() == []


def test_staff_are_reminded_after_the_days_given_and_again_as_often(office, run):  # noqa: F811
    set_policy(reminders={"staffAfterDays": 2})
    case = office.external()
    assert run() == []
    pass_days(2)
    sent = run()
    assert len(sent) == 1 and "verify the settlement quotation for Zambezi Bank" in words(sent) and office.verifier.id in words(sent)
    assert run() == []  # not again in the same run of days
    pass_days(2)
    assert len(run()) == 1
    ok(case.verify())
    assert run() == [] and rows_of("obligation_reminders", case.id, "id") == []  # done, so forgotten


def test_the_applicant_is_reminded_of_what_only_they_can_send_and_not_for_ever(office, run):  # noqa: F811
    set_policy(reminders={"applicantEveryDays": 3, "applicantMost": 2})
    case = office.clearance(declared(letter=None), amount=5000, tenure=6)
    assert run() == []
    told_of = []
    for _ in range(4):
        pass_days(3)
        told_of.append(len(run()))
    assert told_of == [1, 1, 0, 0]
    assert rows_of("obligation_reminders", case.id, "id")[0]["sent"] == 2


def test_a_late_payment_is_told_at_once_and_escalated_once(office, run):  # noqa: F811
    set_policy(reminders={"staffAfterDays": 2, "escalateAfterDays": 5, "escalateToRoles": ["admin"]}, settlements={"startWithinDays": 10, "confirmWithinDays": 3})
    case = office.external().verified().accepted()
    assert run() == []
    execute("UPDATE applications SET accepted_at=now() - interval '11 days' WHERE id=%s", [case.id])
    sent = run()
    assert len(sent) == 1 and "hasn’t been made in time" in words(sent)
    case.started()
    assert run() == []
    execute("ALTER TABLE loan_settlements DISABLE TRIGGER los_payment_fixed")
    execute("UPDATE loan_settlements SET initiated_at=now() - interval '4 days' WHERE application_id=%s", [case.id])
    execute("ALTER TABLE loan_settlements ENABLE TRIGGER los_payment_fixed")
    assert "hasn’t been confirmed in time" in words(run())
    pass_days(5)
    sent = run()
    assert len(sent) == 2 and "open for too long" in words(sent)  # the reminder again, and the escalation
    pass_days(5)
    assert "open for too long" not in words(run())


def test_a_changed_split_and_a_booking_wait_for_the_people_who_deal_with_them(office, run):  # noqa: F811
    set_policy(reminders={"staffAfterDays": 1}, lms={"bookBeforeTopUp": "always"})
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").verified().accepted()
    ok(case.verify(settlementAmount=64000))
    ok(office.payer.send(case.path("/reapprovals"), {"reason": "The bank lowered it"}))
    run()
    pass_days(1)
    assert "changed split is waiting" in words(run())


def test_an_ordinary_or_closed_case_is_never_looked_at(office, run):  # noqa: F811
    set_policy(reminders={"staffAfterDays": 1})
    office.file()
    closed = office.external()
    execute("UPDATE applications SET status='declined' WHERE id=%s", [closed.id])
    assert run() == [] and fetch_all("SELECT 1 FROM obligation_reminders") == []


def test_one_case_that_fails_is_reported_and_the_others_are_still_reminded(office, run, monkeypatch):  # noqa: F811
    set_policy(reminders={"staffAfterDays": 1})
    first, second = office.external(), office.external(external("Copper Bank", "CB-1001"))
    run()
    pass_days(1)
    reported, real = [], obligation_schedule.remind

    def remind(id, origin):
        if id == first.id:
            raise RuntimeError("broken row")
        return real(id, origin)
    monkeypatch.setattr(obligation_schedule, "remind", remind)
    monkeypatch.setattr(obligation_schedule, "report_error", lambda **values: reported.append(values["detail"]["applicationId"]))
    assert "Copper Bank" in words(run()) and reported == [first.id] and second.id


def test_two_runs_at_once_are_one(office, run):  # noqa: F811
    kv.client.set(obligation_schedule.RUN_KEY, "1", ex=60)
    assert obligation_schedule.run() == {"skipped": "running"}
    kv.client.delete(obligation_schedule.RUN_KEY)
    assert run() == [] and kv.client.get(obligation_schedule.RUN_KEY) is None


def test_beat_runs_it_and_says_so(office, run, settings):  # noqa: F811
    entry = next(entry for entry in app.conf.beat_schedule.values() if entry["task"] == "los.maintenance.obligations")
    app.loader.import_default_modules()
    assert entry["task"] in app.tasks
    run()
    assert kv.get("los:obligations:scheduled")
    assert Person("customer").read("/reports/obligations").status_code == 403
