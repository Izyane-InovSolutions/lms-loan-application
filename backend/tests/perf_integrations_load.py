"""Load on configuration from other systems, at 100, 1,000 and 10,000 records, and what happens at 50,000
(docs/integrations/PERFORMANCE.md). Not collected with the suite: timings depend on the machine, so nothing here
asserts a duration, only that the work came out right. Run it by its path, from backend/, against a database and a
Redis database nothing else is using:

    python -m pytest tests/perf_integrations_load.py -p no:cacheprovider -s -q
    python -m pytest tests/perf_integrations_load.py -p no:cacheprovider -s -q -k 1000

For each size it measures, through the real synchronisation and the real endpoints:
- a full synchronisation that finds everything new, one that finds nothing changed, and one asking only for what
  changed (1 % of the records): time, processor time, queries, and the most memory Python held;
- approving every new version through the API, 500 at a time;
- the configuration in force, and GET /api/v1/products, on one thread and on eight;
- the same eight threads while a synchronisation writes and a second person approves: whether anything waits for a
  lock, and how many database connections are open.

The other system is the tests' stand-in, in this process, so its own work (JSON) is in the processor time."""
import statistics
import threading
import time
import tracemalloc
import uuid

import pytest
from django.core.management import call_command
from django.db import connection as database, connections
from django.test import Client
from django.utils import timezone

from applications import activation
from integrations import effective, sync
from integrations.models import Record, RecordVersion, Source, SyncRun
from staff.db import fetch_one
from workflow.versions import invalidate
from .integration_case import REQUEST, Desk, Provider, forget, ok, product, scheduler_running

THREADS = 8
LIMITS = {"maxAttempts": 1, "connectTimeoutMs": 2000, "readTimeoutMs": 60000, "backoffMs": 100, "requestsPerMinute": 600, "maxRecords": 20000, "maxPages": 1000, "maxResponseKb": 20480}
PAGE = 200
OTHERS = {"loan_products": lambda i: {"name": f"Loan {i}", "form": "personal", "available": True}, "amount_limits": lambda i: {"minAmount": str(1000 + i % 9 * 500), "maxAmount": str(50000 + i % 7 * 10000)},
    "tenures": lambda i: {"minTenure": 1, "maxTenure": 12 + i % 4 * 12}, "fees": lambda i: {"facilityFee": f"0.0{1 + i % 5}", "facilityFeeType": "percent"}, "debt_service_ratios": lambda i: {"repaymentShare": f"0.{3 + i % 3}"}}


def varied(count):
    """`count` products, no two alike: rates from 1.5 % to 4.4 %, and their own codes and names."""
    return [product(id=f"p{i}", code=f"PL{i:05d}", title=f"Loan {i}", pricing={"rate": f"{1.5 + i % 30 / 10:.1f}"}) for i in range(count)]


def spread(samples):
    samples = sorted(samples)
    p95 = samples[max(0, round(0.95 * len(samples)) - 1)]
    return f"median {statistics.median(samples) * 1000:8.1f} ms  p95 {p95 * 1000:8.1f} ms  (n={len(samples)})"


class Measured:
    """Time, processor time and every query this thread's connection makes. Counted as they are made, not from
    Django's query log, which keeps only the last 9,000 and would count nothing once full."""

    def __init__(self, label):
        self.label, self.queries = label, 0

    def count(self, execute, sql, params, many, context):
        self.queries += 1
        return execute(sql, params, many, context)

    def __enter__(self):
        self.wrapped = database.execute_wrapper(self.count)
        self.wrapped.__enter__()
        self.wall, self.cpu = time.perf_counter(), time.process_time()
        return self

    def __exit__(self, *args):
        self.wall, self.cpu = time.perf_counter() - self.wall, time.process_time() - self.cpu
        self.wrapped.__exit__(*args)
        print(f"  {self.label:<52} {self.wall:8.2f} s  processor {self.cpu:7.2f} s  queries {self.queries:6d}", flush=True)


