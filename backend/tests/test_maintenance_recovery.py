"""Daily maintenance recovery, run through the REAL steps (staff/maintenance.py) on a real
database and Redis, rather than the stubbed run in test_scheduler.py.

A worker killed partway through leaves the day's claim "running" and the mutex held until it
expires. The next beat check after that takes the day over and replays every step. These tests
check that the replay finishes the unfinished mandatory work and repeats nothing that must
happen once:
- no second offer-expiry email;
- no second overdue digest;
- no automatic re-send of an interrupted LMS hand-off;
- no double expiry.
"""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from core.kv import kv
from db.models import Application, Notification, User
from staff import maintenance, scheduler

pytestmark = pytest.mark.django_db(transaction=True)

DAY = dt.datetime(2026, 12, 8, 4, 0, tzinfo=ZoneInfo("Africa/Lusaka"))
NEXT_DAY = DAY + dt.timedelta(days=1)
KEYS = ["los:cron:daily:2026-12-08", "los:cron:daily:2026-12-09", "los:cron:digest:2026-12-08", "los:cron:digest:2026-12-09",
        scheduler.RUN_LOCK_KEY, maintenance.CRON_LAST_RUN_KEY]


class WorkerKilled(BaseException):
    """Stands in for SIGKILL: not an Exception, so no step's error handling catches it."""


@pytest.fixture
def world(monkeypatch):
    # A transactional test starts after other such tests flushed the tables, so the rows the
    # setup migrations create (configuration 0001-0002) are made again, as those migrations do.
    from django.db import connection

    from configuration.defaults import ensure_default_rows
    from workflow.versions import prepare_workflows

    ensure_default_rows(connection)
    prepare_workflows(connection)
    kv.delete(*KEYS)
    emails = []
    monkeypatch.setattr("accounts.emails.send_application_update_email", lambda to, **kwargs: emails.append((to, kwargs["headline"])))
    monkeypatch.setattr(maintenance, "_lms_ready", lambda: False)
    now = dt.datetime.now(dt.timezone.utc)
    officer = User.objects.create(email="officer@parity.test", name="Olive Officer", role="loan_officer", status="active",
                                  notification_prefs={"email": False})

    def case(reference, **fields):
        values = dict(reference=reference, submission_key=f"key-{reference}", loan_type="personal", applicant_email=f"{reference}@parity.test",
                      applicant_name="Ada Banda", amount=5000, tenure=6, total_repayable=5600, monthly_instalment=933.33, workflow_version=1, data={})
        values.update(fields)
        return Application.objects.create(**values)

    offer = case("LOS-2026-910001", status="approved", state="offer", offer_expires_at=now - dt.timedelta(days=1))
    overdue = case("LOS-2026-910002", status="in_review", state="appraisal", submitted_at=now - dt.timedelta(days=60), assigned_officer=officer)
    sending = case("LOS-2026-910003", status="accepted", state="offer", lms_sync_status="sending")
    Application.objects.filter(pk=sending.pk).update(updated_at=now - dt.timedelta(hours=1))
    yield {"emails": emails, "officer": officer, "offer": offer, "overdue": overdue, "sending": sending}
    kv.delete(*KEYS)


def digests(world):
    return Notification.objects.filter(user=world["officer"], type="overdue").count()


def status(application):
    application.refresh_from_db()
    return application.status, application.lms_sync_status


