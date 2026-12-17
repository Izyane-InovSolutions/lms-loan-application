"""Work that runs after the response (api/_lib/after.js afterResponse), on Celery.

    from celery import shared_task
    from core.after import BackgroundTask, enqueue

    @shared_task(base=BackgroundTask, name="applications.prescreen")
    def prescreen(application_id): ...

    enqueue(prescreen, str(application.id))

* Arguments must be ids and explicit non-secret context (core.task_payload): `enqueue`
  refuses, before anything is queued, a payload that names a secret such as a password hash.
* The task is queued once the current database transaction commits (immediately outside
  one), so the worker always sees the rows the request wrote, and a rolled-back request
  queues nothing.
* With CELERY_TASK_ALWAYS_EAGER (tests, the parity stack) it runs in-process once the
  response is built (AfterResponseMiddleware), as Node's afterResponse does.
* When the broker cannot take the task (Redis down), it is not dropped: it runs in a
  background thread of this process, which is exactly what Node's afterResponse did.
* A failure is logged and recorded in error_reports with source "background" and the task's
  name as the route, as afterResponse does, and never fails the request that queued it.
"""

from __future__ import annotations

from contextvars import ContextVar
import logging
import threading
import traceback

from celery import Task
from django.conf import settings
from django.db import connection, transaction

from .http import report_error
from .task_payload import assert_safe

log = logging.getLogger("los.after")


def _report(label: str, error: BaseException) -> None:
    log.error("[after] %s failed: %s", label, error)
    stack = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    try:
        report_error("background", str(error) or error.__class__.__name__, stack=stack, route=label)
    except Exception:  # noqa: BLE001 - reporting must never raise
        log.exception("[after] could not record the failure of %s", label)


class BackgroundTask(Task):
    """Base class for after-response tasks: failures reach error_reports. Tasks are acked
    when they start (Celery's default): a notification or email that might already have gone
    out is not repeated after a worker crash. Idempotent tasks opt into `acks_late`."""

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        if not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
            _report(self.name, exc)


# Eager tasks queued during the current request (None outside AfterResponseMiddleware).
_deferred: ContextVar[list | None] = ContextVar("los_after_deferred", default=None)


def _eager() -> bool:
    return bool(getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False))


def _label(task) -> str:
    return getattr(task, "name", None) or getattr(task, "__name__", "task")


def _run_in_thread(task, args, kwargs, on_failure) -> threading.Thread:
    """The broker refused the task: run it here, off the request thread, as Node did."""
    label = _label(task)

    def work():
        try:
            result = task.apply(args=args, kwargs=kwargs)
            if result.failed() and on_failure:
                on_failure(label, result.result)
        except Exception as error:  # noqa: BLE001
            if on_failure:
                on_failure(label, error)
        finally:
            connection.close()

    thread = threading.Thread(target=work, name=f"after:{label}", daemon=False)
    thread.start()
    return thread


def dispatch(task, args=(), kwargs=None, *, on_failure=None) -> None:
    """Queue `task` on Celery, or with eager Celery run it once the response is built.

    Node starts afterResponse work alongside the rest of the handler, so a response is
    built before slow follow-ups (offer documents, emails) land, and a real Celery worker
    behaves the same. Running eager tasks inline would put their effects into the very
    response that queued them, so within a request they wait for AfterResponseMiddleware,
    which runs them before the response leaves: later requests still see every effect.
    """
    kwargs = kwargs or {}
    label = _label(task)

    def run():
        if _eager():
            try:
                result = task.apply(args=args, kwargs=kwargs)
                if result.failed() and on_failure:
                    on_failure(label, result.result)
            except Exception as error:  # noqa: BLE001 - never fail the request that queued it
                if on_failure:
                    on_failure(label, error)
            return
        try:
            task.apply_async(args=args, kwargs=kwargs)
        except Exception as error:  # noqa: BLE001 - the broker is unreachable
            log.error("[after] could not queue %s (%s); running it in this process", label, error)
            _run_in_thread(task, args, kwargs, on_failure)

    pending = _deferred.get()
    if _eager() and pending is not None:
        pending.append(run)
    else:
        run()


def enqueue(task, *args, **kwargs) -> None:
    """Node's afterResponse(label, task): checked, then queued after the transaction commits."""
    assert_safe(args, kwargs, task=_label(task))
    transaction.on_commit(lambda: dispatch(task, args, kwargs, on_failure=_report))


def after_response(task, *args, **kwargs) -> None:
    """Alias of `enqueue`, kept for existing imports."""
    enqueue(task, *args, **kwargs)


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