@pytest.fixture
def load(transactional_db, settings, monkeypatch):
    call_command("ensure_defaults", verbosity=0)
    invalidate()
    settings.LOS_INTEGRATION_PRIVATE_HOSTS = ["127.0.0.1"]
    monkeypatch.setattr(activation, "routes_check", lambda: {**activation.check("routes", "Every route is served by this backend", True, "Asked."), "other": [], "unanswered": []})
    forget()
    scheduler_running()
    with Provider() as provider:
        yield Desk(provider)
    forget()
    invalidate()


def run_once(desk, connection, kind="full"):
    made = ok(desk.ask(connection, "interest_rates", kind))["id"]
    sync.run(made)
    return SyncRun.objects.get(id=made)


BATCHES = []  # how long each request of approve_all took, to show whether later ones are slower


def approve_all(desk):
    ids = [str(id) for id in RecordVersion.objects.filter(status="pending", record__internal_key__isnull=False).values_list("id", flat=True)]
    BATCHES.clear()
    for start in range(0, len(ids), 500):
        started = time.perf_counter()
        ok(desk.checker.send("/integrations/versions/decisions", {"versionIds": ids[start:start + 500], "decision": "approve", "note": "Compared with the price list"}))
        BATCHES.append(time.perf_counter() - started)
    return len(ids)


def in_force(connection, count):
    """The other five categories a product needs, as synchronisation leaves them, and every category's source."""
    at = timezone.now()
    for category, made in OTHERS.items():
        records = Record.objects.bulk_create([Record(id=uuid.uuid4(), category=category, connection_id=connection, external_id=f"p{i}", internal_key=f"loan-{i}", status="active", sync_status="synced", confirmed_at=at)
            for i in range(count)], batch_size=2000)
        RecordVersion.objects.bulk_create([RecordVersion(id=uuid.uuid4(), record=record, number=1, values=made(i), checksum=f"{category}-{i}", status="approved", decided_by_name="Checker")
            for i, record in enumerate(records)], batch_size=2000)
    for category in (*OTHERS, "interest_rates"):
        Source.objects.update_or_create(category=category, defaults={"connection_id": connection, "max_age_minutes": 1440, "internal_records": "keep"})


def listing(count, rounds):
    client = Client()

    def once():
        answer = client.get("/api/v1/products")
        assert answer.status_code == 200
        return answer

    shown = once().json()["products"]
    assert sum(1 for entry in shown if entry["id"].startswith("loan-") and entry["enabled"]) == count
    timings = []
    for _ in range(rounds):
        started = time.perf_counter()
        once()
        timings.append(time.perf_counter() - started)
    return timings


def together(per_thread, also=None):
    """Eight threads asking for the products, and whatever else is given, at once. Errors are reported, never swallowed."""
    timings, errors, lock, most = [], [], threading.Lock(), [0]

    def reader():
        mine = Client()
        try:
            for _ in range(per_thread):
                started = time.perf_counter()
                answer = mine.get("/api/v1/products")
                spent = time.perf_counter() - started
                if answer.status_code != 200:
                    errors.append(answer.status_code)
                with lock:
                    timings.append(spent)
                    most[0] = max(most[0], fetch_one("SELECT count(*)::int AS n FROM pg_stat_activity WHERE datname = current_database()")["n"])
        except Exception as error:  # noqa: BLE001 - reported below
            errors.append(repr(error))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=reader) for _ in range(THREADS)] + ([threading.Thread(target=also)] if also else [])
    started = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors, errors
    return timings, time.perf_counter() - started, most[0]


