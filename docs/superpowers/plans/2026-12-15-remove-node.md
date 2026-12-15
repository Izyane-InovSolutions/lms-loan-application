# Remove the Node backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The repository holds only the Django backend (`backend/`) and the React/Vite frontend (`frontend/`); everything that exists only for the Node backend is gone, with every check still green.

**Architecture:** Freeze Node's answers first (golden fixtures for every test that still calls `api/`), then move the frontend into `frontend/` with its own `package.json` and delete the Node API in the same step, then make the parity harness, Docker and Linux deployments, and CI stand on Django alone, then the docs.

**Tech Stack:** Django 5.2 / pytest (backend), React 18 + Vite 7 + Vitest + Playwright (frontend), Docker Compose + Caddy, systemd + nginx, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-15-remove-node-design.md`

## Global Constraints

- Branch `chore/remove-node` only. Never push, never merge: it lands after the Django cut-over (spec, Constraints).
- No behaviour change for users: same requests, same API, same deployment shape (site served by nginx/Caddy, `/api` to Django).
- Golden fixtures are evidence that Django matches Node: **never regenerate a fixture from Django output and never hand-edit expected values** (`backend/tests/golden/README.md`). Fixtures are recorded only from Node, only in Task 2.
- Never open `.env`, `.env.local` or `.env.e2e` (they may hold real credentials, `backend/HANDOFF.md`). Moving `.env.e2e` with `git mv` without reading it is fine.
- Untracked local data (`v2/`, `.local-pg/`, `.local-kv.json`, `.local-blob/`) is deleted only after the user confirms, in Task 9.
- Frontend Node version floor: 20.19+ or 22.12+ (Vite 7). CI keeps Node 24 where Django tests run frontend code live.
- Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; commit by path, one commit per task (or per step where noted).
- Local services for checks: Postgres on 127.0.0.1:5432 (database `los_django`, user `$USER`), Redis on 127.0.0.1:6379. Backend env for every Django command below:
  `export DATABASE_URL=postgres://$USER@127.0.0.1:5432/los_django REDIS_URL=redis://127.0.0.1:6379/0 CELERY_TASK_ALWAYS_EAGER=1`

## Review Focus

1. **A fresh clone with no root `node_modules`:** `cd frontend && npm ci && npm run dev` against Django works. Root `node_modules` hides missing frontend dependencies, so Task 9 checks in a clean `git worktree`.
2. **The ZRA UAT Swagger page finds its assets** at `frontend/node_modules/swagger-ui-dist`, in dev (settings default) and in the Docker `api` image. Task 3 adds a settings test; Task 6 checks the image.
3. **Emails find the bundled logo** at `frontend/src/assets/Icon.png`, in dev and in the Docker image (`core/email.py` `BUNDLED_LOGO`). Task 3 adds a test that the path exists; Task 6 checks the image.
4. **The e2e build still gets its `VITE_` flags** (demo sign-in) once `.env.e2e` lives in `frontend/`. The Playwright suite in Task 4 covers it; a demo sign-in failure means the env file wasn't found.
5. **An existing production database (created by Drizzle) still migrates:** `db.0001_initial` reads `backend/db/sql/`, never `api/`. Task 3 keeps `test_db_schema`'s Django half and checks that no backend file references `api/_lib/db/migrations`.

---

### Task 1: Baseline

**Files:** none changed.

- [ ] **Step 1:** In `backend/`, with the env from Global Constraints, run `.venv/bin/python -m pytest -q -p no:warnings`. Record the pass/skip/fail counts in the task report. Expected: no failures. If anything fails, stop and report it: it predates this work.
- [ ] **Step 2:** At the repo root run `npm run lint && npm test && npm run build`. Record the results.
- [ ] **Step 3:** Record which tests skip, and why (`-rs`), so later tasks can tell new skips from old ones.

### Task 2: Record Node's answers for the nine modules without fixtures

Node still exists here. This is the last point at which these answers can be recorded.

