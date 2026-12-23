"""Celery beat's scheduled job: the daily maintenance check (api/_lib/scheduler.js startScheduler).

Beat sends `los.maintenance.daily_check` every ten minutes (settings.CELERY_BEAT_SCHEDULE).
Each delivery is harmless: before LOS_MAINTENANCE_HOUR, or once the day is claimed, it does
nothing (staff/scheduler.py). It is never retried automatically: the next check is the
retry, and an interrupted run is detected and rerun by it.
"""
from celery import shared_task

from core.after import BackgroundTask

from .scheduler import scheduled_check


@shared_task(base=BackgroundTask, name="los.maintenance.daily_check", ignore_result=True, acks_late=False)
def daily_check():
    summary = scheduled_check()
    return None if summary is None else {"ran": True}


@shared_task(base=BackgroundTask, name="los.maintenance.obligations", ignore_result=True, acks_late=False)
def obligations():
    """Reminders and checks for loan buyouts, every half hour (applications/obligation_schedule.py)."""
    from applications.obligation_schedule import run  # with the case services, which the worker loads once it needs them
    run()
