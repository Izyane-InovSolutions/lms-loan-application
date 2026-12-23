"""Real infrastructure failures, for configuration from other systems (docs/integrations/RECOVERY.md).

Not a unit test, and pytest doesn't collect it. It starts PostgreSQL and Redis in Docker containers of its own, runs
real Celery workers and beat against them, and stops, pauses, restarts and kills them while synchronisations run:

    cd backend
    python tests/drill_integrations_infrastructure.py --out <folder>
    python tests/drill_integrations_infrastructure.py --out <folder> --only worker_killed redis_down

The containers are configured as deploy/docker/compose.yaml configures production's (PostgreSQL 18 on a volume, Redis
8 with an append-only file), bound to 127.0.0.1, and removed with their volumes at the end. The drill reads no .env
file and uses no database but its own. Waits the LOS measures in minutes (a lease of 15, a message lost after 5, a
retry's back-off, a day without confirmation) are shortened by moving recorded times back, never by changing the
code: the failure itself is real each time. The other system is the tests' stand-in (integration_case.Provider),
which follows no vendor's specification."""
import argparse
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
POSTGRES, REDIS = "los-drill-postgres", "los-drill-redis"
CATEGORY = "interest_rates"
EXTRA = 59  # products besides the one in force: with two to a page, a full retrieval asks for 30 pages
LOST_AFTER = 6  # minutes: a queued run nobody started in five has lost its message (sync.restart)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, help="a folder for the evidence: one JSON file and a log of every process")
    parser.add_argument("--only", nargs="*", help="the scenarios to run, by name (all by default)")
    parser.add_argument("--pg-port", type=int, default=55691)
    parser.add_argument("--redis-port", type=int, default=56691)
    parser.add_argument("--keep", action="store_true", help="leave the containers running at the end")
    return parser.parse_args()


ARGS = arguments()
OUT = Path(ARGS.out).resolve()
OUT.mkdir(parents=True, exist_ok=True)

# Nothing of the shell's own configuration reaches the LOS: only what the drill sets, and what Windows needs to start a
# process.
for name in [name for name in os.environ if name.upper().startswith(("LOS_", "DJANGO_", "CELERY_", "DATABASE_", "REDIS_", "NODE_", "EMAIL_", "ZRA_", "CRB_", "AWS_", "APP_URL"))]:
    del os.environ[name]
os.environ.update({
    "DATABASE_URL": f"postgres://los:drill@127.0.0.1:{ARGS.pg_port}/los_parity",
    "REDIS_URL": f"redis://127.0.0.1:{ARGS.redis_port}/0",
    "DJANGO_SETTINGS_MODULE": "los.settings",
    "DJANGO_ENV": "test",
    "CELERY_TASK_ALWAYS_EAGER": "false",
    "LOS_SECRETS_KEY": secrets.token_hex(32),  # a key of the drill's own, the same in every process
    "LOS_INTEGRATION_PRIVATE_HOSTS": "127.0.0.1",  # the stand-in listens on this machine
    "LOS_INTEGRATIONS_SECONDS": "5",  # beat's tick, every 5 seconds instead of 60
    "EMAIL_HOST": "127.0.0.1", "EMAIL_PORT": "9",  # no mail goes anywhere
    "APP_URL": "http://127.0.0.1:9",
    "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8",
})


# ---------------------------------------------------------------------------
# The containers
# ---------------------------------------------------------------------------


def docker(*args, check=True):
    done = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=180)
    if check and done.returncode:
        raise RuntimeError(f"docker {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout.strip()


def reachable(container):
    try:
        if container == POSTGRES:
            import psycopg
            with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=2) as connection:
                connection.execute("SELECT 1")
        else:
            import redis
            redis.Redis.from_url(os.environ["REDIS_URL"], socket_connect_timeout=2, socket_timeout=2).ping()
        return True
    except Exception:  # noqa: BLE001 - not yet
        return False