@pytest.mark.parametrize("count", [100, 1000, 10000])
def test_load(load, count):
    desk = load
    rounds, per_thread = (15, 10) if count <= 1000 else (5, 2)
    print(f"\n[{count} records]", flush=True)
    desk.provider.lists["products"] = varied(count)
    connection = desk.connect("lms", limits=LIMITS)
    desk.publish(connection, "interest_rates", request={**REQUEST, "pagination": {**REQUEST["pagination"], "size": PAGE}})

    with Measured("full synchronisation, everything new"):
        first = run_once(desk, connection)
    assert first.status == "succeeded" and first.counts["new"] == count, first.counts

    Record.objects.filter(connection_id=connection, category="interest_rates").update(internal_key=None)
    for record in Record.objects.filter(connection_id=connection, category="interest_rates").only("id", "external_id"):
        Record.objects.filter(id=record.id).update(internal_key=f"loan-{record.external_id[1:]}")
    with Measured(f"approving {count} versions through the API, 500 at a time"):
        approved = approve_all(desk)
    assert approved == count
    print(f"  {'each request of 500 (first, slowest, last)':<52} {BATCHES[0]:8.2f} s {max(BATCHES):8.2f} s {BATCHES[-1]:8.2f} s", flush=True)
    in_force(connection, count)

    with Measured("full synchronisation, nothing changed"):
        steady = run_once(desk, connection)
    assert steady.status == "succeeded" and steady.counts["unchanged"] == count, steady.counts
    tracemalloc.start()
    run_once(desk, connection)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(f"  {'most memory Python held, full synchronisation':<52} {peak / 1024 / 1024:8.1f} MB", flush=True)

    changed = [f"p{i}" for i in range(0, count, 100)]
    for entry in desk.provider.lists["products"]:
        if entry["id"] in changed:
            entry["pricing"]["rate"], entry["rev"] = "9.9", entry["rev"] + 1
    desk.provider.changed = changed
    with Measured(f"changes only, {len(changed)} of {count} changed"):
        incremental = run_once(desk, connection, "incremental")
    assert incremental.status == "succeeded" and incremental.counts["modified"] == len(changed), incremental.counts
    approve_all(desk)

    with Measured("the configuration in force, built once"):
        built = effective.Configuration()
        assert sum(1 for entry in built.products if entry["id"].startswith("loan-") and entry["enabled"]) == count
    print(f"  {'GET /products, one thread':<52} {spread(listing(count, rounds))}", flush=True)
    alone, wall, most = together(per_thread)
    print(f"  {'GET /products, eight threads':<52} {spread(alone)}  {len(alone) / wall:6.1f} a second  connections {most}", flush=True)

    # While a synchronisation writes what changed, and a second person approves it.
    for entry in desk.provider.lists["products"]:
        if entry["id"] in changed:
            entry["pricing"]["rate"], entry["rev"] = "8.8", entry["rev"] + 1
    outcome = {}

    def writer():
        try:
            outcome["run"] = run_once(desk, connection)
            outcome["approved"] = approve_all(desk)
        finally:
            connections.close_all()

    busy, wall, most = together(per_thread, writer)
    assert outcome["run"].status == "succeeded" and outcome["approved"] == len(changed), outcome
    print(f"  {'GET /products, eight threads, while it writes':<52} {spread(busy)}  {len(busy) / wall:6.1f} a second  connections {most}", flush=True)
    assert fetch_one("SELECT count(*)::int AS n FROM pg_locks WHERE locktype = 'advisory'")["n"] == 0


def test_fifty_thousand_records_are_refused_before_they_are_all_read(load):
    """More than a connection takes (maxRecords, at most 20,000): refused, with nothing written, and without holding all
    50,000 in memory."""
    desk = load
    desk.provider.lists["products"] = varied(50000)
    connection = desk.connect("lms", limits=LIMITS)
    desk.publish(connection, "interest_rates", request={**REQUEST, "pagination": {**REQUEST["pagination"], "size": 1000}})
    print("\n[50000 records]", flush=True)
    tracemalloc.start()
    with Measured("a synchronisation of 50,000, refused"):
        run = run_once(desk, connection)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(f"  {'most memory Python held':<52} {peak / 1024 / 1024:8.1f} MB  pages asked for {sum(1 for path in desk.provider.paths() if path.startswith('/v1/products'))}", flush=True)
    assert (run.status, run.error_code) == ("failed", "too_many_records") and not Record.objects.filter(connection_id=connection).exists()