**Files:**
- Modify: `backend/tests/test_ai_cloud_ocr.py`, `test_ai_providers.py`, `test_case_visibility.py`, `test_crb_compat.py`, `test_crb_soap.py`, `test_fact_context.py`, `test_lms_payload.py`, `test_submission_services.py`, `test_zra_client.py`
- Modify: `backend/tests/golden/record.py` (the module list, if it is explicit)
- Create: `backend/tests/golden/fixtures/<each of the nine>.json`

**Interfaces:**
- Consumes: `golden.expectations(module, case, payload, run_node, *, drift=..., ...) -> list[Expectation]`, where each `Expectation` is a `(source, _, expected)` triple, used as in `test_application_helpers.py`.

- [ ] **Step 1:** In each of the nine modules, wrap every `node(...)` call whose script imports `./api/` in `golden.expectations(MODULE, "<case>", payload, lambda: node(script, payload))` and assert against each `expected`, following `test_application_helpers.py::test_repayment_schedules_and_totals_match_node`. `MODULE` is the module's file stem; case names are kebab-case and unique within the module. Tests that monkeypatch a clock or network must pass the same payload in both halves.
- [ ] **Step 2:** From the repo root, with Node on PATH: `backend/.venv/bin/python backend/tests/golden/record.py test_ai_cloud_ocr test_ai_providers test_case_visibility test_crb_compat test_crb_soap test_fact_context test_lms_payload test_submission_services test_zra_client`. Expected: nine new fixture files and no test failures.
- [ ] **Step 3:** Review each new fixture. It must hold Node's stdout for the recorded input, with no secrets: the scripts use only fixture values such as `LOS_SECRETS_KEY='fixture-only'`.
- [ ] **Step 4:** Check both halves: `pytest -q tests/test_ai_cloud_ocr.py ... tests/test_zra_client.py` passes live, and `LOS_GOLDEN_OFFLINE=1 pytest -q <same>` passes from fixtures alone.
- [ ] **Step 5:** Commit: `test(backend): record Node's answers for the nine modules that had none`.

### Task 3: Make the Django tests independent of `api/`, `server.js` and the parity Node tools

**Files:**
- Modify: `backend/tests/golden/__init__.py`, `backend/tests/golden/README.md`
- Modify: every backend test whose Node script imports `./api/`, `server.js` or `parity/*-node.mjs` (inventory: `grep -lE "\./api/|server\.js|migrate-node|start-node" backend/tests/*.py`)
- Modify: `backend/tests/test_security_compat.py`, `backend/tests/test_db_schema.py`, `backend/tests/test_batch_one.py`
- Delete: `backend/configuration/defaults/export.mjs`, `backend/ai/export-content.mjs`, `backend/configuration/export-pdf-fonts.mjs`, `backend/tests/vectors/make_vectors.mjs`, `backend/tests/vectors/node_check.mjs`
- Test: `backend/tests/test_frontend_paths.py` (new)

**Interfaces:**
- Produces: `golden.expectations(..., run_node: Callable[[], Any] | None, ...)`. With `None` the case is **frozen**: only the fixture half runs, and recording a frozen case raises `RuntimeError("frozen case <module>/<case>: Node was retired")`. Also `golden.check_exporter(module, case, script, timeout=120, *, frozen: bool = False)`; when `frozen` is true it calls `expectations` with `run_node=None`.

