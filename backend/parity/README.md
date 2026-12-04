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
PARITY_TARGET=django bash backend/parity/stack.sh test 0 -q             # Django on :53002 (later phases)
bash backend/parity/stack.sh down 0
```

A **slot** is an isolated stack (ports offset by 10 × slot), so several runs can go side by side:
slot 0 uses Node :53001, Postgres :55432, Redis :56379, Mailpit :58025 (UI) / :51025 (SMTP), stubs :57001.

The Node server runs from an empty folder with `node.env`, so the repo's `.env` files are never read.
No test ever talks to a real outside service.

## How a test works

- **Baseline.** On a fresh stack, the session seeds one user per built-in role plus a customer
  (`harness/people.py`, password `parity-password-123`), calls the GETs that create default rows,
  and saves a baseline (database and Redis). **Every test starts from exactly that baseline**, and
  Mailpit and the stub call log are emptied.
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
   differs between runs, mask it or normalise it. Never record a flaky snapshot.
3. Cover every operation: the main success path, refusal when signed out and with the wrong role,
   every error `code` reachable without exotic setup, and the side effects (audit entries via
   `GET /api/v1/audit`, emails via Mailpit, rows via the API).
