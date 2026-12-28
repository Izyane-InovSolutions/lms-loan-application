"""Whether configuration from other systems is arriving, and what isn't being offered because it doesn't.

Statuses, times and counts only: never an address's answer, a header or anything that is a credential."""
import datetime as dt

from cryptography import x509
from django.conf import settings
from django.db.models import Count, F, Q
from django.utils import timezone


from staff.db import fetch_one

from .categories import CATEGORIES, INSTITUTION, categories_of
from .credentials import reveal
from .effective import PROBLEMS, Configuration
from .models import Change, Conflict, Connection, Record, RecordVersion, Source, SyncRun, SyncState
from .providers.http import STORE_UNAVAILABLE, circuit
from .sources import mode
from .sync import LEASE, scheduler_running, stale_records

SOON = dt.timedelta(days=30)
SEVERITY = ("ok", "attention", "failing")
QUIET = dt.timedelta(seconds=settings.CELERY_TASK_TIME_LIMIT)  # no task runs longer: a run quiet for longer has no worker
UNSTARTED = dt.timedelta(minutes=10)  # the tick sends a message that was lost again after five (sync.restart)


def expires(connection):
    """When the client certificate ends. A certificate is public; its key isn't read."""
    written = reveal(connection.secrets["clientCertificate"]) if connection.secrets.get("clientCertificate") else None
    try:
        return x509.load_pem_x509_certificates(written.encode())[0].not_valid_after_utc if written else None
    except ValueError:
        return None


def connections(at):
    for connection in Connection.objects.order_by("name"):
        kept, until = circuit(connection), expires(connection)
        problems = []
        if connection.status == "active":
            if not kept["known"]:
                problems.append(STORE_UNAVAILABLE)
            elif kept["state"] == "open":
                problems.append("It failed several times in a row and is being left alone for a few minutes.")
            if until and until <= at + SOON:
                problems.append("Its client certificate has expired." if until <= at else "Its client certificate expires within 30 days.")
        yield {"id": connection.id, "key": connection.key, "name": connection.name, "environment": connection.environment, "status": connection.status, "circuit": kept["state"], "recentFailures": kept["failures"], "lastTestOk": connection.test_ok,
            "lastTestAt": connection.tested_at, "certificateExpiresAt": until, "state": "failing" if until and until <= at and connection.status == "active" else "attention" if problems else "ok", "problems": problems}