- [ ] **Step 1:** Write `backend/tests/golden` unit tests: a frozen case passes against its fixture with Node present, and fails on a fixture/input mismatch. Run them: they fail, because `run_node=None` is not accepted yet.
- [ ] **Step 2:** Implement frozen cases in `golden/__init__.py` as specified in Interfaces. Run the Step 1 tests: they pass.
- [ ] **Step 3:** Freeze every `golden.expectations` call whose `run_node` imports `./api/`, `server.js` or a parity Node tool: pass `None` and delete the now-unused JS script string. Freeze `check_exporter` calls for the three deleted exporters (`configuration-defaults`, `export-content`, and the pdf fonts case if it uses `check_exporter`). Leave every case whose script imports only `./src/config` or `./src/utils` live.
- [ ] **Step 4:** `test_security_compat.py`: delete the `needs_stack` live round-trip tests and the `node_check.mjs` path. Keep the `vectors.json` checks and the golden fixture case. `test_db_schema.py`: delete the Node-migrated reference database (`los_schema_node`) and its comparisons, and keep the checks of Django's own migrated schema. `test_batch_one.py`: delete `test_reference_migrator_refuses_non_test_databases_before_connecting`.
- [ ] **Step 5:** Delete the five Node-only scripts listed under Files. Update `golden/README.md`: Node is retired, the fixtures are frozen, re-recording applies only to live `src/config` cases, and remove the `make_vectors.mjs` instructions.
- [ ] **Step 6:** Write `backend/tests/test_frontend_paths.py` with two tests: `test_bundled_logo_exists` asserts `core.email.BUNDLED_LOGO.is_file()`, and `test_swagger_ui_dir_has_bundle` asserts `(settings.ZRA_SWAGGER_UI_DIR / "swagger-ui-bundle.js").is_file()`. Both pass now, against the root paths.
- [ ] **Step 7:** Prove nothing still needs `api/`. Move it aside (`mv api /private/tmp/claude-501/s/804953809596/scratchpad/api-aside`), run the whole backend suite, then move it back. Expected: the Task 1 counts, minus the deleted tests, with no failures and no new skips. Also run `grep -rnE "\./api/|api/_lib|server\.js|migrate-node|start-node" backend --include='*.py' --include='*.mjs' | grep -v -E '\.venv|/docs/|/coverage/'`. Expected: only hits in comments that name a test's Node origin.
- [ ] **Step 8:** Commit: `test(backend): freeze the Node-backed comparisons on their recorded fixtures`.

### Task 4: Move the frontend to `frontend/` and delete the Node API

**Files:**
- Move (`git mv`) into `frontend/`: `src/`, `public/`, `index.html`, `vite.config.js`, `vitest.config.js`, `playwright.config.js`, `tailwind.config.js`, `postcss.config.js`, `.eslintrc.json`, `components.json`, `tsconfig.json`, `.env.e2e`, `tests/e2e/` → `frontend/tests/e2e/`, the eight frontend unit tests (`applyProducts`, `caseOwnership`, `draftClient`, `nrc`, `rulesDiff`, `staffListFile`, `userAgent`, `workflow` `.test.js`) → `frontend/tests/`, plus whatever parts of `tests/helpers.js` they import
- Create: `frontend/package.json`, `frontend/package-lock.json`
- Delete: `api/`, `server.js`, `scripts/`, `drizzle.config.js`, `vercel.json`, the other root `tests/*.test.js` and `tests/helpers.js`, root `package.json`, root `package-lock.json`, `tests/e2e/django/` (folded into the main Playwright config)
- Modify: the backend files that point at frontend paths: `core/email.py` (`BUNDLED_LOGO`), `los/settings.py` (`ZRA_SWAGGER_UI_DIR` default), the four live exporters (`applications/export-policy.mjs`, `applications/export-vocabulary.mjs`, `configuration/export-ai.mjs`, `configuration/export-templates.mjs`: `../../src/` → `../../frontend/src/`), the `./src/` paths in backend test Node scripts (→ `./frontend/src/`), `tests/golden/capture-writes.mjs` if it names paths, and `.gitignore`

