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

from contextvars import ContextVar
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


# Eager tasks queued during the current request (None outside AfterResponseMiddleware).
_deferred: ContextVar[list | None] = ContextVar("los_after_deferred", default=None)


def _eager() -> bool:
    return bool(getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False))


def dispatch(task, args=(), kwargs=None, *, on_failure=None) -> None:
    """Queue `task` on Celery, or with eager Celery run it once the response is built.

    Node starts afterResponse work alongside the rest of the handler, so a response is
    built before slow follow-ups (offer documents, emails) land, and a real Celery worker
    behaves the same. Running eager tasks inline would put their effects into the very
    response that queued them, so within a request they wait for AfterResponseMiddleware,
    which runs them before the response leaves: later requests still see every effect.
    """
    kwargs = kwargs or {}
    label = getattr(task, "name", None) or getattr(task, "__name__", "task")

    def run():
        try:
            if _eager():
                result = task.apply(args=args, kwargs=kwargs)
                if result.failed() and on_failure:
                    on_failure(label, result.result)
            else:
                task.delay(*args, **kwargs)
        except Exception as error:  # noqa: BLE001 - never fail the request that queued it
            if on_failure:
                on_failure(label, error)

    pending = _deferred.get()
    if _eager() and pending is not None:
        pending.append(run)
    else:
        run()


def after_response(task, *args, **kwargs) -> None:
    """Node's afterResponse(label, task): `task.delay(*args, **kwargs)` after commit."""
    transaction.on_commit(lambda: dispatch(task, args, kwargs, on_failure=_report))


class AfterResponseMiddleware:
    """Runs the eager tasks a request queued after its response is built (see dispatch)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        pending: list = []
        token = _deferred.set(pending)
        try:
            return self.get_response(request)
        finally:
            # A task may queue more work; run until nothing is left, in queueing order.
            while pending:
                pending.pop(0)()
            _deferred.reset(token)
