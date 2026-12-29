"""The daily maintenance schedule (staff/scheduler.py) against a real Redis: the
`los:cron:daily:<date>` claim, the run mutex, interrupted-run recovery, and how beat, the
HTTP cron endpoint and the admin button avoid repeating one day's work."""
import datetime as dt
import os
import threading
from zoneinfo import ZoneInfo

import pytest

from core.kv import kv
from staff import scheduler

LUSAKA = ZoneInfo("Africa/Lusaka")
DAY = dt.datetime(2026, 12, 8, 4, 0, tzinfo=LUSAKA)
KEY = "los:cron:daily:2026-12-08"


@pytest.fixture(autouse=True)
def redis_and_counter(monkeypatch):
    if not os.environ.get("REDIS_URL"):
        pytest.skip("REDIS_URL is not set")
    try:
        kv.client.ping()
    except Exception:
        pytest.skip("Redis is not reachable")
    kv.delete(KEY, scheduler.RUN_LOCK_KEY, scheduler.CRON_LAST_RUN_KEY)
    runs = []

    def fake_run(origin, **_):
        runs.append(origin)
        summary = {"scanned": 0, "deleted": 0, "sessionsPurged": True, "draftsExpired": 0, "lms": None, "offersExpired": len(runs), "retention": {}, "overdue": 0}
        kv.set(scheduler.CRON_LAST_RUN_KEY, {"at": "2026-12-08T02:00:00.000Z", **summary})
        return summary

    monkeypatch.setattr(scheduler, "run_daily_maintenance", fake_run)
    monkeypatch.setattr(scheduler, "REQUEST_WAIT_SECONDS", 2)
    yield runs
    kv.delete(KEY, scheduler.RUN_LOCK_KEY, scheduler.CRON_LAST_RUN_KEY)


def test_nothing_before_the_maintenance_hour(redis_and_counter):
    assert scheduler.scheduled_check("https://los.test", moment=DAY.replace(hour=2), hour=3) is None
    assert redis_and_counter == [] and kv.get(KEY) is None


def test_runs_once_a_day_and_marks_the_claim_done(redis_and_counter):
    assert scheduler.scheduled_check("https://los.test", moment=DAY, hour=3)["offersExpired"] == 1
    assert scheduler.scheduled_check("https://los.test", moment=DAY.replace(hour=5), hour=3) is None
    assert redis_and_counter == ["https://los.test"]
    claim = kv.get(KEY)
    assert claim["state"] == "done" and claim["source"] == "beat" and claim["pid"] == os.getpid()
    ttl = kv.client.ttl(KEY)
    assert 35 * 3600 < ttl <= 36 * 3600
    # The mutex is released after the run.
    assert not scheduler.run_in_progress()


def test_the_day_is_the_local_date(redis_and_counter):
    late = dt.datetime(2026, 12, 8, 23, 30, tzinfo=LUSAKA)  # 21:30 UTC, still the 8th in Lusaka
    scheduler.scheduled_check("o", moment=late, hour=3)
    assert kv.get(KEY) is not None


def test_a_claim_by_node_counts_as_done(redis_and_counter):
    kv.set(KEY, {"startedAt": "2026-12-08T01:00:00.000Z", "pid": 4242}, ex=3600)
    assert scheduler.scheduled_check("o", moment=DAY, hour=3) is None
    assert redis_and_counter == []


def test_two_workers_at_once_run_it_once(redis_and_counter, monkeypatch):
    gate = threading.Event()
    original = scheduler.run_daily_maintenance

    def slow(origin, **kwargs):
        gate.wait(5)
        return original(origin, **kwargs)

    monkeypatch.setattr(scheduler, "run_daily_maintenance", slow)
    results = []
    workers = [threading.Thread(target=lambda: results.append(scheduler.scheduled_check("o", moment=DAY, hour=3))) for _ in range(4)]
    for worker in workers:
        worker.start()
    gate.set()
    for worker in workers:
        worker.join(10)
    assert len(redis_and_counter) == 1
    assert sum(1 for result in results if result) == 1