**Interfaces:**
- Produces: `frontend/package.json` scripts `dev`, `build`, `preview`, `lint` (`eslint src tests --ext .js,.jsx`), `test` (`vitest run`) and `test:e2e` (`playwright test`). Dependencies: everything in today's root `devDependencies` except `drizzle-kit`, plus `axios`, `dayjs`, `exceljs`, `ioredis` (the e2e helper reads codes from Redis) and `swagger-ui-dist` (served by Django's ZRA UAT page). The versions are the ones in today's root `package.json`.
- Produces: `frontend/vite.config.js` with only `react()`, `buildStampPlugin()`, the `@` alias, `server.port` 3000, and `server.proxy`/`preview.proxy` `/api` → `LOS_API_URL` (default `http://127.0.0.1:8000`, `changeOrigin: false`). No `localApiDevPlugin`, no `localBlobStaticPlugin`, no `LOS_DEV_API`, no copying env into `process.env`.
- Produces: `frontend/playwright.config.js` running the suite against Django, from what `tests/e2e/django/playwright.config.mjs` and `vite.config.mjs` do today: a `vite build --mode e2e` then `vite preview` web server, `/api` proxied to `E2E_BACKEND_URL`, the tripwire and `E2E_PROXY_LOG`. It requires `E2E_BACKEND_URL` and `E2E_REDIS_URL`.

- [ ] **Step 1:** `git mv` the files listed under Files. Create `frontend/package.json` per Interfaces, then `cd frontend && npm install` to make the lockfile.
- [ ] **Step 2:** Rewrite `frontend/vite.config.js`, `vitest.config.js` (drop the Node-only env block; keep the `@` alias and the `tests/**/*.test.js` include) and `playwright.config.js` per Interfaces. Point `.eslintrc.json`'s Node override at `tests/**/*.js` only.
- [ ] **Step 3:** Delete the Node API files listed under Files. Update the backend paths listed under Files, and `.gitignore` (`frontend/node_modules/`, `frontend/dist/`, `frontend/.e2e/`, `frontend/test-results/`, `frontend/playwright-report/`; drop the Node-only stores).
- [ ] **Step 4:** Frontend checks: `cd frontend && npm run lint && npm test && npm run build`. Expected: lint has no errors, the 8 test files pass, the build succeeds.
- [ ] **Step 5:** Backend checks: the full suite (`test_frontend_paths.py` now resolves `frontend/` paths). Expected: the same counts as Task 3 Step 7. Then `grep -rnE "['\"/]\.?/?src/(config|utils|assets)" backend --include='*.py' --include='*.mjs' | grep -v -E '\.venv|frontend/src'`. Expected: comments only.
- [ ] **Step 6:** Browser suite against Django. Start Django per the README, with `EMAIL_HOST=127.0.0.1 EMAIL_PORT=1025` and a mail catcher (`docker run -d --rm -p 1025:1025 axllent/mailpit:v1.20.0`, stopped afterwards). Then `cd frontend && E2E_BACKEND_URL=http://127.0.0.1:8000 E2E_REDIS_URL=redis://127.0.0.1:6379/0 npx playwright test`. Expected: all pass, and the proxy log has no `TRIPWIRE` or `proxy-error`.
- [ ] **Step 7:** Commit: `refactor: move the frontend to frontend/ and remove the Node API`.

### Task 5: Parity harness on Django alone

**Files:**
- Delete: `backend/parity/start-node.mjs`, `stop-node.ps1`, `migrate-node.mjs`
- Rename: `backend/parity/node.env` → `backend/parity/stack.env`. These are test-only values that Django also reads; update every reference: `stack.sh`, `compose.yaml`, `conftest.py`, the harness and the docs.
- Modify: `backend/parity/stack.sh` (commands `up|restart-django|test|down [slot]`; `up` starts the services and then Django, with the schema created by `manage.py migrate`), `backend/parity/harness/config.py` and every `PARITY_TARGET` reader (Django is the only target; snapshots are compared, never recorded), `backend/parity/README.md`
- Delete: `backend/deploy/rehearsal/takeover.sh`, `backend/deploy/rehearsal/docker.sh` (Node→Django rehearsals)

- [ ] **Step 1:** Make the changes above. Recording snapshots requires Node, so remove the record mode and keep compare mode.
- [ ] **Step 2:** Check: `bash backend/parity/stack.sh up 4`, then `PARITY_MODE=compare bash backend/parity/stack.sh test 4 tests/test_workflow_happy_path.py -q`, then `bash backend/parity/stack.sh down 4`. Expected: it passes. Also run one more test file that touches documents (`ls backend/parity/tests` and pick the drafts or documents file).
- [ ] **Step 3:** Commit: `test(parity): run the harness against Django alone`.

