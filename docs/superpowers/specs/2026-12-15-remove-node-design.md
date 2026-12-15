# Remove the Node backend: repository holds only `backend/` (Django) and `frontend/` (React/Vite)

Date: 15 December 2026. Branch: `chore/remove-node`, from `feat/django-backend` @ 6bf11c9.

## Intent

A clean-up. The Django backend replaces the Node API with the same paths and responses, so
the repository should hold two things: the Django backend in `backend/` and the React/Vite
frontend in a new `frontend/` folder. Everything that exists only for the Node backend goes.

## Constraints

- Production still runs Node (Vercel deploys `main`); the Django cut-over has not happened
  and needs the owner's written go-ahead (backend/docs/DEPLOY-CUTOVER.md).
- So this work lives on its own branch, `chore/remove-node`, and is merged only **after** the
  cut-over has been stable. `feat/django-backend` keeps Node for the cut-over and its
  per-route-group rollback.
- No behaviour change for users: the frontend's requests, the Django API and the deployment
  layouts (nginx / Caddy serving the built site, `/api` to Django) stay as they are.

## Approaches considered

- **(a) Own branch, merged after the cut-over (chosen).** Keeps the cut-over's rollback path;
  the clean-up waits, ready, on top.
- (b) On `feat/django-backend` now. Rejected: merging it would replace production's Node in
  one step, with no route-group switch back.
- Earlier, before the clean-up scope was set: moving only the frontend and leaving Node at the
  root. Superseded by the decision to remove Node.

## Design

**Keep**

- `backend/` (Django), minus the Node-only parts listed below.
- `frontend/`: `src/`, `public/`, `index.html`, `vite.config.js`, `tailwind.config.js`,
  `postcss.config.js`, `.eslintrc.json`, `components.json`, `tsconfig.json`, its own
  `package.json`/lockfile with only the frontend's dependencies, the frontend Vitest tests
  (applyProducts, caseOwnership, draftClient, nrc, rulesDiff, staffListFile, userAgent,
  workflow) with their helpers, and the Playwright browser tests, run against Django.
- `.github/`, `.gitignore`, `README.md` (rewritten for the new layout), `docs/`.
- The two KYC business-case `.docx` files and `samples/`: moved into `docs/`.

**Remove**

- Node API: `api/`, `server.js`, `scripts/`, `drizzle.config.js`, `vercel.json`.
- Node deployment: root `Dockerfile`, `.dockerignore`, `deploy/`, `DEPLOY-DOCKER.md`,
  `DEPLOY-LINUX.md`.
- The Node-only Vitest tests and `vitest.config.js` parts that serve them.
- The Vite Node-mode switch (`localApiDevPlugin`, `localBlobStaticPlugin`, `LOS_DEV_API`);
  the `/api` proxy to Django stays.
- Parity harness Node parts (launcher, recorder, `PARITY_TARGET=node`, `node.env`,
  Drizzle bootstrap); the recorded snapshots stay.
- Node route switches (`LOS_ROUTE_*`, the `node` fallback) in the Docker edge config.
- CI jobs and steps that test Node.
- Untracked leftovers: `v2/`, `.local-pg/`, `.local-kv.json`.

**Fix up**

- Django paths that point at the frontend: the bundled email logo (`core/email.py`, the
  Docker image's copy) and the Swagger UI default (`ZRA_SWAGGER_UI_DIR`) → `frontend/`.
- Django's Docker image and Linux deploy scripts: build the site from `frontend/`.
- The 16 Django unit tests that run Node modules as an oracle: record Node's answers as
  fixtures while Node still exists in the tree, then compare against the fixtures. Tests that
  run only `src/config` / `src/utils` keep running them from `frontend/src/`.
- CI: install, lint, test and build in `frontend/`; browser tests against Django.
- README and backend docs: the new layout and commands.

## Done means

Frontend build and lint pass; the frontend Vitest tests pass; the Django test suite passes;
the Playwright suite passes against Django; the app runs in a browser against Django.

## Left to the builder

The exact order of steps, how fixtures are recorded and stored, and the wording of docs.
