# Retiring the Node backend: inventory

> **Done (15 December 2026), on branch `chore/remove-node`** (from `6bf11c9`, the last commit
> with Node). Removed: the Node API (`api/`, `server.js`, `scripts/`, `drizzle.config.js`,
> `vercel.json`, the root `package.json` and Node's tests), the Node side of the parity harness,
> and the Node Docker and Linux deployments (`deploy/`, the root `Dockerfile`). The frontend moved
> to `frontend/` with its own `package.json`; the Django deployments in `backend/deploy/` stand
> alone; CI runs the frontend, Django and browser tests against Django only. The backend tests
> that compared Django with Node live now compare it with Node's recorded answers
> (`backend/tests/golden/`). The branch merges only after the production cut-over
> ([DEPLOY-CUTOVER.md](DEPLOY-CUTOVER.md)). The inventory below is kept as it was, for the record;
> its paths refer to `6bf11c9`.

This lists everything that exists only to run the Node backend, and what still depends on it.
**Nothing here has been removed.** Removing it is a separate change, made only with the owner's explicit approval, after the conditions below are met.

Inventory taken on 8 December 2026, on branch `feat/django-backend`.

## When removal may start

All of these must hold:

1. Production has run on Django for every route group for at least **two weeks**, with no rollback ([DEPLOY-CUTOVER.md](DEPLOY-CUTOVER.md)).
2. A restore of a post-cut-over backup has been tested on a spare machine.
3. The owner has approved removal in writing.
4. Section C is done: no remaining test or tool needs Node's backend code.

Remove in the order of section B, one pull request for each row group, with CI green after each.

## A. Keep (shared with the frontend, or still needed)

| Path | What it is | Why it stays |
|---|---|---|
| `src/config/*.js`, `src/utils/*.js` | Business rules: products, roles, workflow, KYC, collateral and so on | The frontend uses them. The Django ports (`accounts/kyc_lib.py`, `applications/*.py` and others) name them as their source. 59 Node files import them today; the frontend keeps them after Node goes. |
| `index.html` build stamp and `buildStampPlugin` (`vite.config.js`) | Drops stale display caches when a new build ships | Frontend behaviour, independent of the backend. Keep it. |
| `src/components/brand/BrandingProvider.jsx` | Branding fetch with `If-None-Match` and `version` | Works with both backends |
| `api/_lib/db/migrations/` (23 SQL files and `meta/`) | Drizzle 0000–0022, frozen | Django's `db.0001_initial` checks that Drizzle reached 0022, and on an empty database recreates that schema. The parity harness migrates its databases with them (`backend/parity/migrate-node.mjs`). Keep them as a read-only record. Section C moves the parity bootstrap off them first. |
| `drizzle.__drizzle_migrations` table (database) | Drizzle's tracking rows | Never drop it. `db.0001_initial` reads it. |
| `backend/parity/snapshots/` | Recorded Node responses | The Django-only check (`PARITY_TARGET=django`) still compares against them. They can no longer be re-recorded once Node is gone. |
| `deploy/docker/compose.yaml` services `postgres`, `redis`, `backup`, `caddy`, `cloudflared`, `clamav` | Shared infrastructure | Used by the Django stack too |

## B. Remove, in this order, once the conditions hold

### B1. Deployment wiring for Node (after two weeks with no rollback)

| Path | What it is | Replace with |
|---|---|---|
| `deploy/los.service` | systemd unit for `node server.js` | `backend/deploy/linux/los-api.service`, `los-worker.service`, `los-beat.service` |
| `deploy/los-cron` | `/etc/cron.d/los`, which calls the cron endpoint daily | Celery beat (`los-beat.service`). `install-django.sh switch` already removes the installed copy. |
| `deploy/nginx.conf` | nginx site for Node | `backend/deploy/linux/nginx-django.conf` and `los-routes.conf` |
| `deploy/setup.sh`, `deploy/update.sh` | Linux install and update for Node | `backend/deploy/linux/install-django.sh` and DEPLOY-LINUX-DJANGO.md "Updating". Fold the parts that still apply (users, Postgres, ClamAV, certbot) into one Django installer before deleting. |
| `deploy/los.env.example` | Node env template | Keep the shared keys in a Django env template (`backend/.env.example` or equivalent) |
| `Dockerfile` (repository root) | The `los-app` Node image | `backend/deploy/docker/Dockerfile` (`api` and `site` targets) |
| `deploy/docker/compose.yaml` services `app` (Node) and `migrate` (Drizzle) | Node app and migrator | Merge `backend/deploy/docker/compose.django.yaml` into `compose.yaml`: `app` becomes the edge, plus `api`, `worker`, `beat` and `django-migrate`. Drop the `node` fallback service. `migrate` stays only while new databases still need Drizzle's schema (see A). |
| `deploy/docker/update.sh`, `deploy/docker/.env.example` | Node-stack update script, env template | Update both for the merged stack, removing `LOS_SCHEDULER` and the `LOS_ROUTE_*` switches |
| The `los-app:latest` image on servers | The image used for rollback | `docker image rm los-app:latest`, last |
| `vercel.json` | Vercel routes and cron | Nothing. Vercel was dropped (self-hosted only). |

### B2. The Node backend code (after section C)

| Path | Size | What it is |
|---|---|---|
| `api/` (except `api/_lib/db/migrations/`) | 122 JS files, about 21,000 lines: `_lib` (51 files plus `crb`, `auth`, `ai`, `zra`, `prescreen`, `lms`, `kyc`, `db`), `_handlers` (24), `otp` (3), `draft` (2), `ai` (2), `v1` (1), `cron` (1) | The Node API |
| `server.js` | | Node HTTP server: site, API, in-process scheduler (`LOS_SCHEDULER`) |
| `scripts/db-migrate.js` | | Drizzle migrator. Replaced by `manage.py migrate`. For an empty database, Django's `db.0001_initial` creates the schema. |
| `scripts/create-admin.js` | | Replaced by `manage.py create_admin <email> <name>` |
| `scripts/zra-smoke-test.js` | | ZRA UAT smoke test. Port it to a management command first if it is still used (the parity ZRA UAT tests cover the endpoints). |
| `scripts/load-env.js` | | Env loader for the scripts above |
| `drizzle.config.js` | | drizzle-kit configuration |
| `vite.config.js` `localApiDevPlugin` (and the `loadEnv` passthrough for `api/*`) | about 80 lines | Serves `api/*` under `vite dev`. Replace it with a Vite `server.proxy` from `/api` to Django on `127.0.0.1:8000`. |
| `package.json` scripts `db:generate`, `db:migrate`, `create-admin`, `start` | | Node backend commands |
| `package.json` dependencies used only by `api/` and `server.js` | | `@anthropic-ai/sdk`, `@electric-sql/pglite`, `@vercel/blob`, `@vercel/functions`, `@vercel/kv`, `drizzle-orm`, `exceljs`, `formidable`, `ioredis`, `nodemailer`, `pdf-lib`, `pg`, `sirv`, `soap`; dev: `drizzle-kit`. **Keep `axios` and `dayjs`**: the frontend uses them. **Keep `swagger-ui-dist`**: Django's ZRA UAT page serves its assets (`ZRA_SWAGGER_UI_DIR`; the Docker `api` image copies the five files it needs). Check each one with a search of `src/` before removing it. |

### B3. Node backend tests

| Path | What it is | Action |
|---|---|---|
| 46 of the 54 files in `tests/*.test.js` | Vitest tests that import `api/` or `server.js` | Remove with `api/`. Their behaviour is covered by the parity suite and the Django unit tests. |
| `tests/applyProducts`, `caseOwnership`, `draftClient`, `nrc`, `rulesDiff`, `staffListFile`, `userAgent`, `workflow` `.test.js` | Frontend and shared-rule tests | **Keep** |
| `tests/helpers.js` | Test helpers | Keep the parts the remaining tests use |
| `tests/e2e/` (Playwright) | Browser journeys. Today they reach Node through `vite --mode e2e` and `localApiDevPlugin`. | **Keep.** Before B2, give `playwright.config.js` a Django `webServer` and the Vite proxy. |
| `.github/workflows/ci.yml` Node backend steps | Runs the Node tests | Keep `lint`, `build`, the remaining vitest files and the `django` job |

## C. Must change before `api/` can go

| Dependency on Node code | Where | Change needed |
|---|---|---|
| Django unit tests that run Node modules as an oracle (`subprocess` to `node`) | 16 files: `backend/tests/test_ai_content`, `application_helpers`, `batch_one`, `blob_storage`, `catalogue_validators`, `connection_validators`, `demo_wipe`, `draft_helpers`, `legacy_workflow`, `lms_read_transport`, `pdf_compat`, `policy_rules`, `privacy_partners`, `report_periods`, `security_compat`, `workflow_definition` `.py`. They import `api/_handlers/{applications,demo,privacy,settings,workflowConfig}.js` and `api/_lib/...` (`ai/*`, `blob`, `db/client`, `drafts`, `http`, `kyc/client`, `lms/frappe`, `pdf`, `prescreen/facts`, `stages`, `workflowVersions`). | Record each Node result once as a JSON fixture, while Node is still present. Then compare against the fixture. Tests that call only `src/config` or `src/utils` can keep running Node. |
| Parity harness Node parts | `backend/parity/stack.sh` (`up`, `restart-node`), `start-node.mjs`, `stop-node.ps1`, `migrate-node.mjs`, `node.env` (`PARITY_TARGET=node`) | Keep the Django-only path. Bootstrap slot databases with `manage.py migrate` (which builds the same schema through `db.0001_initial`), not Drizzle. Delete the Node launcher, recording and `PARITY_TARGET=node`. Keep the snapshots (section A). |
| Rehearsal scripts | `backend/deploy/rehearsal/takeover.sh` (Node fills the database) | Archive it with the cut-over evidence. It has no use once Node is gone. `production_copy.sh`, `sanitize.sql` and `celery.sh` remain useful. |
| Documentation | `README.md` (Vercel, `vite dev` API, Node scripts), `DEPLOY-DOCKER.md`, `DEPLOY-LINUX.md`, `backend/HANDOFF.md`, `backend/docs/coverage/*` (Node line references) | Rewrite README and the two deploy guides for Django. Keep `coverage/*` as the historical contract: its line numbers refer to the last Node commit, so record that commit hash at the top. |
| Node runtime itself | CI and servers | **Still needed** to build the frontend (`npm ci && npm run build`) and for the frontend vitest files. Only the *server* use of Node ends. |
