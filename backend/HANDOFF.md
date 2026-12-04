# Handoff: finish the Django REST backend for the Loan Origination System

You are taking over a migration already in progress. Your job: **review the work done so far,
then complete a Django REST backend that replaces the existing Node backend with zero behaviour
change for the frontend**, with complete Swagger docs. Work carefully: the owner's requirement is
"without missing anything and without breaking anything."

## Repo and environment

- Repo: `c:\Users\Mcwayz\Documents\Projects\Web Systems\lms-loan-application`, branch
  `feat/django-backend` (branched from `origin/main` @ 19a394c; the local `main` is stale, ignore it).
- Windows 11, Git Bash for shell scripts, Python 3.12 (`py -3.12`), Node 24, Docker.
- **Phases 0 and 1 may not be committed yet**: run `git status` first. Never commit or push without
  the owner's explicit OK. Never modify the Node backend (`api/`, `server.js`) while porting: it is
  the reference.
- Never read or copy values from `.env`, `.env.local` or `.env.e2e`, which hold real credentials.
  The test stacks deliberately never load them.

## The existing system

- React/Vite frontend in `src/`; Node backend in `api/` (about 21k lines):
  - 24 handler modules behind one router (`api/v1/[...path].js`, `api/_lib/http.js`);
  - 8 standalone endpoints (`/api/otp/*`, `/api/draft*`, `/api/ai/*`, `/api/cron/*`);
  - Postgres via Drizzle, with 23 migrations in `api/_lib/db/migrations`;
  - Redis for KV.
- The backend imports ~30 shared business-rule modules from `src/config/*.js` and `src/utils/*.js`
  (listed in `backend/docs/coverage/platform.md` §7). They need Python versions kept in sync with
  the JS, guarded by golden tests that run both on the same inputs.

## Decisions already made by the owner (do not re-open)

1. The Django project lives in `backend/` in this repo.
2. Background jobs: **Celery + Redis**, with Celery beat for scheduled work. This replaces
   `api/_lib/after.js` (13 call sites), `scheduler.js`, `maintenance.js` (7 daily steps, guarded by a
   `los:cron:daily:<date>` lock), `deploy/los-cron` and `LOS_SCHEDULER`.
3. **Every current path and response stays identical.** "RESTful" means rigour without renaming:
   - GET is never a write;
   - correct methods everywhere;
   - one error shape `{code, message, ...extra}`;
   - action endpoints (e.g. `POST /rules/publish`, `POST /applications/{id}/actions`) stay as
     documented sub-resources;
   - status codes stay identical.
4. Vercel is dropped: self-hosted only (Docker compose and Linux/systemd). Vercel KV moves to Redis;
   Vercel Blob moves to django-storages, keeping the same stored pathnames so existing files resolve.
5. **Stale theme/branding fix** (root cause confirmed): `deploy/nginx.conf` serves `index.html` with
   no Cache-Control, and `GET /branding` has no version or ETag, while the frontend caches branding in
   localStorage. Fix:
   - `/branding` returns a content `version` and an `ETag`, supports `If-None-Match` → 304, and sends
     `Cache-Control: no-cache`;
   - nginx and Caddy send `no-cache` for the page and `immutable` for `/assets/*`;
   - a small frontend change ties the stored theme to that version;
   - then remove the build-id workaround in `index.html` and `vite.config.js`.
6. **Keep-or-fix decisions** (`backend/docs/coverage/README.md`):
   - Fix in Django:
     - #1 non-UUID path ids → 404 (Node gives 500);
     - #2 refuse to start in production without `APP_URL`;
     - #3 GETs that write defaults → create the defaults once via a data migration or startup step,
       with identical responses;
     - #4 add `Cache-Control: no-store`, the same-origin check and an error `code` to the standalone
       `/api/otp|draft|ai` endpoints.
   - These tests are marked `@pytest.mark.fixed("#n")`, and they assert the new behaviour when run
     against Django.
   - #5 is **open** (an erased customer's email stays in older privacy audit entries): keep Node's
     behaviour until the owner decides.
   - #6–#9: keep as Node does them.