### Task 6: Docker deployment on Django alone

**Files:**
- Create: `backend/deploy/docker/compose.yaml` (standalone): `postgres`, `redis`, `caddy`, `cloudflared`, `backup`, `clamav` and the volumes from `deploy/docker/compose.yaml`, plus `django-migrate`, `api`, `worker`, `beat` and `app` (the edge on :3001) from `compose.django.yaml`. No `migrate` (Drizzle), no `node`, no `LOS_SCHEDULER`.
- Move: `deploy/docker/Caddyfile` (https), `backup.sh`, `.env.example` → `backend/deploy/docker/`. In `.env.example`, remove the `LOS_ROUTE_*` and `LOS_SCHEDULER` keys.
- Modify: `backend/deploy/docker/Caddyfile.edge` (`/api` and `/healthz` to `api:8000`; keep `/api/cron/` and `/local-blob/` 404 and the site and caching rules; delete the per-group matchers), `backend/deploy/docker/Dockerfile` (the `site` build stage installs and builds in `frontend/` and copies `frontend/dist`; the `api` stage copies `frontend/src/assets/Icon.png` and the five swagger files from `frontend/node_modules/swagger-ui-dist/` to the paths that `core/email.py` and `ZRA_SWAGGER_UI_DIR` resolve in the image), `Dockerfile.dockerignore`
- Create: `backend/deploy/docker/update.sh` (pull, build `los-api`/`los-site`, `up -d`), adapted from `deploy/docker/update.sh` without Node
- Delete: `backend/deploy/docker/compose.django.yaml`, `deploy/`, root `Dockerfile`, root `.dockerignore`

- [ ] **Step 1:** Make the changes above.
- [ ] **Step 2:** Check: `docker compose -f backend/deploy/docker/compose.yaml --env-file <a scratch .env with dummy passwords> config` validates. Build both images.
- [ ] **Step 3:** Smoke test in a throwaway project (`-p los-smoke`) with that dummy env. Bring up `postgres`, `redis`, `django-migrate`, `api` and `app`. Then check that `curl localhost:3001/healthz` returns 200, `curl localhost:3001/api/v1/auth/me` returns 200 JSON, `/` returns the site's HTML, and `/local-blob/x` returns 404. Inside `api`, `test -f` the logo and `swagger-ui-bundle.js` at the resolved paths. Tear down with `-v`.
- [ ] **Step 4:** Commit: `deploy(docker): a standalone Django stack`.

### Task 7: Linux deployment on Django alone

**Files:**
- Create: `backend/deploy/linux/install.sh`, a fresh-server installer folded from `deploy/setup.sh` and `install-django.sh`: apt packages (nginx, postgresql, redis-server, python3-venv, nodejs for the site build, certbot, ufw, clamav optional), the `los` user, `/opt/los/app`, `/etc/los.env` from `backend/.env.example`, `frontend` `npm ci && npm run build`, backend venv and `migrate`, the `los-api`/`los-worker`/`los-beat` units, the nginx site, and certbot when the domain resolves
- Create: `backend/deploy/linux/update.sh` (pull, build the site, pip install, migrate, restart the three units)
- Modify: `backend/deploy/linux/nginx-django.conf` (`/api/` to Django directly, root `/opt/los/app/frontend/dist`), the three `.service` files if they name Node or paths
- Delete: `backend/deploy/linux/install-django.sh`, `backend/deploy/linux/los-routes.conf`

- [ ] **Step 1:** Make the changes above.
- [ ] **Step 2:** Check: `bash -n` both scripts; `shellcheck` them if it is installed; `docker run --rm -v "$PWD/backend/deploy/linux/nginx-django.conf:/etc/nginx/conf.d/default.conf:ro" nginx:stable nginx -t` with placeholders filled in. Expected: syntax OK.
- [ ] **Step 3:** Commit: `deploy(linux): a standalone Django installer and updater`.

### Task 8: CI on Django and the frontend

