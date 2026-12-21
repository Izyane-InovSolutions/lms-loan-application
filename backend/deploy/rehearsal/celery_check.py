"""Checks run by celery.sh against real Celery worker and beat processes on a disposable slot.

    python celery_check.py tasks   <worker-log>...   every task reaches a worker and finishes
    python celery_check.py unsafe                    a secret in a payload never reaches Redis
    python celery_check.py beat    <seconds>         beat runs the day's maintenance, once
    python celery_check.py dedupe  <worker-log>...   two workers, one maintenance run
    python celery_check.py outage                    broker down: the task still runs here

Prints one line per check and exits 1 if any failed.
"""
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "los.settings")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

from core.kv import kv  # noqa: E402
from core.task_payload import UnsafeTaskPayload  # noqa: E402
from los.celery import app  # noqa: E402

app.loader.import_default_modules()  # CELERY_IMPORTS: applications.tasks, staff.tasks
from staff.db import fetch_one  # noqa: E402
from staff.scheduler import daily_key, local_now  # noqa: E402

failures = []
EXPECTED = {
    "los.application.zra", "los.application.submitted", "los.application.stage_documents", "los.application.offer_documents",
    "los.application.lms", "los.application.customer_update", "los.application.action_notifications", "los.application.notify_staff",
    "los.application.rescreen", "los.maintenance.daily_check", "los.maintenance.obligations",
}


def check(ok, label, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {label}{(' - ' + detail) if detail else ''}", flush=True)
    if not ok:
        failures.append(label)


def logs(paths):
    return "\n".join(Path(path).read_text(encoding="utf-8", errors="replace") for path in paths if Path(path).exists())


def wait_for(predicate, seconds):
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(1)
    return predicate()


def tasks(paths):
    assert not settings.CELERY_TASK_ALWAYS_EAGER, "the rehearsal needs a real broker (CELERY_TASK_ALWAYS_EAGER unset)"
    registered = wait_for(lambda: app.control.inspect(timeout=3).registered(), 30) or {}
    names = set().union(*registered.values()) if registered else set()
    check(EXPECTED <= names, "every LOS task is registered on the worker", f"{len(registered)} worker(s); missing {sorted(EXPECTED - names)}")
    case = fetch_one("SELECT id FROM applications ORDER BY created_at DESC LIMIT 1")
    check(case is not None, "the database holds a case (run tests/test_workflow_happy_path.py on the slot first)")
    if not case:
        return
    cid, origin = str(case["id"]), settings.APP_URL
    staff = fetch_one("SELECT id,name FROM users WHERE role <> 'customer' ORDER BY created_at LIMIT 1")
    actor = {"id": str(staff["id"]), "name": staff["name"]} if staff else None
    calls = [
        ("los.application.customer_update", [cid, {"headline": "Rehearsal", "body": "Celery rehearsal"}, origin]),
        ("los.application.notify_staff", [[], {"type": "rehearsal", "title": "Rehearsal", "body": "Celery rehearsal"}, origin]),
        ("los.application.stage_documents", [cid, origin, actor, {"ip": "127.0.0.1", "userAgent": "rehearsal"}]),
        ("los.application.offer_documents", [cid]),
        ("los.application.lms", [cid, actor]),
        ("los.application.rescreen", [cid]),
        ("los.application.zra", [cid]),
        ("los.application.submitted", [cid, origin, None]),
        ("los.application.action_notifications", [actor, "assign", {"recommended": False, "decided": False, "accepted": False}, cid,
            {"status": "approved", "assignedOfficer": None}, origin]),
    ]
    sent = {name: app.tasks[name].apply_async(args=args).id for name, args in calls}
    for name, task_id in sent.items():
        finished = wait_for(lambda: re.search(rf"Task {re.escape(name)}\[{task_id}\] (succeeded|raised|failed)[^\n]*", logs(paths)), 120)
        check(bool(finished), f"{name} ran on a worker", finished.group(0)[:160] if finished else "no result in the worker log after 120 s")


def unsafe():
    queue = settings.CELERY_TASK_DEFAULT_QUEUE
    before = kv_client().llen(queue)
    try:
        app.send_task("los.application.lms", args=["id", {"id": "u", "passwordHash": "x"}])
        refused = False
    except UnsafeTaskPayload as error:
        refused = "passwordHash" in str(error) and "x" not in str(error).split(":")[-1]
    check(refused, "a payload carrying passwordHash is refused before publishing")
    check(kv_client().llen(queue) == before, "nothing reached the broker queue")


def kv_client():
    import redis
    return redis.Redis.from_url(settings.CELERY_BROKER_URL)


def beat(seconds):
    key = daily_key(local_now())
    claim = wait_for(lambda: (lambda value: value if isinstance(value, dict) and value.get("state") == "done" else None)(kv.get(key)), int(seconds))
    check(bool(claim), f"beat ran the day's maintenance ({key})", f"claim {claim}" if claim else f"claim is {kv.get(key)!r}")
    if claim:
        check(claim.get("source") == "beat" and "token" not in str(kv.get("los:cron:running") or ""), "the claim is beat's and the run mutex is released")
        ttl = kv_client().ttl(key)
        check(0 < ttl <= 36 * 3600, "the day's claim keeps its 36-hour expiry", f"ttl {ttl}s")


def dedupe(paths):
    key = daily_key(local_now())
    before = logs(paths).count("daily maintenance starting")
    kv_client().delete(key)
    for _ in range(4):
        app.tasks["los.maintenance.daily_check"].apply_async()
    done = wait_for(lambda: (lambda value: value if isinstance(value, dict) and value.get("state") == "done" else None)(kv.get(key)), 300)
    time.sleep(5)
    runs = logs(paths).count("daily maintenance starting") - before
    check(bool(done), "four simultaneous checks finished the day's maintenance")
    check(runs == 1, "exactly one of them ran it", f"{runs} run(s) started")


def outage():
    from core.after import dispatch

    marker = f"outage-{int(time.time())}"
    task = app.tasks["los.application.notify_staff"]
    ran, failed = [], []
    original = task.run
    task.run = lambda *args, **kwargs: ran.append(args)  # the work itself is not under test here
    try:
        started = time.time()
        dispatch(task, ([], {"type": "rehearsal", "title": marker, "body": marker}, settings.APP_URL), {}, on_failure=lambda label, error: failed.append(error))
        wait_for(lambda: ran or failed, 60)
    finally:
        task.run = original
    check(bool(ran) and not failed, "with Redis stopped the task still ran in this process", f"after {time.time() - started:.1f}s; failures {failed}")


if __name__ == "__main__":
    command, rest = sys.argv[1], sys.argv[2:]
    {"tasks": lambda: tasks(rest), "unsafe": unsafe, "beat": lambda: beat(rest[0]), "dedupe": lambda: dedupe(rest), "outage": outage}[command]()
    sys.exit(1 if failures else 0)