def test_a_killed_run_is_taken_over_and_the_replay_repeats_nothing(world, monkeypatch):
    real_retention, real_release = maintenance.apply_retention, scheduler.release_run_lock
    calls = {"retention": 0}

    def killed_in_retention():
        calls["retention"] += 1
        if calls["retention"] == 1:
            raise WorkerKilled()  # after steps 1-4 have done their work
        return real_retention()

    monkeypatch.setattr(maintenance, "apply_retention", killed_in_retention)
    monkeypatch.setattr(scheduler, "release_run_lock", lambda token: False)  # a killed process frees nothing
    with pytest.raises(WorkerKilled):
        scheduler.scheduled_check("https://los.test", moment=DAY, hour=3)

    claim = kv.get("los:cron:daily:2026-12-08")
    assert claim["source"] == "beat" and claim["state"] == "running" and scheduler.run_in_progress()
    assert status(world["offer"])[0] == "expired" and len(world["emails"]) == 1
    assert digests(world) == 1
    assert status(world["sending"])[1] == "sending"  # step 6 never ran

    # While the dead worker's mutex is still held, no check starts a second run.
    assert scheduler.scheduled_check("https://los.test", moment=DAY, hour=3) is None

    # The mutex expires (2 h). The next check takes the day over and replays every step.
    monkeypatch.setattr(scheduler, "release_run_lock", real_release)
    kv.delete(scheduler.RUN_LOCK_KEY)
    summary = scheduler.scheduled_check("https://los.test", moment=DAY, hour=3)
    assert summary is not None
    assert kv.get("los:cron:daily:2026-12-08")["state"] == "done" and not scheduler.run_in_progress()
    assert summary["retention"] is not None and calls["retention"] == 2  # unfinished work done
    assert status(world["sending"])[1] == "uncertain"  # interrupted hand-off flagged, not re-sent
    assert summary["offersExpired"] == 0 and len(world["emails"]) == 1  # no second expiry or email
    assert summary["overdue"] == 1 and digests(world) == 1  # counted, not notified again

    # Later checks the same day do nothing.
    assert scheduler.scheduled_check("https://los.test", moment=DAY, hour=3) is None
    assert digests(world) == 1


def test_a_failing_step_does_not_stop_the_others_and_its_work_is_caught_up_the_next_day(world, monkeypatch):
    real_expire = maintenance.expire_offers

    def broken(origin):
        raise RuntimeError("mail server down")

    monkeypatch.setattr(maintenance, "expire_offers", broken)
    first = scheduler.scheduled_check("https://los.test", moment=DAY, hour=3)
    assert first["offersExpired"] is None  # Node's convention: a failed step reports null
    assert first["overdue"] == 1 and first["retention"] is not None and status(world["sending"])[1] == "uncertain"
    assert kv.get("los:cron:daily:2026-12-08")["state"] == "done"
    assert status(world["offer"])[0] == "approved"

    # The steps select their work by state, so the next day's run finishes what was left.
    monkeypatch.setattr(maintenance, "expire_offers", real_expire)
    second = scheduler.scheduled_check("https://los.test", moment=NEXT_DAY, hour=3)
    assert second["offersExpired"] == 1 and status(world["offer"])[0] == "expired" and len(world["emails"]) == 1


def test_an_uncertain_lms_hand_off_is_never_retried_automatically(world, monkeypatch):
    """Duplicate financial operations: only pending or failed hand-offs are retried."""
    from applications import lms_sync

    sent = []
    monkeypatch.setattr(maintenance, "_lms_ready", lambda: True)
    monkeypatch.setattr(lms_sync, "get_lms", lambda: object())
    monkeypatch.setattr(lms_sync, "sync_application", lambda application_id: sent.append(str(application_id)))
    monkeypatch.setattr(maintenance, "pull_disbursements", lambda: {"checked": 0, "disbursed": 0})
    scheduler.scheduled_check("https://los.test", moment=DAY, hour=3)
    assert status(world["sending"])[1] == "uncertain" and str(world["sending"].pk) not in sent
    kv.delete("los:cron:daily:2026-12-08")  # an operator re-runs the day
    scheduler.scheduled_check("https://los.test", moment=DAY, hour=3)
    assert str(world["sending"].pk) not in sent and digests(world) == 1


def test_the_http_cron_and_admin_runs_keep_nodes_digest_behaviour(world):
    """The digest guard is beat's only. An admin "Run now" notifies as Node does."""
    scheduler.requested_run("https://los.test", source="admin", moment=DAY)
    scheduler.requested_run("https://los.test", source="admin", moment=DAY)
    assert digests(world) == 2