def test_an_interrupted_run_is_taken_over_by_the_next_check(redis_and_counter):
    # A worker died mid-run: its claim says running, and its mutex has expired.
    kv.set(KEY, {"startedAt": "x", "pid": 1, "source": "beat", "state": "running", "token": "dead"}, ex=3600)
    assert scheduler.scheduled_check("o", moment=DAY, hour=3) is not None
    assert redis_and_counter == ["o"] and kv.get(KEY)["state"] == "done"


def test_a_run_in_progress_is_not_interrupted(redis_and_counter):
    kv.set(KEY, {"startedAt": "x", "pid": 1, "source": "beat", "state": "running", "token": "live"}, ex=3600)
    kv.client.set(scheduler.RUN_LOCK_KEY, "live", ex=60)
    assert scheduler.scheduled_check("o", moment=DAY, hour=3) is None
    assert redis_and_counter == []


def test_the_mutex_is_only_released_by_its_owner():
    token = scheduler.take_run_lock()
    assert token and scheduler.take_run_lock() is None
    assert scheduler.release_run_lock("someone-else") is False
    assert scheduler.run_in_progress()
    assert scheduler.release_run_lock(token) is True
    assert not scheduler.run_in_progress()
    assert scheduler.release_run_lock(token) is False


def test_the_http_cron_runs_on_every_call_like_node_and_claims_the_day(redis_and_counter):
    first = scheduler.requested_run("https://los.test", source="cron", moment=DAY)
    second = scheduler.requested_run("https://los.test", source="cron", moment=DAY)
    assert (first["offersExpired"], second["offersExpired"]) == (1, 2)
    assert kv.get(KEY)["source"] == "cron" and kv.get(KEY)["state"] == "done"
    # Beat then leaves the day alone.
    assert scheduler.scheduled_check("o", moment=DAY.replace(hour=6), hour=3) is None
    assert len(redis_and_counter) == 2


def test_the_http_cron_does_not_repeat_a_scheduled_run(redis_and_counter):
    scheduler.scheduled_check("o", moment=DAY, hour=3)
    answer = scheduler.requested_run("https://los.test", source="cron", moment=DAY)
    assert redis_and_counter == ["o"]
    assert answer == {key: value for key, value in kv.get(scheduler.CRON_LAST_RUN_KEY).items() if key != "at"}


def test_the_admin_button_always_runs_and_leaves_the_day_unclaimed(redis_and_counter):
    scheduler.scheduled_check("o", moment=DAY, hour=3)
    scheduler.requested_run("https://los.test", source="admin", moment=DAY)
    assert redis_and_counter == ["o", "https://los.test"]
    assert kv.get(KEY)["source"] == "beat"


def test_a_cron_request_during_a_run_answers_with_that_run(redis_and_counter):
    kv.client.set(scheduler.RUN_LOCK_KEY, "busy", ex=60)
    threading.Timer(0.5, lambda: (kv.set(scheduler.CRON_LAST_RUN_KEY, {"at": "t", "offersExpired": 7}), kv.delete(scheduler.RUN_LOCK_KEY))).start()
    assert scheduler.requested_run("o", source="cron", moment=DAY) == {"offersExpired": 7}
    assert redis_and_counter == []


def test_the_beat_task_is_registered_on_its_queue_with_a_limit_under_the_mutex():
    from django.conf import settings
    from los.celery import app

    app.loader.import_default_modules()
    assert "los.maintenance.daily_check" in app.tasks
    assert settings.CELERY_BEAT_SCHEDULE["los-daily-maintenance-check"]["schedule"] == 600
    assert settings.CELERY_TASK_ANNOTATIONS["los.maintenance.daily_check"]["time_limit"] < scheduler.RUN_LOCK_SECONDS
    assert app.amqp.router.route({}, "los.maintenance.daily_check")["queue"].name == "los-maintenance"