def minutes(span):
    return int(span.total_seconds() // 60)


def counted(number, word):
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def run_problems(open_run, last_run, at):
    """A synchronisation that has stopped without saying so, and what the last one to finish couldn't do. In the LOS's
    words only: an error message is one of ours (providers/base.py), never what the other system answered."""
    found = []
    if open_run and open_run.status == "running" and open_run.heartbeat_at and at - open_run.heartbeat_at > QUIET:
        found.append(f"A synchronisation has given no sign of life for {counted(minutes(at - open_run.heartbeat_at), 'minute')}: its worker may have stopped. It is taken back {minutes(LEASE)} minutes after its last sign, if the scheduler is running.")
    if open_run and open_run.status == "queued" and at - open_run.created_at > UNSTARTED:
        found.append(f"A synchronisation has waited {counted(minutes(at - open_run.created_at), 'minute')} for a worker. Check that the workers are running.")
    if last_run and last_run.status == "failed" and last_run.error_code == "all_invalid":
        found.append(f"The last synchronisation could use none of the {counted(last_run.counts.get('received', 0), 'record')} it received. Check the mapping.")
    elif last_run and last_run.status == "failed":
        found.append(f"The last synchronisation gave up after {counted(last_run.attempt, 'attempt')}: {last_run.error_message or last_run.error_code}")
    elif last_run and last_run.status == "partial":
        found.append(f"{counted(last_run.counts.get('invalid', 0), 'record')} in the last synchronisation could not be used. Check them, or the mapping.")
    return found


def categories(at):
    states = {(state.connection_id, state.category): state for state in SyncState.objects.all()}
    opened = {(run.connection_id, run.category): run for run in SyncRun.objects.filter(status__in=SyncRun.OPEN).only("connection_id", "category", "status", "heartbeat_at", "created_at")}
    ended = {(run.connection_id, run.category): run for run in SyncRun.objects.filter(status__in=("succeeded", "partial", "failed")).exclude(kind="single")
        .only("connection_id", "category", "status", "attempt", "counts", "error_code", "error_message").order_by("connection_id", "category", F("finished_at").desc(nulls_last=True), "-created_at").distinct("connection_id", "category")}
    running = set(opened)
    for source in Source.objects.filter(connection__isnull=False).select_related("connection").order_by("category"):
        state, stale = states.get((source.connection_id, source.category)), stale_records(source, at).count()
        last = state.last_success_at if state else None
        problems = [words for words, true in ((f"Suspended: {source.suspended_reason}", source.suspended_at), (f"{stale} records are too old to rely on.", stale), (f"The last {state.failures if state else 0} synchronisations failed.", state and state.failures),
            ("Its connection is out of service.", source.connection.status != "active"), ("It has no schedule: somebody has to start each synchronisation.", not source.sync_every_minutes)) if true]
        problems += run_problems(opened.get((source.connection_id, source.category)), ended.get((source.connection_id, source.category)), at)
        yield {"category": source.category, "label": CATEGORIES[source.category].label, "connection": source.connection.key, "lastSuccessAt": last, "ageMinutes": int((at - last).total_seconds() // 60) if last else None, "maxAgeMinutes": source.max_age_minutes,
            "nextDueAt": state.last_attempt_at + dt.timedelta(minutes=source.sync_every_minutes) if state and state.last_attempt_at and source.sync_every_minutes else None, "running": (source.connection_id, source.category) in running,
            "staleRecords": stale, "failures": state.failures if state else 0, "whenUnavailable": source.when_unavailable, "state": "failing" if stale or source.suspended_at else "attention" if problems else "ok", "problems": problems}


def scheduler(at, needed):
    last, running = scheduler_running(at)
    return {"lastRunAt": last, "state": "ok" if running or not needed else "failing", "problems": [] if running or not needed else ["Nothing has been scheduled for five minutes. Check that the worker and beat are running."]}


def work(at):
    since = at - dt.timedelta(hours=24)
    runs = dict(SyncRun.objects.filter(created_at__gte=since).values_list("status").annotate(count=Count("id")))
    finished = [(row.finished_at - row.started_at).total_seconds() for row in SyncRun.objects.filter(finished_at__gte=since, started_at__isnull=False).only("started_at", "finished_at")[:1000]]
    return {"runsLastDay": {status: runs.get(status, 0) for status in SyncRun.STATUSES}, "averageSeconds": round(sum(finished) / len(finished), 1) if finished else None, "versionsToApprove": RecordVersion.objects.filter(status="pending").count(),
        "changesToDecide": Change.objects.filter(status="pending").count(), "openConflicts": Conflict.objects.filter(status="open").count(),
        "recordsToMatch": Record.objects.filter(connection__isnull=False, internal_key__isnull=True, ignored=False).exclude(status="discontinued").count(), "invalidRecords": Record.objects.filter(sync_status="invalid", ignored=False).filter(~Q(status="discontinued")).count()}


def stopped():
    """Products that would be offered if their configuration could be used."""
    configuration = Configuration()
    return [{"id": product["id"], "name": product["name"], "problems": [{**problem, "detail": PROBLEMS[problem["problem"]]} for problem in configuration.problems[product["id"]]]} for product in configuration.products if product["id"] in configuration.problems]


def unrecorded():
    """Applications filed, since a product or collateral category first came from another system, without the copy of
    their configuration that this backend gives every application it files (snapshots.capture). Something else filed
    them: most likely the previous backend, which reads Settings and knows nothing of other systems
    (docs/integrations/CUTOVER.md). Sample applications are left out."""
    row = fetch_one("""SELECT count(*)::int AS count, min(a.reference) AS first FROM applications a
        WHERE a.created_at > (SELECT min(s.switched_at) FROM configuration_sources s WHERE s.connection_id IS NOT NULL AND NOT (s.category = ANY(%s::text[])))
        AND NOT EXISTS (SELECT 1 FROM application_configurations c WHERE c.application_id = a.id) AND coalesce(a.data->>'__demo', '') <> 'true'""",
        [[category.key for category in categories_of(INSTITUTION)]])
    problems = [f"{row['count']} applications, the first {row['first']}, were filed without the configuration they were checked against. The previous backend may still be answering. See the cut-over plan."] if row["count"] else []
    return {"count": row["count"], "firstReference": row["first"], "state": "failing" if row["count"] else "ok", "problems": problems}


def report():
    at = timezone.now()
    linked, sourced, outside = list(connections(at)), list(categories(at)), unrecorded()
    schedule, products = scheduler(at, any(entry["nextDueAt"] for entry in sourced)), stopped()
    worst = max([entry["state"] for entry in (*linked, *sourced, schedule, outside)] + ["attention" if products else "ok"], key=SEVERITY.index)
    return {"status": worst, "checkedAt": at, "mode": mode(), "connections": linked, "categories": sourced, "scheduler": schedule, "work": work(at), "productsNotOffered": products, "unrecordedApplications": outside}