7. **Suspected Node bugs** found by the tests (the tests assert Node's current behaviour). The
   recommendation is to fix the first three in Django. **Ask the owner before changing any of them:**
   - a JSON body sent to an upload endpoint never gets a response;
   - amounts like "-5" are saved as 5;
   - a branding colour with surrounding spaces is saved as the default colour;
   - a retention period of `true` is saved as 1 day;
   - the OTP request accepts an email sent as a list;
   - the security setting keeps a repeated role twice;
   - an unchanged user name still writes an audit entry;
   - the KYC connection test sends an empty API-key header;
   - `no_consent` on `/drafts/{id}/remind` is unreachable;
   - Node caches workflow versions by number for the life of the process. Production is unaffected
     (version numbers only grow), but **don't copy the cache**: use Redis with invalidation.

## What exists (Phases 0 and 1 are complete)

### Phase 0: the contract (`backend/contract/`, `backend/docs/coverage/`)
- `contract/README.md`: conventions, e.g. camelCase keys; money and coordinates as JSON **numbers**;
  timestamps as `…sss Z`.
- `openapi.base.yaml` plus 5 `fragments/*.openapi.yaml`.
- `merge.mjs` builds `openapi.node.yaml` and fails if any route in the code is undocumented or
  anything documented isn't served. It also rewrites OpenAPI 3.0 `nullable` compositions so
  validators read them correctly. Current result: OK, 169/169.
- `docs/coverage/`:
  - `README.md`: totals, keep-or-fix list, Phase 1 result;
  - `endpoints-*.md`: one row per endpoint with gotchas; the `Django` column is yours to fill;
  - `platform.md`: all 24 tables, the formats that must match exactly, Redis keys, background jobs,
    integrations, env vars, shared modules, and a risk list.

### Phase 1: the parity tests (`backend/parity/`; read its `README.md` first)
- **What it is:** black-box HTTP tests. Node's answers are recorded as normalised snapshots, and
  Django must reproduce them; every response is also validated against the contract.
- **Final result against Node:**
  - **1,027 tests covering all 169 operations**: 963 normal plus 64 for the ZRA UAT gate;
  - record, then two full compare runs, all green;
  - 0 orphaned snapshots, 0 tests without one.
- **Stacks:** `stack.sh up|restart-node|test|down [slot]` runs isolated stacks (Postgres 18, Redis 8,
  Mailpit, Node, stubs) with ports offset by 10 × slot. The ZRA UAT set needs a stack started with
  `PARITY_ZRA_UAT=1` and the tests run with it too. Slots 0 and 1 may still be running; `down` them or
  reuse them.
- **Harness behaviour you must keep in mind:**
  - every test starts from a saved baseline: database, Redis and blob storage;
  - Node is restarted before each test file (`config.RESTART_PER_FILE`) because of its in-process
    caches;
  - the normaliser hides ids, timestamps, years in references, epoch-ms values, secrets and request
    `code`s, but keeps error `code`s;
  - outside services (KYC, ZRA, AI, LMS) are stubbed in `stubs/`.
- **To test Django:** `PARITY_TARGET=django bash backend/parity/stack.sh test <slot>`. Django is
  expected on port `53002 + 10×slot`, using the same Postgres, Redis and Mailpit as the slot. You will
  need to:
  - add a "start Django" path to `stack.sh` (keep Node's untouched);
  - point `config.BLOB_DIR` at Django's storage (`PARITY_BLOB_DIR`);
  - decide whether Django needs a restart between files. It shouldn't, if caching is done right.
- **Known gaps** (not testable without changing Node's environment or waiting out long timeouts):
  - ClamAV scan results;
  - the signed early-offer success path;
  - `role_in_workflow`;
  - SMS delivery;
  - collateral and guarantor validation;
  - AI/ZRA 504s and `zra_auth_busy`.
  Cover these with Django-side unit tests instead.

## Your tasks, in order

1. **Review (report before building).** Audit Phases 0–1:
   - **Contract accuracy:** spot-check at least 20 operations across all groups against the Node
     source.
   - **Test quality:** real assertions, not just snapshots; refusals and side effects covered;
     anything hidden with `mask=` should not hide a real difference.
   - **The harness's correctness.**
   - **Gaps.**
   Fix what is wrong (re-record from Node only, then compare twice), and list what you changed.
2. **Phase 2, Django foundation** in `backend/`:
   - **Stack:** Django 5.2 LTS, DRF, drf-spectacular, psycopg 3, Celery + Redis, django-environ,
     django-storages.
   - **Database:** models on the existing 24 tables. Django takes over migrations: the first migration
     is applied with `--fake-initial` (`platform.md` §1.2 explains drizzle's
     `drizzle.__drizzle_migrations`). **Never recreate or alter data.**
   - **Must match Node byte for byte** (`platform.md` §2), so existing users, sessions, links and stored
     data keep working:
     - scrypt passwords (N=16384, r=8, p=1, 64-byte key; the salt is the 32-char hex *string*; stored
       as `salt:hash`);
     - the `los_session` cookie (SHA-256 of the token stored; Path=/, HttpOnly, SameSite=Lax,
       Max-Age=43200; idle limit 4 h staff / 1 h customer);
     - AES-256-GCM secrets (`enc:v1:iv:tag:ct`, key = SHA-256 of trimmed `LOS_SECRETS_KEY`);
     - the HMAC-SHA256 signature seal over compact JSON of an 11-field array with **millisecond**
       timestamps;
     - TOTP (SHA1, 6 digits, 30 s, ±1, replay guard);
     - the Redis key names, TTLs and fixed-window rate limits.
     Write unit tests that check each one against values produced by the Node code.
   - **Response format:**
     - camelCase JSON;
     - money and coordinates as JSON numbers;
     - timestamps as `YYYY-MM-DDTHH:MM:SS.mmmZ`;
     - message text byte for byte, curly quotes included.
   - **Shared plumbing:**
     - the global error handler;
     - the same-origin check on writes;
     - `Cache-Control: no-store` by default;
     - security headers;
     - RBAC permission classes mirroring `api/_lib/rbac.js`;
     - the audit log.
   - **In-process caches** (two-factor roles, CRB, KYC, workflow versions) go into Redis with explicit
     invalidation when settings are saved.
3. **Phase 3, port the modules** in dependency order:
   auth/users/roles → applications/drafts/OTP/AI → workflow engine → settings/templates/branding →
   partners/privacy/ZRA → dashboard/reports → Celery tasks and beat.
   - A module is done only when its parity tests pass with `PARITY_TARGET=django`.
   - Update the `Django` and `Parity test` columns as you go.
4. **Phase 4, Swagger:**
   - drf-spectacular at `/api/docs`, `/api/redoc` and `/api/schema`;
   - every endpoint fully described: schemas, examples, error codes, auth;
   - CI fails on any schema warning;
   - diff the Django schema against `backend/contract/openapi.node.yaml`.
5. **Phase 5, cut-over:**
   - route path groups to Django one at a time in `deploy/nginx.conf` and `deploy/docker/Caddyfile`,
     with both backends on the same database;
   - add Redis to the systemd deployment (`deploy/setup.sh`);
   - update the Dockerfile, compose, `DEPLOY-*.md` and CI;
   - apply the branding/cache fix.
6. **Phase 6** (only with the owner's sign-off): remove the Node backend, the Vercel files and the
   build-id workaround.

## Working rules

- Node is the truth. If Django and a snapshot disagree, Django is wrong unless the difference is a
  recorded keep-or-fix decision marked `@pytest.mark.fixed("#n")`.
- Never re-record snapshots from Django. Snapshots come from Node only (`PARITY_MODE=record` is
  refused for Django).
- Keep each phase reviewable: one module group per change. Report progress per phase, list anything
  you couldn't make identical, and ask the owner before deviating from any decision above.
