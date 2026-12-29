# Parity tests

Black-box HTTP tests that run unchanged against the Node backend (the reference) and the Django
backend. Node's answers are recorded as snapshots, and Django must reproduce them exchange for
exchange. Every response is also validated against `backend/contract/openapi.node.yaml`.

## Running

Needs Docker, Node (with `npm install` done) and the Python venv:

```bash
py -3.12 -m venv backend/.venv
backend/.venv/Scripts/python -m pip install -r backend/parity/requirements.txt   # bin/python on Linux

bash backend/parity/stack.sh up 0                      # Postgres 18, Redis 8, Mailpit + Node on :53001
bash backend/parity/stack.sh test 0 -q                 # compare against the snapshots
PARITY_MODE=record bash backend/parity/stack.sh test 0 tests/test_x.py   # (re)record from Node
bash backend/parity/stack.sh up-django 0               # migrate and start Django on :53002
PARITY_TARGET=django bash backend/parity/stack.sh test 0 -q
bash backend/parity/stack.sh down 0
```

A **slot** is an isolated stack (ports offset by 10 × slot), so several runs can go side by side:
slot 0 uses Node :53001, Postgres :55432, Redis :56379, Mailpit :58025 (UI) / :51025 (SMTP), stubs :57001.

The Node server runs from an empty folder with `node.env`, so the repo's `.env` files are never read.
No test ever talks to a real outside service.

`migrate-node.mjs` invokes Drizzle directly against explicitly allowed loopback test
databases. It does not import the deployment env loader in `scripts/db-migrate.js`.
Compose explicitly uses `parity/node.env` to avoid automatic env-file discovery.

Use a fresh slot for Django if Node has already seeded a slot: baseline files are specific to
their target. `up-django` runs on services created by `up`, applies Django migrations and enables
eager Celery tasks. `restart-django` picks up code changes. The server's `/healthz` must answer
before testing; implemented auth must pass warm-up, while unported warm-up paths are tolerated.
Files default to `.run/slot-N/django/blob` (`PARITY_BLOB_DIR` overrides this).

On Windows the Node launcher records its native PID, so stopping the Git Bash wrapper cannot
leave an older server and environment behind. A restart fails if its port remains occupied.
Old stacks started before this launcher may need their old Node process stopped once before
restarting. Do not interpret an occupied port or an old health response as successful startup.

Run Django unit tests from `backend/` with a separate service slot. The compatibility tests'
Redis default is slot 3 (`LOS_COMPAT_REDIS_URL` overrides it); pair it with slot 3 Postgres via
`DATABASE_URL`. Do not run parity on that same service slot concurrently.

## Swagger on a slot

The stacks run as production, where Django has no API documentation and no demo sign-in. Start Django
as a test environment instead to browse it and use "Try it out" (sign in with
`POST /api/v1/auth/demo` and `{"role":"admin"}`):

```bash
PARITY_ZRA_UAT=1 bash backend/parity/stack.sh up-django 0    # http://127.0.0.1:53002/api/docs
```

The tests marked `demo` need demo sign-in, so against Django they're skipped on an ordinary slot and
run on one started this way: `PARITY_TARGET=django PARITY_ZRA_UAT=1 bash backend/parity/stack.sh test 0 -m demo`.
`test_demo_production.py` is the reverse: it checks that production refuses sample users.

## How a test works

- **Baseline.** On a fresh stack, the session seeds one user per built-in role plus a customer
  (`harness/people.py`, password `parity-password-123`), calls the GETs that create default rows,
  and saves a baseline (database and Redis). **Every test starts from exactly that baseline**, and
  Mailpit and the stub call log are emptied.
- **Node background isolation.** Node is now restarted before each test's baseline restore:
  its after-response work can otherwise survive into the next test and consume sequence ids
  or insert rows after the reset. This was reproduced during takeover. The default is strict
  isolation; `PARITY_RESTART_EACH_TEST=0` restores the older per-file restart for diagnosis.
  Django runs eager Celery tasks and does not restart between tests. Use separate slots for
  simultaneous target runs.
- **Fixtures.** `anon` (signed out) and `signed_in("loan_officer")`, which returns an `Api` signed in
  as that person (`"customer"` signs in with an emailed code). Several in one test are fine.
- **Requests.** `api.get/post/put/patch/delete(path, json=…, files=…, expect=200)`:
  - Every exchange is recorded into the test's snapshot (`snapshots/<file>/<test>.json`).
  - `expect=` asserts the status. Left out, the snapshot alone decides.
  - `record=False` leaves setup steps out of the snapshot.
  - `check_contract=False` only for responses the contract doesn't describe (unknown routes).
  - `mask=("field",)` hides a value that is random by nature.
  - Ids, timestamps, dates, hex ids and known secret keys are normalised automatically
    (`harness/normalise.py`). Ids keep their identity within a test (`<id:1>`).
- **Calendar labels:** successful report payloads have their exact Lusaka dates and period labels
  asserted against the live calendar before only `dates` becomes a period-specific token.
  Values, rates, counts and other report fields remain compared. UAT request bodies canonicalize
  only the configured local stub origin to the original slot-1 address, retaining paths/queries.
- **Email:** `harness/mail.py`: `messages_to(addr)`, `body(id)`, `latest_code(addr)`.
- **Outside services:** `harness/stubs.py`. Put handlers in `stubs/<area>.py` with
  `@route("POST", "/kyc/…")`, and point the backend at `config.STUB_URL` through Settings. ZRA is
  already pointed at `<STUB_URL>/zra`. Use `stubs.calls("/kyc")` to assert what was sent.
- **Direct database access** (`harness/db.py`: `connect()`, `create_user(...)`): for setup the API can't
  do, and for asserting rows. Prefer the API.
- **Behaviour Django changes on purpose** (keep-or-fix #1–#4 in `backend/docs/coverage/README.md`):
  mark the test `@pytest.mark.fixed("#1")`, and assert the new behaviour itself when `config.TARGET == "django"`.

## Rules

1. Node is the truth. If a response disagrees with the contract, check the Node code. Fix the
   contract fragment if the contract is wrong, then rerun `node backend/contract/merge.mjs`.
2. A snapshot must be stable: record once, then compare at least twice against Node. If a value
   differs between runs, mask it or normalise it. Never record a flaky snapshot. A list whose
   query has no `ORDER BY` has no fixed order: name it in `UNORDERED` (`harness/snapshots.py`),
   and its entries are compared in any order. `userCounts` on the overview is the only one.
3. Cover every operation: the main success path, refusal when signed out and with the wrong role,
   every error `code` reachable without exotic setup, and the side effects (audit entries via
   `GET /api/v1/audit`, emails via Mailpit, rows via the API).
