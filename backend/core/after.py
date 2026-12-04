"""Work that runs after the response (api/_lib/after.js afterResponse), on Celery.

    from celery import shared_task
    from core.after import after_response, BackgroundTask

    @shared_task(base=BackgroundTask, name="applications.prescreen")
    def prescreen(application_id): ...

    after_response(prescreen, str(application.id))

The task is queued once the current database transaction commits (immediately outside one),
so the worker always sees the rows the request wrote. With CELERY_TASK_ALWAYS_EAGER (tests,
the parity stack) it runs inline. A failure is logged and recorded in error_reports with
source "background" and the task's name as the route, as afterResponse does, and never
fails the request that queued it.
"""

from __future__ import annotations

import logging
import traceback

from celery import Task
from django.conf import settings
from django.db import transaction

from .http import report_error

log = logging.getLogger("los.after")


def _report(label: str, error: BaseException) -> None:
    log.error("[after] %s failed: %s", label, error)
    stack = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    report_error("background", str(error) or error.__class__.__name__, stack=stack, route=label)


class BackgroundTask(Task):
    """Base class for after_response tasks: failures reach error_reports."""

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        if not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
            _report(self.name, exc)


def after_response(task, *args, **kwargs) -> None:
    """Node's afterResponse(label, task): `task.delay(*args, **kwargs)` after commit."""
    label = getattr(task, "name", None) or getattr(task, "__name__", "task")

    def send():
        try:
            if getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
                result = task.apply(args=args, kwargs=kwargs)
                if result.failed():
                    _report(label, result.result)
            else:
                task.delay(*args, **kwargs)
        except Exception as error:  # noqa: BLE001 - never fail the request that queued it
            _report(label, error)

    transaction.on_commit(send)
