"""The work that isn't done while somebody waits (sync.py). Both tasks can be delivered any number of times."""
from celery import shared_task

from core.after import BackgroundTask


@shared_task(base=BackgroundTask, name="los.integrations.synchronise", ignore_result=True, acks_late=False)
def synchronise(run_id):
    from .sync import run
    run(run_id)


@shared_task(base=BackgroundTask, name="los.integrations.tick", ignore_result=True, acks_late=False)
def tick():
    from .sync import tick as work
    work()