def until_reachable(container, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if reachable(container):
            return
        time.sleep(0.5)
    raise RuntimeError(f"{container} isn't reachable")


def containers_up():
    for name in (POSTGRES, REDIS):
        if docker("ps", "-aq", "--filter", f"name=^{name}$"):
            raise SystemExit(f"{name} exists already. Remove it first: docker rm -f -v {name}")
    docker("run", "-d", "--name", POSTGRES, "--label", "los.drill=1", "-p", f"127.0.0.1:{ARGS.pg_port}:5432",
        "-e", "POSTGRES_USER=los", "-e", "POSTGRES_PASSWORD=drill", "-e", "POSTGRES_DB=los_parity", "-e", "TZ=Africa/Lusaka", "postgres:18-alpine")
    docker("run", "-d", "--name", REDIS, "--label", "los.drill=1", "-p", f"127.0.0.1:{ARGS.redis_port}:6379",
        "redis:8-alpine", "redis-server", "--appendonly", "yes", "--maxmemory-policy", "noeviction")
    until_reachable(POSTGRES)
    until_reachable(REDIS)


def containers_down():
    for name in (POSTGRES, REDIS):
        docker("rm", "-f", "-v", name, check=False)


def schema():
    """Node's migrations first, as on every deployment so far, then Django's."""
    done = subprocess.run(["node", str(BACKEND / "parity" / "migrate-node.mjs")], capture_output=True, text=True, cwd=BACKEND.parent, timeout=300)
    if done.returncode:
        raise RuntimeError(f"Node's migrations: {done.stderr or done.stdout}")
    import django
    django.setup()
    from django.core.management import call_command
    call_command("migrate", interactive=False, verbosity=0)
    call_command("ensure_defaults", verbosity=0)


# ---------------------------------------------------------------------------
# The processes
# ---------------------------------------------------------------------------


class Process:
    """A Celery worker or beat of the drill's own: started, killed outright, started again."""

    def __init__(self, name, ready, *args):
        self.name, self.ready, self.args, self.popen, self.times = name, ready, args, None, 0

    def start(self):
        self.times += 1
        self.log = OUT / f"{self.name}-{self.times}.log"
        self.popen = subprocess.Popen([sys.executable, "-m", "celery", "-A", "los", *self.args], cwd=BACKEND, env=dict(os.environ), stdout=open(self.log, "wb"),  # noqa: SIM115 - the child keeps it
            stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        deadline = time.monotonic() + 120
        while self.ready not in self.text():
            if self.popen.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"{self.name} didn't start: {self.text()[-3000:]}")
            time.sleep(0.3)
        return self

    def text(self):
        return self.log.read_text(encoding="utf-8", errors="replace") if self.log.exists() else ""

    @property
    def alive(self):
        return bool(self.popen) and self.popen.poll() is None

    def kill(self):
        """Without warning: TerminateProcess on Windows, SIGKILL elsewhere."""
        if self.alive:
            self.popen.kill()
            self.popen.wait(30)


def worker(name):
    return Process(name, "ready.", "worker", "-P", "solo", "-Q", "los", "-n", f"{name}@drill", "-l", "INFO", "--without-gossip", "--without-mingle")


BEAT = Process("beat", "beat: Starting...", "beat", "-l", "INFO", "-s", str(OUT / "beat-schedule"))
WORKERS = []


def workers(count):
    """So many workers running, and beat."""
    for running in [process for process in WORKERS if not process.alive]:
        WORKERS.remove(running)
    while len(WORKERS) < count:
        WORKERS.append(worker(f"w{len(WORKERS) + 1}-{int(time.time()) % 100000}").start())
    while len(WORKERS) > count:
        WORKERS.pop().kill()
    if not BEAT.alive:
        BEAT.start()


def stop_everything():
    for process in [*WORKERS, BEAT]:
        process.kill()
    WORKERS.clear()


# ---------------------------------------------------------------------------
# The LOS, the other system, and what is checked
# ---------------------------------------------------------------------------


class Failed(Exception):
    pass


def world():
    """An LMS in force for interest rates, with one product matched and approved, and 59 more it lists."""
    global desk, lms, provider, Reply, product
    from applications import activation
    from tests._integration_servers import Reply
    from tests.integration_case import Desk, Provider, forget, product

    # Whether Node still serves some routes is asked over HTTP, and is the cut-over's concern (CUTOVER.md); the drill
    # answers it as the tests do. Nothing else of the LOS is replaced.
    activation.routes_check = lambda: {**activation.check("routes", "Every route is served by this backend", True, "Asked."), "other": [], "unanswered": []}
    forget()

    class Drilled(Provider):
        """The tests' stand-in, slowed down, or failing from a given page on."""

        def __init__(self):
            super().__init__()
            self.pause, self.fail_from, self.pages = 0.0, None, 0

        def reply(self, request):
            url = urlsplit(request["path"])
            if url.path == "/v1/products":
                self.pages += 1
                if self.fail_from and int(parse_qs(url.query).get("page", ["1"])[0]) >= self.fail_from:
                    return Reply(503, json_body={"error": "maintenance"})
            answer = super().reply(request)
            if url.path == "/v1/products":
                answer.delay = self.pause
            return answer

    provider = Drilled().start()
    desk = Desk(provider)
    lms = desk.connect("lms")
    desk.ready(lms, CATEGORY)
    # A switch needs a scheduler that runs (sources.deployment_checks): beat, and a worker that has taken its tick.
    from integrations.sync import scheduler_running
    from django.utils import timezone
    workers(1)
    wait("the scheduler's first tick", lambda: scheduler_running(timezone.now())[1], timeout=60)
    desk.agree(desk.switch(lms, CATEGORY))
    provider.lists["products"] += [product(id=str(200 + number), code=f"PX{number:03}") for number in range(EXTRA)]


def fresh():
    from django.db import close_old_connections, connections
    close_old_connections()
    for connection in connections.all():
        if connection.connection is not None and not connection.is_usable():
            connection.close()


def wait(what, check, timeout=150, every=0.5, reconnect=True):
    deadline, last = time.monotonic() + timeout, None
    while time.monotonic() < deadline:
        if reconnect:
            fresh()
        try:
            found = check()
        except Exception as error:  # noqa: BLE001 - the database may be coming back
            found, last = None, f"{type(error).__name__}: {str(error).splitlines()[0] if str(error) else ''}"
        if found:
            return found
        time.sleep(every)
    raise Failed(f"Timed out waiting for {what}" + (f" (the last try raised {last})" if last else ""))


def run_of(id):
    from integrations.models import SyncRun
    return SyncRun.objects.get(id=id)


def ask(category=CATEGORY, connection=None):
    answer = desk.ask(connection or lms, category)
    if answer.status_code != 200:
        raise Failed(f"Asking for a synchronisation: {answer.status_code} {answer.content[:300]}")
    return answer.json()["id"]


def finished(id):
    return run_of(id).status in ("succeeded", "partial", "failed", "cancelled")


def entry():
    return provider.lists["products"][0]


def new_rate(scenario, percent):
    """The other system changes the rate of the product in force: what a successful run files as a pending version."""
    entry()["pricing"]["rate"], entry()["rev"] = str(percent), entry()["rev"] + 1
    scenario.note(f"The LMS now says {percent}% for product 101")
    return round(percent / 100, 6)


def picture():
    from django.db.models import Count

    from integrations.models import Record, RecordVersion, SyncRun
    records = Record.objects.filter(connection_id=lms, category=CATEGORY)
    pending = RecordVersion.objects.filter(record__connection_id=lms, record__category=CATEGORY, record__external_id="101", status="pending")
    offered = desk.offered()
    return {
        "records": records.count(),
        "recordsTwice": records.values("external_id").annotate(times=Count("id")).filter(times__gt=1).count(),
        "notActive": records.exclude(status="active").count(),
        "versions": RecordVersion.objects.filter(record__connection_id=lms, record__category=CATEGORY).count(),
        "approved": sorted([str(version.id), version.number, version.decided_by_name, json.dumps(version.values, sort_keys=True, default=str)]
            for version in RecordVersion.objects.filter(record__connection_id=lms, status="approved")),
        "pending101": [round(float(version.values["interestRate"]), 6) for version in pending],
        "offeredRate": offered and offered["interestRate"],
        "openRuns": SyncRun.objects.filter(status__in=SyncRun.OPEN).count(),
    }


def advisory_locks():
    from staff.db import fetch_one
    return fetch_one("SELECT count(*)::int AS held FROM pg_locks WHERE locktype = 'advisory'")["held"]


def backdate(id, **minutes):
    """As if so many minutes had gone by since the recorded time: the only part of a scenario that isn't real."""
    from django.db.models import F
    from django.utils import timezone

    from integrations.models import SyncRun
    SyncRun.objects.filter(id=id).update(**{field: F(field) - timezone.timedelta(minutes=value) for field, value in minutes.items()})


def due_now(id):
    from django.utils import timezone

    from integrations.models import SyncRun
    SyncRun.objects.filter(id=id, status="retrying").update(next_attempt_at=timezone.now())


def retry_until_finished(scenario, id, *, lease=False):
    """A run another worker held: after its lease, the tick takes it back, and the retry runs when it is due."""
    from integrations.sync import LEASE
    if lease:
        backdate(id, heartbeat_at=LEASE.total_seconds() / 60 + 1)
        scenario.note(f"Moved the heartbeat back {LEASE} and a minute, as if the lease had run out")
        wait("the tick to take the run back", lambda: run_of(id).status == "retrying")
        scenario.note("The tick took it back: retrying")
    due_now(id)
    wait("the retry to finish", lambda: finished(id))
    return run_of(id)


class Scenario:
    def __init__(self, name, title):
        self.name, self.title, self.notes, self.checks, self.outcome, self.started = name, title, [], [], None, time.time()

    def note(self, text):
        line = f"[{time.time() - self.started:7.1f}s] {text}"
        print(f"  {line}", flush=True)
        self.notes.append(line)

    def check(self, label, ok, detail=None):
        detail = detail.decode("utf-8", "replace") if isinstance(detail, bytes) else detail
        self.checks.append({"check": label, "passed": bool(ok), **({"detail": detail} if detail is not None else {})})
        print(f"  {'PASS' if ok else 'FAIL'} {label}" + (f" ({detail})" if detail is not None and not ok else ""), flush=True)
        if not ok:
            raise Failed(label)

    def unchanged(self, before, after, *ignore):
        changed = {key: (before[key], after[key]) for key in before if key not in ignore and before[key] != after[key]}
        self.check("Nothing that was in force or approved changed: records, versions, approvals, the rate offered", not changed, changed or None)


SCENARIOS = {}


def scenario(name, title):
    def register(function):
        SCENARIOS[name] = (title, function)
        return function
    return register


def history(run):
    from integrations.models import SyncItem
    return list(SyncItem.objects.filter(run_id=run).values_list("external_id", "outcome"))


def noted_once(run):
    """What a run did with each record: unchanged and skipped ones are counted, the rest named, and none twice."""
    counts, named = run_of(run).counts, [external_id for external_id, _ in history(run)]
    return len(named) == len(set(named)) == counts["received"] - counts.get("unchanged", 0) - counts.get("skipped", 0)


def settled(s, run, rate, before):
    """After a scenario's run succeeded: exactly one pending version, with the new rate; nothing else moved."""
    after = picture()
    s.check("One pending version for product 101, with the new rate, and only one", after["pending101"] == [rate], after["pending101"])
    s.check("The rate offered is still the approved one", after["offeredRate"] == before["offeredRate"], (before["offeredRate"], after["offeredRate"]))
    s.check("No record twice, none retired, none added", after["recordsTwice"] == 0 and after["notActive"] == 0 and after["records"] == before["records"], after)
    s.check("Every approval before is still there, unchanged", after["approved"] == before["approved"])
    s.check("No advisory lock is left held", advisory_locks() == 0)
    s.check("The run's history names each record once, and every one that wasn't unchanged", noted_once(run), history(run))
    s.check("It received every record: 60, and 59 were unchanged", (run_of(run).counts["received"], run_of(run).counts["unchanged"]) == (1 + EXTRA, EXTRA), run_of(run).counts)
    desk.approve(CATEGORY)
    s.check("Once approved by a second person, the new rate is offered", picture()["offeredRate"] == rate, picture()["offeredRate"])


# ---------------------------------------------------------------------------
# The scenarios
# ---------------------------------------------------------------------------


@scenario("warm_up", "A run through a real worker, with nothing failing, so that every later run finds 60 records")
def warm_up(s):
    workers(1)
    run = ask()
    wait("the run to finish", lambda: finished(run))
    s.check("It succeeded", run_of(run).status == "succeeded", run_of(run).status)
    after = picture()
    s.check("60 records, none twice", after["records"] == 1 + EXTRA and after["recordsTwice"] == 0, after)


@scenario("worker_killed", "A Celery worker is killed outright in the middle of a run, and another starts")
def worker_killed(s):
    workers(1)
    before = picture()
    rate = new_rate(s, 2.6)
    provider.pause, start = 0.4, provider.pages
    run = ask()
    wait("the run to be retrieving", lambda: run_of(run).status == "running" and provider.pages >= start + 3)
    WORKERS[0].kill()
    s.note(f"Killed the worker on page {provider.pages - start}")
    time.sleep(3)
    held = run_of(run)
    s.check("The run is left as it was: running, held by the worker that is gone", held.status == "running" and held.attempt == 1, (held.status, held.attempt))
    s.unchanged(before, picture(), "openRuns")
    provider.pause = 0.05
    workers(1)
    s.note("Started another worker; beat ticks every 5 seconds")
    time.sleep(20)
    s.check("Nobody takes the run back while its lease may still be held", run_of(run).status == "running")
    finished_run = retry_until_finished(s, run, lease=True)
    s.check("It succeeded on its second attempt", (finished_run.status, finished_run.attempt) == ("succeeded", 2), (finished_run.status, finished_run.attempt))
    settled(s, run, rate, before)


@scenario("delivered_twice_competing_workers", "Three workers compete for four runs, each delivered three times; six people ask for the same run at once")
def delivered_twice(s):
    from integrations.models import Record
    from integrations.tasks import synchronise
    from tests.integration_case import Colleague
    workers(3)
    others = ("amount_limits", "tenures", "fees")
    desk.publish(lms, *others)
    provider.pause = 0.05
    runs = [ask(category) for category in (CATEGORY, *others)]
    for id in runs:
        for _ in range(2):
            synchronise.apply_async(args=[id])
    s.note(f"Asked for {len(runs)} runs; each task was sent twice more, so three workers receive {3 * len(runs)} deliveries")
    wait("every run to finish", lambda: all(finished(id) for id in runs))
    outcomes = [(run_of(id).category, run_of(id).status, run_of(id).attempt) for id in runs]
    s.check("Each ran once and succeeded", all(status == "succeeded" and attempt == 1 for _, status, attempt in outcomes), outcomes)
    s.check("Each run's history names each record once, and every one that wasn't unchanged", all(noted_once(id) for id in runs), [run_of(id).counts for id in runs])
    for category in others:
        s.check(f"{category}: 60 records, none twice", Record.objects.filter(connection_id=lms, category=category).count() == 1 + EXTRA)
    time.sleep(2)
    received = {process.name: process.text().count("Task los.integrations.synchronise[") for process in WORKERS}
    s.note(f"Deliveries each worker received: {received}")
    s.check("More than one worker took part", sum(1 for count in received.values() if count) > 1, received)

    people, answers = [Colleague("admin") for _ in range(6)], []
    gate = threading.Barrier(len(people))

    def at_once(person):
        from django.db import connection
        try:
            gate.wait()
            answer = person.send("/integrations/syncs", {"connectionId": lms, "category": CATEGORY, "kind": "full"})
            answers.append((answer.status_code, answer.json().get("code"), answer.json().get("id")))
        finally:
            connection.close()

    threads = [threading.Thread(target=at_once, args=(person,)) for person in people]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    s.note(f"Six people asked at once: {sorted((status, code) for status, code, _ in answers)}")
    made = [id for status, _, id in answers if status == 200]
    s.check("Exactly one run was made; the others were told one is under way (409 sync_in_progress)",
        len(made) == 1 and sorted(code for status, code, _ in answers if status != 200) == ["sync_in_progress"] * 5, answers)
    wait("that run to finish", lambda: finished(made[0]))
    s.check("It succeeded", run_of(made[0]).status == "succeeded")


@scenario("postgres_paused", "PostgreSQL stops answering for 20 seconds in the middle of a run (docker pause)")
def postgres_paused(s):
    workers(1)
    before = picture()
    rate = new_rate(s, 2.7)
    provider.pause, start = 0.4, provider.pages
    run = ask()
    wait("the run to be retrieving", lambda: run_of(run).status == "running" and provider.pages >= start + 3)
    docker("pause", POSTGRES)
    s.note(f"Paused PostgreSQL on page {provider.pages - start}")
    time.sleep(20)
    docker("unpause", POSTGRES)
    s.note("PostgreSQL answers again")
    wait("the run to finish", lambda: finished(run))
    done = run_of(run)
    s.check("The run waited, and succeeded on its first attempt", (done.status, done.attempt) == ("succeeded", 1), (done.status, done.attempt, done.error_code))
    settled(s, run, rate, before)


@scenario("postgres_restarted", "PostgreSQL shuts down in the middle of a run, stays down 15 seconds, and starts again")
def postgres_restarted(s):
    workers(1)
    before = picture()
    rate = new_rate(s, 2.8)
    provider.pause, start = 0.4, provider.pages
    run = ask()
    wait("the run to be retrieving", lambda: run_of(run).status == "running" and provider.pages >= start + 3)
    docker("stop", POSTGRES)
    s.note(f"Stopped PostgreSQL on page {provider.pages - start} (a fast shutdown: every session ended)")
    time.sleep(15)
    docker("start", POSTGRES)
    until_reachable(POSTGRES)
    s.note("PostgreSQL started again, on the same volume")
    fresh()
    s.unchanged(before, picture(), "openRuns")
    held = run_of(run)
    s.note(f"The run as the database has it: {held.status}, attempt {held.attempt}")
    s.check("Nothing of the run was written", held.status == "running" and not held.items.exists(), held.status)
    s.check("The worker is still running", all(process.alive for process in WORKERS))
    done = retry_until_finished(s, run, lease=True)
    s.check("It succeeded on its second attempt, on the same worker", (done.status, done.attempt) == ("succeeded", 2), (done.status, done.attempt))
    settled(s, run, rate, before)


@scenario("write_interrupted", "The worker's connection is ended while its transaction has written everything but not committed")
def write_interrupted(s):
    from django.db import transaction

    from integrations.models import SyncState
    from staff.db import fetch_one
    workers(1)
    before = picture()
    rate = new_rate(s, 2.9)
    provider.pause, start = 0.3, provider.pages
    run = ask()
    wait("the run to be retrieving", lambda: run_of(run).status == "running" and provider.pages >= start + 2)
    with transaction.atomic():
        SyncState.objects.select_for_update().get(connection_id=lms, category=CATEGORY)
        s.note("Holding the lock the worker takes last, just before it commits (finish)")
        def waiting_on_us():
            with transaction.atomic():  # a savepoint: a failed look leaves the lock held
                # Within a transaction PostgreSQL answers pg_stat_activity from the snapshot of its first look (queries and
                # transaction ids; waits are read live), so each look starts a new one.
                fetch_one("SELECT pg_stat_clear_snapshot()::text AS cleared")
                return fetch_one("SELECT pid, backend_xid::text AS xid, wait_event_type || '/' || wait_event AS waits, left(query, 400) AS query, "
                    "query ILIKE '%%integration_sync_states%%' AND query ILIKE '%%FOR UPDATE%%' AS finishing "
                    "FROM pg_stat_activity WHERE pg_backend_pid() = ANY(pg_blocking_pids(pid))")
        blocked = wait("the worker to be waiting for it, with its writes made", waiting_on_us, reconnect=False)
        s.note(f"Waiting behind it ({blocked['waits']}): {blocked['query'][:160]}")
        s.check("What waits is the run's last step before it commits: the lock on its category's state (finish)", blocked["finishing"], blocked["query"][:200])
        s.check("Its transaction had written rows (PostgreSQL gave it a transaction id)", blocked["xid"] is not None, blocked)
        fetch_one("SELECT pg_terminate_backend(%s) AS ended", [blocked["pid"]])
        s.note(f"Ended the worker's connection (backend {blocked['pid']}, transaction {blocked['xid']})")
    time.sleep(3)
    held = run_of(run)
    s.note(f"The run as the database has it: {held.status}, attempt {held.attempt}")
    s.check("Everything it had written was rolled back: no history, no version", not held.items.exists() and picture()["pending101"] == before["pending101"])
    s.unchanged(before, picture(), "openRuns")
    done = retry_until_finished(s, run, lease=held.status == "running")
    s.check("It succeeded when tried again", done.status == "succeeded", (done.status, done.attempt))
    settled(s, run, rate, before)


@scenario("provider_fails_midway", "The other system fails on page 4 of 30")
def provider_fails_midway(s):
    workers(1)
    before = picture()
    rate = new_rate(s, 3.0)
    provider.pause, provider.fail_from = 0.05, 4
    run = ask()
    wait("the run to give up for now", lambda: run_of(run).status in ("retrying", "failed", "succeeded"))
    held = run_of(run)
    s.check("It will try again later", held.status == "retrying", (held.status, held.error_code))
    s.check("What three pages said was not written, and nothing on the other 27 pages was taken as gone", not held.items.exists())
    s.unchanged(before, picture(), "openRuns")
    provider.fail_from = None
    done = retry_until_finished(s, run)
    s.check("The retry succeeded", (done.status, done.attempt) == ("succeeded", 2), (done.status, done.attempt))
    settled(s, run, rate, before)


@scenario("redis_down", "Redis stops in the middle of a run; a run is asked for while it is down; it starts again")
def redis_down(s):
    from integrations.models import SyncRun
    workers(1)
    before = picture()
    rate = new_rate(s, 3.1)
    provider.pause, start = 0.4, provider.pages
    run = ask()
    wait("the run to be retrieving", lambda: run_of(run).status == "running" and provider.pages >= start + 3)
    connected = WORKERS[0].text().count("Connected to redis")
    docker("stop", REDIS)
    s.note(f"Stopped Redis on page {provider.pages - start}")
    wait("the run to stop", lambda: run_of(run).status != "running", timeout=90)
    held = run_of(run)
    s.check("Without Redis the connection's limits can't be kept, so it stops asking, to try again later", (held.status, held.error_code) == ("retrying", "store_unavailable"), (held.status, held.error_code))
    s.check("Nothing it had read was written", not held.items.exists())
    s.unchanged(before, picture(), "openRuns")
    reading = desk.maker.get("/api/v1/products")
    s.check("Applicants can still read the products on offer", reading.status_code == 200, reading.status_code)
    report = desk.maker.get("/api/v1/integrations/health")
    shown = report.status_code == 200 and next(found for found in report.json()["connections"] if found["id"] == lms)
    from integrations.providers.http import STORE_UNAVAILABLE
    s.check("The health report answers within its contract: the circuit is open, because nothing is asked, and it says why", shown and (shown["circuit"], shown["recentFailures"], shown["state"]) == ("open", 0, "attention") and STORE_UNAVAILABLE in shown["problems"],
        report.content[:300] if not shown else shown)
    again = desk.ask(lms, CATEGORY)
    s.check("Asking again finds that run waiting: one at a time", again.status_code == 409 and again.json().get("runId") == run, again.content[:300])
    docker("start", REDIS)
    until_reachable(REDIS)
    s.note("Redis started again")
    wait("the worker to connect again", lambda: WORKERS[0].text().count("Connected to redis") > connected, timeout=120)
    done = retry_until_finished(s, run)
    s.check("Tried again when it was due, it succeeded", (done.status, done.attempt) == ("succeeded", 2), (done.status, done.attempt))
    settled(s, run, rate, before)

    connected = WORKERS[0].text().count("Connected to redis")
    docker("stop", REDIS)
    s.note("Stopped Redis again")

    before, rate = picture(), new_rate(s, 3.2)
    started = time.monotonic()
    answer = desk.ask(lms, CATEGORY)
    s.note(f"Asked for a run with Redis down: {answer.status_code} in {time.monotonic() - started:.1f}s")
    s.check("The request is accepted and the run recorded", answer.status_code == 200 and run_of(answer.json()["id"]).status in SyncRun.OPEN, answer.content[:300])
    second = answer.json()["id"]
    reading = desk.maker.get("/api/v1/products")
    s.check("Applicants can still read the products on offer", reading.status_code == 200, reading.status_code)
    # With the broker unreachable the web process runs the task itself, in a thread (core/after.py, as Node did). It
    # stops where Redis is needed, before asking the other system.
    wait("the web process to try it, as the broker can't take it", lambda: run_of(second).status == "retrying", timeout=60)
    held = run_of(second)
    s.check("Tried here at once, it stopped before asking anything, to be tried again", (held.status, held.error_code, held.attempt) == ("retrying", "store_unavailable", 1), (held.status, held.error_code, held.attempt))
    s.check("Nothing it could have read was written", not held.items.exists())
    s.unchanged(before, picture(), "openRuns")
    docker("start", REDIS)
    until_reachable(REDIS)
    s.note("Redis started again")
    wait("the worker to connect again", lambda: WORKERS[0].text().count("Connected to redis") > connected, timeout=120)
    done = retry_until_finished(s, second)
    s.check("Tried again by the schedule when it was due, it succeeded", (done.status, done.attempt) == ("succeeded", 2), (done.status, done.attempt))
    settled(s, second, rate, before)


@scenario("redis_restarted", "Redis restarts with a run waiting in its queue; then the queue is lost outright")
def redis_restarted(s):
    import redis as redis_client
    stop_everything()
    before = picture()
    rate = new_rate(s, 3.3)
    provider.pause = 0.05
    run = ask()
    time.sleep(2)  # the append-only file is written every second
    queued = redis_client.Redis.from_url(os.environ["REDIS_URL"]).llen("los")
    docker("restart", REDIS)
    until_reachable(REDIS)
    kept = redis_client.Redis.from_url(os.environ["REDIS_URL"]).llen("los")
    s.note(f"Messages waiting in the queue: {queued} before the restart, {kept} after")
    s.check("The append-only file kept the message", kept >= 1 and kept == queued, (queued, kept))
    workers(1)
    wait("the run to finish", lambda: finished(run))
    done = run_of(run)
    s.check("It ran from the kept message, once", (done.status, done.attempt) == ("succeeded", 1), (done.status, done.attempt))
    settled(s, run, rate, before)

    stop_everything()
    before, rate = picture(), new_rate(s, 3.4)
    run = ask()
    redis_client.Redis.from_url(os.environ["REDIS_URL"]).flushall()
    s.note("Emptied Redis, as a restart without an append-only file would")
    workers(1)
    time.sleep(15)
    s.check("Nothing is left to deliver it: still queued", run_of(run).status == "queued")
    backdate(run, created_at=LOST_AFTER)
    s.note(f"Moved the run's creation back {LOST_AFTER} minutes: its message counts as lost")
    wait("the tick to send it again, and a worker to run it", lambda: finished(run))
    done = run_of(run)
    s.check("It succeeded on its first attempt", (done.status, done.attempt) == ("succeeded", 1), (done.status, done.attempt))
    settled(s, run, rate, before)


@scenario("application_restarted", "Every background process (worker and beat) stops at once in the middle of a run, and starts again")
def application_restarted(s):
    workers(1)
    before = picture()
    rate = new_rate(s, 3.5)
    provider.pause, start = 0.4, provider.pages
    run = ask()
    wait("the run to be retrieving", lambda: run_of(run).status == "running" and provider.pages >= start + 3)
    stop_everything()
    s.note(f"Killed the worker and beat on page {provider.pages - start}. The web process only queues runs, so it plays no part here")
    time.sleep(3)
    provider.pause = 0.05
    workers(1)
    s.note("Started a worker and beat again")
    time.sleep(15)
    s.check("Nobody takes the run back while its lease may still be held", run_of(run).status == "running")
    done = retry_until_finished(s, run, lease=True)
    s.check("It succeeded on its second attempt", (done.status, done.attempt) == ("succeeded", 2), (done.status, done.attempt))
    settled(s, run, rate, before)


@scenario("prolonged_outage", "The other system is down through every attempt, and for longer than its values may be relied on; then it returns")
def prolonged_outage(s):
    from integrations.models import SyncState
    from integrations.sync import MOST_ATTEMPTS
    from staff.db import fetch_one
    from tests.integration_case import age
    workers(1)
    before = picture()
    notices = fetch_one("SELECT count(*)::int AS n FROM notifications WHERE title LIKE %s", ["%could not be retrieved%"])["n"]
    provider.pause = 0.0
    provider.broken(Reply(503, json_body={"error": "maintenance"}))
    run = ask()
    seen = []
    for _ in range(MOST_ATTEMPTS + 1):
        wait("the attempt to end", lambda: run_of(run).status in ("retrying", "failed"))
        seen.append(run_of(run).status)
        if seen[-1] == "failed":
            break
        due_now(run)
        wait("the next attempt to start", lambda: run_of(run).status != "retrying" or run_of(run).attempt > len(seen))
    done = run_of(run)
    s.note(f"Attempts: {seen}")
    s.check(f"It gave up after {MOST_ATTEMPTS} attempts", (done.status, done.attempt) == ("failed", MOST_ATTEMPTS), (done.status, done.attempt))
    s.check("Administrators were told", fetch_one("SELECT count(*)::int AS n FROM notifications WHERE title LIKE %s", ["%could not be retrieved%"])["n"] > notices)
    s.check("The failure is in the audit trail", fetch_one("SELECT count(*)::int AS n FROM audit_log WHERE action = 'integrations.sync_failed' AND entity_id = %s", [str(run)])["n"] == 1)
    s.check("The failures are counted", SyncState.objects.get(connection_id=lms, category=CATEGORY).failures >= 1)
    s.unchanged(before, picture(), "openRuns")
    age(CATEGORY, 1441)
    s.note("Moved the last confirmation back a day and a minute: longer than the policy relies on them (maxAgeMinutes 1440)")
    s.check("The product stops being offered: its rate is too old to rely on", desk.offered() is None)
    # Five failed requests in a row opened the connection's circuit: for circuitOpenSeconds nothing is asked of it.
    from core.kv import kv
    from integrations.models import Connection
    from integrations.providers.http import Http
    _, opened = Http(Connection.objects.get(id=lms))._keys()
    shown = next((entry for entry in desk.maker.get("/api/v1/integrations/health").json()["connections"] if entry["id"] == lms), None)
    s.check("Its circuit is open, and the health report says so", bool(kv.get(opened)) and shown and shown["circuit"] == "open" and shown["recentFailures"] >= 5, shown)
    provider.mended()
    asked = len(provider.requests)
    again = ask()
    wait("the run to find the circuit open", lambda: run_of(again).status == "retrying")
    s.check("While the circuit is open the run waits, and nothing is asked", (run_of(again).error_code, len(provider.requests)) == ("circuit_open", asked), (run_of(again).error_code, len(provider.requests) - asked))
    kv.delete(opened)
    s.note("Ended the circuit's wait early, as its own expiry (circuitOpenSeconds, 300) would: the only part of this that isn't real")
    due_now(again)
    wait("a new run to finish", lambda: finished(again))
    s.check("When the other system returns, a run succeeds", run_of(again).status == "succeeded", run_of(again).status)
    after = picture()
    s.check("The product is offered again, at the rate approved before", after["offeredRate"] == before["offeredRate"], (before["offeredRate"], after["offeredRate"]))
    s.check("Nothing new to approve: the values were the same", after["pending101"] == [] and after["approved"] == before["approved"])


@scenario("throughput", "Eight systems at once, each asked for a full run of 60 records: by one worker, then by three. The queue's depth, runs a minute, database connections and lock waits, measured")
def throughput(s):
    """Measured, not asserted: how long depends on the machine. What is checked is that every run came out right."""
    import redis

    from staff.db import fetch_one
    broker = redis.Redis.from_url(os.environ["REDIS_URL"])
    provider.pause = 0.0
    systems = [lms]
    for number in range(2, 9):
        connection = desk.connect(f"lms-{number}")
        desk.publish(connection, CATEGORY)
        systems.append(connection)
    s.note(f"{len(systems)} connections to the stand-in, each with its own mapping for {CATEGORY}")

    def round_of(label, count):
        workers(count)
        started, depth, open_connections, waiting = time.monotonic(), [], 0, 0
        runs = [ask(CATEGORY, connection) for connection in systems]
        asked = time.monotonic() - started
        while not all(finished(id) for id in runs) and time.monotonic() - started < 600:
            depth.append(broker.llen("los"))
            found = fetch_one("SELECT (SELECT count(*)::int FROM pg_stat_activity WHERE datname = current_database()) AS open, (SELECT count(*)::int FROM pg_locks WHERE NOT granted) AS waiting")
            open_connections, waiting = max(open_connections, found["open"]), max(waiting, found["waiting"])
            time.sleep(0.25)
        spent = time.monotonic() - started
        done = [(run_of(id).status, run_of(id).attempt, run_of(id).counts.get("received")) for id in runs]
        s.check(f"{label}: every run succeeded, once, with 60 records", all(entry == ("succeeded", 1, 1 + EXTRA) for entry in done), done)
        took = sorted((run_of(id).finished_at - run_of(id).started_at).total_seconds() for id in runs)
        s.note(f"{label}: {len(runs)} runs in {spent:.1f} s ({len(runs) / spent * 60:.0f} a minute); asking for all {len(runs)} took {asked * 1000:.0f} ms; "
            f"each run {took[0]:.2f} to {took[-1]:.2f} s; the queue held at most {max(depth or [0])} messages; at most {open_connections} database connections; "
            f"at most {waiting} lock requests waiting at once")
        return spent

    round_of("First retrieval by each new connection, one worker", 1)
    one = round_of("Nothing changed, one worker", 1)
    three = round_of("Nothing changed, three workers", 3)
    s.note(f"Three workers took {three / one:.2f} of the time one did")
    s.check("No advisory lock is left held", advisory_locks() == 0)


@scenario("history_protected", "What was approved during the drill is still there, and the database refuses to change it")
def history_protected(s):
    from django.db import DatabaseError, transaction

    from integrations.models import RecordVersion, SyncRun
    approved = RecordVersion.objects.filter(record__connection_id=lms, status="approved").order_by("number")
    s.note(f"{approved.count()} approved versions of the rate, from {approved.first().number} to {approved.last().number}")
    s.check("No run is left open", not SyncRun.objects.filter(status__in=SyncRun.OPEN).exists(), list(SyncRun.objects.filter(status__in=SyncRun.OPEN).values_list("status", flat=True)))
    s.check("No advisory lock is left held", advisory_locks() == 0)
    try:
        with transaction.atomic():
            RecordVersion.objects.filter(id=approved.first().id).update(values={"interestRate": "0.99"})
        refused = False
    except DatabaseError as error:
        refused = True
        s.note(f"Refused: {str(error).splitlines()[0]}")
    s.check("The database refuses to change an approved version", refused)


# ---------------------------------------------------------------------------


def reset_open_runs(s):
    """After a failed scenario: a run it left open would refuse every later one (one at a time). It is given a minute to
    end; one still open is ended here, by the drill and said so, never counted as anything the LOS did."""
    from integrations.models import SyncRun
    try:
        wait("the failed scenario's runs to end", lambda: not SyncRun.objects.filter(status__in=SyncRun.OPEN).exists(), timeout=60)
    except Failed:
        ended = list(SyncRun.objects.filter(status__in=SyncRun.OPEN).values_list("id", "status"))
        SyncRun.objects.filter(status__in=SyncRun.OPEN).update(status="failed", lease=None, error_code="drill_reset", error_message="Ended by the drill after a failed scenario.")
        s.note(f"The drill ended runs the failed scenario left open: {ended}")


def main():
    chosen = ["warm_up", *[name for name in SCENARIOS if name != "warm_up" and (not ARGS.only or name in ARGS.only)]]
    results, began = [], time.time()
    print(f"Containers on 127.0.0.1:{ARGS.pg_port} (PostgreSQL) and :{ARGS.redis_port} (Redis); evidence in {OUT}", flush=True)
    containers_up()
    try:
        schema()
        world()
        for name in chosen:
            title, function = SCENARIOS[name]
            print(f"\n== {name}: {title}", flush=True)
            s = Scenario(name, title)
            try:
                function(s)
                s.outcome = "passed"
            except Exception as error:  # noqa: BLE001 - recorded, and the next scenario starts from a known state
                s.outcome = "failed"
                s.note(f"{type(error).__name__}: {error}")
                s.notes.append(traceback.format_exc())
                for container in (POSTGRES, REDIS):
                    docker("unpause", container, check=False)
                    docker("start", container, check=False)
                    until_reachable(container)
                fresh()
                provider.pause, provider.fail_from = 0.0, None
                provider.mended()
                reset_open_runs(s)
            results.append({"scenario": name, "title": title, "outcome": s.outcome, "seconds": round(time.time() - s.started, 1), "checks": s.checks, "notes": s.notes})
    finally:
        stop_everything()
        try:
            provider.stop()
        except NameError:
            pass
        if not ARGS.keep:
            containers_down()
    summary = {"when": time.strftime("%Y-%m-%d %H:%M:%S"), "seconds": round(time.time() - began), "python": sys.version.split()[0], "results": results,
        "passed": sum(result["outcome"] == "passed" for result in results), "failed": sum(result["outcome"] == "failed" for result in results)}
    (OUT / "drill.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(f"\n{summary['passed']} passed, {summary['failed']} failed, in {summary['seconds']} s. Evidence: {OUT / 'drill.json'}")
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
