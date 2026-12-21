# Parity tests

Black-box HTTP tests of the Django backend. Every exchange is compared with the snapshot recorded
from the Node backend (the reference, now retired), so Django must reproduce Node's answers
exchange for exchange. Every response is also validated against
`backend/contract/openapi.node.yaml`. The snapshots are evidence and are never re-recorded.

## Running

Needs Docker and the Python venv:

```bash
python3.12 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/parity/requirements.txt   # Scripts/python on Windows

bash backend/parity/stack.sh up 0          # Postgres 18, Redis 8, Mailpit, then Django on :53002
bash backend/parity/stack.sh test 0 -q     # compare against the snapshots
bash backend/parity/stack.sh restart-django 0   # pick up code changes
bash backend/parity/stack.sh down 0
```

A **slot** is an isolated stack (ports offset by 10 × slot), so several runs can go side by side:
slot 0 uses Django :53002, Postgres :55432, Redis :56379, Mailpit :58025 (UI) / :51025 (SMTP), stubs :57001.

Django runs with `stack.env` (test-only values, passed to Compose explicitly too) plus the slot's
ports, so the repo's `.env` files are never read. No test ever talks to a real outside service.
`up` creates the schema with `manage.py migrate` on the slot's empty database and runs background
tasks inline (eager Celery). The server's `/healthz` must answer before testing. Files default to
`.run/slot-N/django/blob` (`PARITY_BLOB_DIR` overrides this). A restart fails if its port remains
occupied; do not take an occupied port or an old health response for a successful start.

Run Django unit tests from `backend/` with a separate service slot. The compatibility tests'
Redis default is slot 3 (`LOS_COMPAT_REDIS_URL` overrides it); pair it with slot 3 Postgres via
`DATABASE_URL`. Do not run parity on that same service slot concurrently.

## Swagger on a slot

The stacks run as production, where Django has no API documentation and no demo sign-in. Start Django
as a test environment instead to browse it and use "Try it out" (sign in with
`POST /api/v1/auth/demo` and `{"role":"admin"}`):

```bash
PARITY_ZRA_UAT=1 bash backend/parity/stack.sh up 0    # http://127.0.0.1:53002/api/docs
```

The tests marked `demo` need demo sign-in, so they are skipped on an ordinary slot and
run on one started this way: `PARITY_ZRA_UAT=1 bash backend/parity/stack.sh test 0 -m demo`.
`test_demo_production.py` is the reverse: it checks that production refuses sample users.

## How a test works

- **Baseline.** On a fresh stack, the session seeds one user per built-in role plus a customer
  (`harness/people.py`, password `parity-password-123`), calls the GETs that create default rows,
  and saves a baseline (database and Redis). **Every test starts from exactly that baseline**, and
  Mailpit and the stub call log are emptied.
- **Isolation.** Django keeps no settings in process memory and its eager tasks finish before it
  answers, so restoring the baseline before each test is enough; the server is not restarted.
- **Fixtures.** `anon` (signed out) and `signed_in("loan_officer")`, which returns an `Api` signed in
  as that person (`"customer"` signs in with an emailed code). Several in one test are fine.
- **Requests.** `api.get/post/put/patch/delete(path, json=…, files=…, expect=200)`:
  - Every exchange is compared with the test's snapshot (`snapshots/<file>/<test>.json`).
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
  already pointed at the stub (`ZRA_BASE_URL`, set by `stack.sh`). Use `stubs.calls("/kyc")` to assert what was sent.
- **Direct database access** (`harness/db.py`: `connect()`, `create_user(...)`): for setup the API can't
  do, and for asserting rows. Prefer the API.
- **Behaviour Django changes on purpose** (keep-or-fix #1–#4 in `backend/docs/coverage/README.md`):
  mark the test `@pytest.mark.fixed("#1")`, and assert the new behaviour itself.

## Rules

1. Node was the truth, and its snapshots still are. If a response disagrees with a snapshot, fix
   Django; behaviour changed on purpose is an owner-approved keep-or-fix item, marked `fixed`.
2. A test without a snapshot cannot get one any more (recording needed the Node backend): it
   asserts Django's answers itself, and is marked `fixed` so no snapshot is looked for.
   A list whose query has no `ORDER BY` has no fixed order: it is named in `UNORDERED`
   (`harness/snapshots.py`), and its entries are compared in any order. `userCounts` on the overview
   is the only one.
3. Cover every operation: the main success path, refusal when signed out and with the wrong role,
   every error `code` reachable without exotic setup, and the side effects (audit entries via
   `GET /api/v1/audit`, emails via Mailpit, rows via the API).