**Files:** Modify `.github/workflows/ci.yml`.

- [ ] **Step 1:** Make four jobs:
  - `frontend`: working directory `frontend`, Node 22, npm cache keyed on `frontend/package-lock.json`; `npm ci`, `lint`, `test`, `build`.
  - `django`: as today, minus the "Node's migrations" step. Node 24 and `npm ci` in `frontend/` stay, because the live `src/config` golden halves run frontend code.
  - `e2e`: today's `e2e-django` steps with `working-directory: frontend` for the npm and Playwright steps, minus the Drizzle step, with `stack.env` in place of `node.env` and `npx playwright test`.
  - Delete the old Node `e2e` job and update the header comments.
- [ ] **Step 2:** Check: `python -c "import yaml,sys; yaml.safe_load(open('.github/workflows/ci.yml'))"`, plus `actionlint` if it is installed. Run each job's commands locally where Tasks 4–5 haven't already.
- [ ] **Step 3:** Commit: `ci: frontend and Django jobs only`.

### Task 9: Docs, env templates, leftovers, final check

**Files:**
- Rewrite: `README.md`. Layout, quick start (Django, then `cd frontend && npm run dev`), local development, testing, and deploying (Docker and Linux, pointing at `backend/docs/DEPLOY-*-DJANGO.md`). Keep the product sections (admin configuration, application flow, workflow, roles), with Node-only remarks fixed.
- Create: `backend/.env.example` (from root `.env.example`: the keys Django reads, per `backend/docs/coverage/platform.md` §6) and `frontend/.env.example` (the `VITE_` keys). Delete root `.env.example`.
- Delete: `DEPLOY-DOCKER.md`, `DEPLOY-LINUX.md`
- Modify: `backend/docs/DEPLOY-DOCKER-DJANGO.md` and `DEPLOY-LINUX-DJANGO.md` (fresh install and update, no Node side by side), `backend/docs/NODE-RETIREMENT.md` (mark done: what was removed, on which branch), `backend/HANDOFF.md` (a dated note at the top: Node removed on `chore/remove-node`), `backend/docs/coverage/README.md` (the last commit with Node: `6bf11c9`; its line numbers refer to that commit), `backend/docs/DEPLOY-CUTOVER.md` (a note that it describes the cut-over from Node, done before this branch lands), `docs/SYSTEM-WALKTHROUGH.md` (fix Node-only remarks)
- Move: `Izyane LOS KYC Business Case DRAFT - revised.docx`, `Izyane LOS KYC Business Case Updated.docx`, `samples/` → `docs/`

- [ ] **Step 1:** Make the doc and file changes. Then `grep -rnE "server\.js|api/_lib|npm run db:migrate|vercel|LOS_DEV_API|localApiDevPlugin" -- . ':!backend/docs/coverage' ':!backend/parity/snapshots' ':!backend/tests/golden/fixtures'` (via `git grep`). Expected: only historical mentions in HANDOFF, NODE-RETIREMENT, DEPLOY-CUTOVER and the spec/plan.
- [ ] **Step 2:** Commit: `docs: the repository as Django backend and React frontend`.
- [ ] **Step 3:** Ask the user before deleting the untracked leftovers `v2/`, `.local-pg/`, `.local-kv.json` and `.local-blob/` (Node's local stores, not in git). Delete them only on a yes.
- [ ] **Step 4:** Final check in a clean worktree (`git worktree add /private/tmp/claude-501/s/804953809596/scratchpad/clean chore/remove-node`): `cd frontend && npm ci && npm run lint && npm test && npm run build`; backend venv, `pip install -r requirements-dev.txt`, and the full pytest suite. Then, against Django, run the Playwright suite and drive the app in Chrome (demo staff sign-in and customer code sign-in, as before). Remove the worktree afterwards.
- [ ] **Step 5:** `git status` is clean, and `git ls-files | awk -F/ '{print $1}' | sort -u` shows only `.claude`, `.github`, `.gitignore`, `README.md`, `backend`, `docs`, `frontend`.
