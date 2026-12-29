"""When the daily maintenance run (staff/maintenance.py) happens: the port of
api/_lib/scheduler.js on Celery beat, plus the guards that keep the scheduled run, the HTTP
cron endpoint and Admin → System health from repeating each other's work.

Keys (Redis, shared with Node while both backends run):

* ``los:cron:daily:<YYYY-MM-DD>`` (local date in settings.TIME_ZONE, Node's TZ): the day's
  claim, ``SET NX EX 36h`` as Node's scheduler does. Node writes ``{startedAt, pid}``;
  Django adds ``source`` ("beat" or "cron"), ``state`` ("running"/"done") and ``token``.
* ``los:cron:running``: a mutex held for the length of any run (owner token, 2 h expiry,
  released by compare-and-delete so a run never frees another run's lock). The maintenance
  task's hard time limit (settings) is shorter than its expiry.
* ``los:cron:digest:<YYYY-MM-DD>``: set by beat's run only (``SET NX EX 36h``) when it sends
  the overdue digest. The digest is the one step that is not safe to repeat (it creates
  notifications), so a replay of an interrupted beat run counts overdue cases without
  notifying again. HTTP cron and Admin runs keep Node's behaviour and notify every time.

Rules:

* **Beat** (``scheduled_check``, every 10 minutes): before LOS_MAINTENANCE_HOUR, nothing.
  After it, the first worker to take the mutex and the day's claim runs. A claim by Node,
  or one already done, means the day is done. A Django claim still "running" while nobody
  holds the mutex is an interrupted run (worker killed): it is taken over and run again,
  so an interruption never costs a day's maintenance. Every step is safe to repeat (the
  digest through its own key, above). A worker killed mid-run holds the mutex until it
  expires, so the takeover comes up to 2 h 10 min later
  (tests/test_maintenance_recovery.py).
* **One owner**: Django never takes over a day Node claimed. While both backends run, Node's
  scheduler (LOS_SCHEDULER=true) or its cron job owns the daily run and los-beat.service
  stays stopped; after the last switch, beat owns it. Never both,
  and an interrupted Node run is recovered as below.
* **HTTP cron** (``requested_run(source="cron")``): Node runs on every authorised call, and
  so does this, except when a scheduled run (beat, or Node's scheduler) already claimed the
  day: then it answers with that run's stored summary rather than a second overdue digest.
  It claims the day itself, so beat does not repeat it.
* **Admin** (``requested_run(source="admin")``): runs now, as Node does, without claiming.
* Any requested run first waits (up to REQUEST_WAIT_SECONDS) for a run in progress. When
  that run finishes meanwhile, a cron request answers with its summary; an admin request
  then runs.

Recovery of an incomplete day: delete ``los:cron:daily:<date>`` (and, only if no worker is
running, ``los:cron:running``) and the next beat check runs it, or press "Run maintenance"
in System health. See backend/docs/DEPLOY-LINUX-DJANGO.md, "Daily maintenance".
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import secrets
import time
from zoneinfo import ZoneInfo

from django.conf import settings

from core.kv import kv
from core.security._js import iso_string

from .maintenance import CRON_LAST_RUN_KEY, run_daily_maintenance

log = logging.getLogger("los.scheduler")

# Longer than a day, so the claim outlives the date it is for in every timezone.
LOCK_SECONDS = 36 * 60 * 60
RUN_LOCK_KEY = "los:cron:running"
RUN_LOCK_SECONDS = 2 * 60 * 60
REQUEST_WAIT_SECONDS = 55

_RELEASE = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end"


def local_now() -> dt.datetime:
    return dt.datetime.now(ZoneInfo(settings.TIME_ZONE))


def daily_key(moment: dt.datetime) -> str:
    return f"los:cron:daily:{moment.strftime('%Y-%m-%d')}"


def maintenance_hour() -> float:
    raw = getattr(settings, "LOS_MAINTENANCE_HOUR", None)
    return 3 if raw is None else raw


# ---------------------------------------------------------------------------
# The run mutex
# ---------------------------------------------------------------------------


def take_run_lock() -> str | None:
    token = secrets.token_hex(16)
    return token if kv.client.set(RUN_LOCK_KEY, token, nx=True, ex=RUN_LOCK_SECONDS) else None


def release_run_lock(token: str | None) -> bool:
    """Frees the mutex only if `token` still owns it."""
    if not token:
        return False
    return bool(kv.client.eval(_RELEASE, 1, RUN_LOCK_KEY, token))


def run_in_progress() -> bool:
    return bool(kv.client.exists(RUN_LOCK_KEY))


def _wait_for_run_lock(seconds: float) -> tuple[str | None, bool]:
    """(token, waited): takes the mutex, waiting up to `seconds` for a run in progress."""
    deadline = time.monotonic() + seconds
    waited = False
    while True:
        token = take_run_lock()
        if token or time.monotonic() >= deadline:
            return token, waited
        waited = True
        time.sleep(1)


# ---------------------------------------------------------------------------
# Day claims
# ---------------------------------------------------------------------------


def _claim(source: str, token: str, moment: dt.datetime) -> dict:
    return {"startedAt": iso_string(moment.astimezone(dt.timezone.utc)), "pid": os.getpid(), "source": source, "state": "running", "token": token}


def _mark_done(key: str, claim: dict) -> None:
    kv.set(key, {**claim, "state": "done"}, keep_ttl=True, xx=True)


def _last_summary() -> dict | None:
    last = kv.get(CRON_LAST_RUN_KEY)
    return {key: value for key, value in last.items() if key != "at"} if isinstance(last, dict) else None


def scheduled_claim_is_done(existing) -> bool:
    """A claim that means the day's scheduled maintenance happened (or is Node's)."""
    if not isinstance(existing, dict):
        return existing is not None
    return existing.get("state", "done") == "done" or "source" not in existing


def scheduled_check(origin: str | None = None, *, moment: dt.datetime | None = None, hour: int | None = None) -> dict | None:
    """Beat's ten-minute check: runs the day's maintenance once, or returns None."""
    moment = moment or local_now()
    if moment.hour < (maintenance_hour() if hour is None else hour):
        return None
    key = daily_key(moment)
    existing = kv.get(key)
    if existing is not None and scheduled_claim_is_done(existing):
        return None
    token = take_run_lock()
    if not token:
        return None  # a run is in progress somewhere
    try:
        claim = _claim("beat", token, moment)
        if kv.set(key, claim, nx=True, ex=LOCK_SECONDS) is None:
            existing = kv.get(key)
            if existing is not None and scheduled_claim_is_done(existing):
                return None
            # Ours is the mutex, so a "running" claim is a run that was interrupted.
            log.warning("[scheduler] the daily maintenance of %s was interrupted; running it again", key[-10:])
            kv.set(key, claim, ex=LOCK_SECONDS)
        log.info("[scheduler] daily maintenance starting")
        summary = run_daily_maintenance(origin if origin is not None else settings.APP_URL, digest_once_key=f"los:cron:digest:{key[-10:]}")
        _mark_done(key, claim)
        log.info("[scheduler] daily maintenance done: %s", summary)
        return summary
    finally:
        release_run_lock(token)


def requested_run(origin: str, *, source: str, moment: dt.datetime | None = None) -> dict:
    """A run asked for over HTTP: "cron" (the scheduled-maintenance endpoint) or "admin"."""
    moment = moment or local_now()
    key = daily_key(moment)
    if source == "cron":
        existing = kv.get(key)
        if existing is not None and (not isinstance(existing, dict) or existing.get("source", "beat") == "beat") and scheduled_claim_is_done(existing):
            summary = _last_summary()
            if summary is not None:
                return summary
    token, waited = _wait_for_run_lock(REQUEST_WAIT_SECONDS)
    try:
        if waited and source == "cron":
            summary = _last_summary()
            if summary is not None:
                return summary
        if not token:
            log.warning("[scheduler] a maintenance run is still in progress after %ss; running anyway", REQUEST_WAIT_SECONDS)
        claim = _claim("cron", token or "", moment) if source == "cron" else None
        if claim:
            kv.set(key, claim, ex=LOCK_SECONDS)
        summary = run_daily_maintenance(origin)
        if claim:
            _mark_done(key, claim)
        return summary
    finally:
        release_run_lock(token)
