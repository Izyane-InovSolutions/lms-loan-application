"""Session setup for the parity tests: seed once, then start every test from the baseline."""

import os
import pickle
import shutil
import subprocess
import time

import httpx
import pytest

from harness import config, db, mail, people, snapshots, stubs
from harness.client import Api, Recorder

BASELINE_FILE = config.RUN_DIR / f"baseline-{config.TARGET}.pickle"

# GETs that create default rows the first time they run (keep-or-fix #3). Calling them
# before the baseline is taken means no test depends on being the first to call them.
WARM_UP = [
    "/api/v1/settings", "/api/v1/stages", "/api/v1/workflow", "/api/v1/admin/workflow",
    "/api/v1/admin/templates", "/api/v1/legal/terms", "/api/v1/legal/privacy",
    "/api/v1/admin/legal/terms", "/api/v1/admin/legal/privacy", "/api/v1/roles",
    "/api/v1/rules", "/api/v1/branding", "/api/v1/products",
]


def _wait_for_backend() -> None:
    deadline = time.monotonic() + 30
    while True:
        try:
            # Node: a real API route. Django: its health check, so tests can run while modules are
            # still being ported (Phase 3).
            probe = "/api/v1/branding" if config.TARGET == "node" else "/healthz"
            if httpx.get(config.BASE_URL + probe, timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            pytest.exit(f"No backend is answering at {config.BASE_URL}. Start it first (backend/parity/README.md).", returncode=2)
        time.sleep(0.5)


def _seed_and_warm_up(conn) -> None:
    for role, (email, name) in people.STAFF.items():
        db.create_user(conn, email=email, name=name, role=role)
    email, name = people.CUSTOMER
    db.create_user(conn, email=email, name=name, role="customer", password=None)

    admin = Api(Recorder(), "warm-up")
    if config.TARGET == "django":
        # Django creates these defaults when the database is set up (keep-or-fix #3), so the
        # warm-up only touches them, and tolerates routes not ported yet.
        admin.login(people.email("admin"))
        for path in WARM_UP:
            admin.get(path, record=False, check_contract=False)
        admin.post("/api/v1/auth/logout", record=False, check_contract=False)
        return
    admin.login(people.email("admin"))
    for path in WARM_UP:
        admin.get(path, record=False, check_contract=False, expect=200)
    admin.post("/api/v1/auth/logout", record=False, check_contract=False)


@pytest.fixture(scope="session")
def stub_server():
    server = stubs.start(config.STUB_PORT)
    yield server
    server.shutdown()


@pytest.fixture(scope="session")
def baseline(stub_server):
    _wait_for_backend()
    conn, r = db.connect(), db.redis_client()
    seeded = conn.execute("SELECT count(*) FROM users").fetchone()[0] > 0
    if seeded and not BASELINE_FILE.exists():
        pytest.exit(
            "The parity database already has data but no saved baseline. Recreate the services: "
            "docker compose -f backend/parity/compose.yaml down, then up, and restart the backend.",
            returncode=2,
        )
    if seeded:
        saved = pickle.loads(BASELINE_FILE.read_bytes())
    else:
        _seed_and_warm_up(conn)
        # The warm-up's sign-in counts toward the rate limits; no test should inherit that.
        for key in r.scan_iter("los:login*"):
            r.delete(key)
        saved = db.capture(conn, r)
        BASELINE_FILE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE_FILE.write_bytes(pickle.dumps(saved))
    yield conn, r, saved
    conn.close()


@pytest.fixture(autouse=True, scope="module")
def _fresh_backend_per_file():
    """A fresh Node process for each test file (config.RESTART_PER_FILE), so nothing a test
    left in process memory reaches another file. Within a file, tests that change cached
    settings restore them themselves."""
    if config.RESTART_PER_FILE and not config.RESTART_PER_TEST:
        stack = config.PARITY_DIR / "stack.sh"
        bash = os.environ.get("PARITY_BASH") or shutil.which("bash") or "bash"
        result = subprocess.run([bash, str(stack), "restart-node", str(config.SLOT)], capture_output=True, text=True)
        if result.returncode != 0:
            pytest.exit(f"Could not restart Node on slot {config.SLOT}:\n{result.stdout}\n{result.stderr}", returncode=2)
        _wait_for_backend()
    yield


@pytest.fixture(autouse=True)
def _reset(baseline):
    conn, r, saved = baseline
    if config.RESTART_PER_TEST:
        # Start the fresh process *before* restoring the baseline. /healthz does not
        # start background work; every old afterResponse promise has been terminated.
        stack = config.PARITY_DIR / "stack.sh"
        bash = os.environ.get("PARITY_BASH") or shutil.which("bash") or "bash"
        result = subprocess.run([bash, str(stack), "restart-node", str(config.SLOT)], capture_output=True, text=True)
        if result.returncode != 0:
            pytest.exit(f"Could not isolate Node test on slot {config.SLOT}:\n{result.stdout}\n{result.stderr}", returncode=2)
    db.restore(conn, r, saved)
    mail.clear()
    stubs.reset()


def pytest_collection_modifyitems(items):
    if not config.DEMO_ACCESS:
        refused = pytest.mark.skip(reason="Django has no demo access in production (fix #19): run these on a stack started with PARITY_ZRA_UAT=1")
        for item in items:
            if item.get_closest_marker("demo"):
                item.add_marker(refused)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    setattr(item, f"rep_{report.when}", report)


@pytest.fixture
def recorder(request):
    rec = Recorder()
    yield rec
    report = getattr(request.node, "rep_call", None)
    if report is None or not report.passed:
        return
    # Behaviour Django changes on purpose (keep-or-fix list) has no Node snapshot to match.
    fixed = request.node.get_closest_marker("fixed")
    if config.TARGET == "django" and fixed and not fixed.kwargs.get("snapshot", False):
        return
    snapshots.check(request.node, rec.exchanges)


@pytest.fixture
def anon(recorder) -> Api:
    return Api(recorder, "anonymous")


@pytest.fixture
def signed_in(recorder):
    """signed_in("loan_officer") → an Api signed in as that seeded person; "customer" signs in
    with an emailed code (customer@parity.test)."""

    def make(role: str) -> Api:
        api = Api(recorder, role)
        if role == "customer":
            api.login_customer(people.email("customer"))
        else:
            api.login(people.email(role))
        return api

    return make
