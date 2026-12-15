# Frontend Architecture Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reorganise `frontend/src` into `app/`, `features/<name>/`, `shared/` and `domain/`, with one backend client, TanStack Query for server data, one UI toolkit and no source file over 600 lines, without changing what users see.

**Architecture:** Groundwork first (dependency tidy-up, typecheck, generated API types, an architecture test that enforces the folder rules as folders appear), then the shared client and query setup, then pure moves of `app/`, `shared/` and `domain/`, then one feature area per task (move, split, move data loading to TanStack Query), staff workspace before the applicant side, then removal of axios and MUI and the switch to strict guardrails.

**Tech Stack:** React 18, React Router 7, Vite 7, Tailwind 3 + Radix, Vitest 5 (node environment), Playwright, TanStack Query 5, openapi-typescript 7, TypeScript 5.9 (`allowJs`).

**Spec:** `docs/superpowers/specs/2026-12-15-frontend-architecture-design.md`

## Global Constraints

- Branch `feat/frontend-architecture` (cut from `chore/remove-node`). Never push, never merge.
- No new features, no redesign, no change to routes or URLs, no backend change other than the paths in Task 4.
- A commit that moves files changes imports only. Splits move code; they don't rewrite it. Data-loading changes are their own commit.
- `domain/` stays plain ESM JavaScript with relative imports only: no JSX, no `@/` alias, no TypeScript syntax (the backend's tests import it with plain Node).
- No source file over 600 lines at the end, except in `domain/`.
- Golden fixtures are never regenerated or edited (`backend/tests/golden/README.md`).
- Never open `.env`, `.env.local` or `.env.e2e` files.
- Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; commit by path.
- **Checks after every commit**, from `frontend/`: `npm run lint` (0 errors), `npm run typecheck`, `npm test`, `npm run build`.
- **Checks at the end of every task**, in addition: the Playwright suite against Django and the backend suite, as below.

```bash
# Backend suite (from backend/): Node and frontend/node_modules must be present.
DATABASE_URL=postgres://$USER@127.0.0.1:5432/los_django REDIS_URL=redis://127.0.0.1:6379/6 .venv/bin/python -m pytest -q

# Browser tests: a fresh database each run, Redis db 3, gunicorn on :8001, an SMTP catcher on :11025
# that accepts any login (stack.env sets SMTP credentials), e.g. mailpit with MP_SMTP_AUTH_ACCEPT_ANY=1
# and MP_SMTP_AUTH_ALLOW_INSECURE=1.
dropdb --if-exists los_e2e; createdb los_e2e; redis-cli -n 3 flushdb
(cd backend && set -a && . parity/stack.env && set +a && export DATABASE_URL=postgres://$USER@127.0.0.1:5432/los_e2e \
  REDIS_URL=redis://127.0.0.1:6379/3 LOS_COMPAT_REDIS_URL=redis://127.0.0.1:6379/3 APP_URL=http://localhost:4317 \
  EMAIL_HOST=127.0.0.1 EMAIL_PORT=11025 LOS_LOCAL_BLOB_DIR=$TMPDIR/los-e2e-blob CELERY_TASK_ALWAYS_EAGER=true \
  && .venv/bin/python manage.py migrate --noinput && .venv/bin/gunicorn los.wsgi:application --bind 127.0.0.1:8001 --workers 2 --threads 8)
# then, from frontend/:
E2E_BACKEND_URL=http://127.0.0.1:8001 E2E_REDIS_URL=redis://127.0.0.1:6379/3 npx playwright test   # Expected: 14 passed
```

Stop gunicorn and the SMTP catcher, drop `los_e2e` and flush Redis db 3 and 6 afterwards.

## Review Focus

1. **Background refetches overwriting a half-edited form.** A settings or product form seeded from query data must keep the user's unsaved edits when the window regains focus or the query refreshes. Query defaults: no refetch on window focus, no retry on 4xx (Task 2 test); forms copy query data into local state once (Tasks 5–6).
2. **A draft save, submit or document check that never gets an answer** must still time out with the same message ("The server took too long to respond. Please try again."), and a check the applicant cancelled must stay silent (Task 2 tests for the client; Task 10 tests for the apply error helpers).
3. **A date of birth typed outside 18–65.** A native date input lets people type past `min`/`max`; the form must still refuse it with "Age must be between 18 and 65." (Task 10 test).
4. **A lazily loaded page whose export was renamed or moved.** The build doesn't catch a wrong `.then((m) => ({ default: m.Name }))`; the browser suite's every-page-per-role test does, so it runs at the end of every task.
5. **A `domain/` file that gains JSX, TypeScript or an `@/` import.** Vite accepts it; the backend's tests (plain Node) break. The architecture test refuses it (Task 1), and the backend suite runs at the end of every task.

---

## The feature recipe

Tasks 5–11 each move one or more features with the same three commits. Each task lists its own moves,
splits and data loads.

1. **Move.** `git mv` every file in the task's move table to its new path, update imports across the
   tree (other code and `tests/`), and add `features/<name>/index.js` exporting only what code outside
   the feature imports (the routes' page components included). Imports from outside the feature go
   through `index.js`. Nothing else changes. Commit: `refactor(<name>): move into features/<name>`.
2. **Split.** Every file over 600 lines in the feature is split into the modules the task names, by
   moving whole functions and constants; the original file keeps the exported component. Remove the
   file from `OVERSIZE` in `tests/architecture.test.js`. Commit: `refactor(<name>): split <file>`.
3. **Data.** The feature's backend calls move into `features/<name>/api.js`: query hooks
   (`useQuery`) for reads, mutation hooks (`useMutation`) for writes, query keys from one
   `keys` object (`['<name>', ...]`). Pages use the hooks instead of `useEffect` + `api()` + local
   loading/error state. A form seeded from a query copies the data into local state once (when it first
   arrives) and refreshes it only after its own save. A mutation invalidates the keys it changed. What
   the user sees while loading, on an error and after saving stays as it was (same `SkeletonRows`,
   `ErrorState`, toasts). Remove the feature's files from `DIRECT_API` in `tests/architecture.test.js`.
   Commit: `refactor(<name>): load data with TanStack Query`.

---

### Task 1: Groundwork and the architecture test

**Files:**
- Modify: `frontend/package.json`, `frontend/.eslintrc.json`, `.github/workflows/ci.yml`
- Create: `frontend/tests/architecture.test.js`, `frontend/src/shared/api/schema.d.ts` (generated)

**Interfaces:**
- Produces: `npm run typecheck` (`tsc --noEmit -p .`), `npm run api:types`
  (`openapi-typescript ../backend/contract/openapi.node.yaml -o src/shared/api/schema.d.ts`), and the
  `OVERSIZE` and `DIRECT_API` allowlists in `tests/architecture.test.js` that later tasks shrink.

- [ ] **Step 1: Write `tests/architecture.test.js`.** It walks `src/` (`.js .jsx .ts .tsx`), resolves every static, dynamic and side-effect import (relative and `@/`, trying `.js .jsx .ts .tsx` and `index.*`), and asserts:

```js
it('every import resolves', () => expect(unresolved).toEqual([]))
it('domain is plain JavaScript that imports only domain, relatively', () => expect(domainViolations).toEqual([]))
  // no .jsx/.ts/.tsx in src/domain; no '@/' specifier; no relative import leaving src/domain
it('shared and domain import no feature and no app code', () => expect(layerViolations).toEqual([]))
it('features import other features only through their index.js', () => expect(boundaryViolations).toEqual([]))
it('nothing outside app/ imports app/', () => expect(appImports).toEqual([]))
it('files stay under 600 lines unless listed, and listed files do not grow', () => expect(sizeViolations).toEqual([]))
  // OVERSIZE = { 'src/admin/pages/SettingsPage.jsx': 1953, ... } — every file over 600 lines today,
  // with today's count (domain/ and config/ files exempt). A listed file may shrink, never grow.
it('only api modules and shared/api call the backend client directly', () => expect(directApiViolations).toEqual([]))
  // a file importing shared/api/client (or admin/api.js today) must be shared/api/*, a features/*/api.(js|ts),
  // or listed in DIRECT_API (today: every current importer of admin/api.js)
```

Rules about folders that don't exist yet pass vacuously.

- [ ] **Step 2: Run it.** `npx vitest run tests/architecture.test.js`. Expected: PASS with today's tree once `OVERSIZE` and `DIRECT_API` list today's files; check RED by temporarily adding `import x from '@/nowhere'` to one file (fails "every import resolves") and removing it.
- [ ] **Step 3: `package.json`.** Runtime libraries to `dependencies`: `react`, `react-dom`, `react-router-dom`, `@radix-ui/*`, `class-variance-authority`, `clsx`, `tailwind-merge`, `lucide-react`, `recharts`, `leaflet`, `qrcode`, `@vladmandic/face-api`, `dayjs`, `exceljs`, `axios` (until Task 12), `@mui/*` and `@emotion/*` (until Task 10). Build and test tools stay in `devDependencies`; `ioredis` moves there. `swagger-ui-dist` stays in `dependencies` (Django serves its files for the ZRA test page; say so in the README's testing section, as package.json has no comments). Add `@tanstack/react-query@^5` to `dependencies` and `openapi-typescript@^7` to `devDependencies`. Scripts: `typecheck`, `api:types` as above. `npm install` updates the lockfile.
- [ ] **Step 4: Generate the API types.** `npm run api:types`. Expected: `src/shared/api/schema.d.ts` written (exports `paths`, `components`); `npm run typecheck` exit 0.
- [ ] **Step 5: CI.** In the frontend job of `.github/workflows/ci.yml`, after lint: `npm run typecheck`, then `npm run api:types && git diff --exit-code src/shared/api/schema.d.ts` (types current with the contract). Check with actionlint (`docker run --rm -v "$PWD:/repo" -w /repo rhysd/actionlint:latest .github/workflows/ci.yml`).
- [ ] **Step 6: Lint.** `.eslintrc.json`: the `react/prop-types` off-override gains `src/app/**/*.jsx`, `src/features/**/*.jsx` and `src/shared/**/*.jsx` (the folders the moved files land in). Expected: `npm run lint` 0 errors.

  Note (a change from the spec): the spec asks for ESLint import restrictions and `max-lines`. `eslint-plugin-import` is not installed, and core ESLint can't say "other features only through `index.js`" or exempt `domain/` cleanly, so `tests/architecture.test.js` enforces both; it fails `npm test` and CI the same way a lint error would.
- [ ] **Step 7: Commit** `chore(frontend): dependencies, typecheck, API types and an architecture test`, after the per-commit checks.

### Task 2: One backend client, and the query client

**Files:**
- Move: `src/admin/api.js` → `src/shared/api/client.js` (update its 31 importers; replace them in `DIRECT_API`)
- Create: `src/shared/api/queryClient.js`, `tests/apiClient.test.js`, `tests/queryClient.test.js`
- Modify: `src/main.jsx` (wrap the app in `QueryClientProvider`)

**Interfaces:**
- Produces: `api(path, { method = 'GET', body, signal, timeout, token, base = '/api/v1', headers }) → Promise<data>`
  and `toQuery(params) → string` in `src/shared/api/client.js`. Errors are `Error` with `status`
  (HTTP status; `0` for network and timeout), `code` (server's `code`, or `'network'` / `'timeout'`),
  `message`, `errors`, `data` (parsed body). A caller's abort rethrows the `AbortError` unchanged.
  `createQueryClient() → QueryClient`.

- [ ] **Step 1: Write the failing tests** in `tests/apiClient.test.js` (stub `globalThis.fetch` with `vi.fn`):

```js
it('sends JSON with the same-origin cookie and returns the body')            // method, credentials 'same-origin', Content-Type, JSON body
it('sends FormData as is, without a Content-Type')                          // body instanceof FormData passed through
it('adds a bearer token when given one')                                     // headers.Authorization === 'Bearer t1'
it('uses another base path when given one')                                  // api('/draft', { base: '/api' }) fetches '/api/draft'
it('turns a server refusal into an error with status, code, message, errors and data')
it('reports an unreachable server as status 0, code network, with the existing message')
  // message: 'We couldn’t reach the server. Check your connection and try again.'
it('times out a request the server never answers as status 0, code timeout')
  // timeout: 50, fetch never resolves until aborted → code 'timeout',
  // message 'The server took too long to respond. Please try again.'
it('rethrows the caller’s own abort unchanged')                             // AbortError, no message rewrite
```

and in `tests/queryClient.test.js`:

```js
it('does not refetch on window focus')            // defaultOptions.queries.refetchOnWindowFocus === false
it('retries a failed read at most once, and never a 4xx')
  // retry(0, {status: 500}) === true, retry(1, {status: 500}) === false, retry(0, {status: 404}) === false
it('does not retry mutations')                    // defaultOptions.mutations.retry === false
```

- [ ] **Step 2: Run them.** `npx vitest run tests/apiClient.test.js tests/queryClient.test.js`. Expected: FAIL (module not found).
- [ ] **Step 3: Move and extend the client.** `git mv src/admin/api.js src/shared/api/client.js`; update importers. Add `timeout` (one local `AbortController` aborted by a `setTimeout` or by the caller's `signal`, its listener and timer cleared when the request settles; not `AbortSignal.any`, which Safari before 17.4 lacks; an abort caused by the timer becomes code `'timeout'`, one caused by the caller rethrows the `AbortError`), `token`, `base`, `headers`, FormData bodies, and `data` on errors. Create `createQueryClient()` with `queries: { refetchOnWindowFocus: false, retry: (count, error) => count < 1 && !(error?.status >= 400 && error?.status < 500), staleTime: 30_000 }`, `mutations: { retry: false }`.
- [ ] **Step 4: Run the tests.** Expected: PASS. Then the per-commit checks.
- [ ] **Step 5: Provider.** `src/main.jsx` creates one client with `createQueryClient()` and wraps `<App />` in `QueryClientProvider`. Per-commit checks.
- [ ] **Step 6: Commit** `refactor(frontend): one backend client and the query client`.

### Task 3: `app/` and `shared/`

**Files (moves; imports only):**

| From | To |
| --- | --- |
| `src/main.jsx`, `src/App.jsx`, `src/index.css` | `src/app/main.jsx`, `src/app/App.jsx`, `src/app/index.css` |
| `src/admin/AdminApp.jsx`, `Shell.jsx`, `navigation.js`, `theme.js` | `src/app/staff/` (same names) |
| `src/components/ui/*` | `src/shared/ui/*` |
| `src/admin/components.jsx` | `src/shared/ui/workspace.jsx` |
| `src/components/form/*` | `src/shared/form/*` |
| `src/components/brand/*` | `src/shared/brand/*` |
| `src/lib/*` | `src/shared/lib/*` |
| `src/hooks/useObjectUrl.js`, `src/hooks/useProducts.js` | `src/shared/hooks/` |
| `src/components/MouBadge.jsx`, `OverLimitNotice.jsx` | `src/shared/ui/` |
| `src/components/application/SignaturePad.jsx` | `src/shared/ui/SignaturePad.jsx` |

Also: `index.html` script `src` → `/src/app/main.jsx`; `components.json` (`css`: `src/app/index.css`;
aliases `@/shared/ui`, `@/shared/lib/utils`, `@/shared/lib`, `@/shared/hooks`); comments that name a
moved path; `tests/` imports.

- [ ] **Step 1:** Make the moves. `src/app/staff/AdminApp.jsx` and `src/app/App.jsx` keep lazy-importing pages from their current places.
- [ ] **Step 2:** Per-commit checks; `npx vitest run tests/architecture.test.js` PASS (`shared/` imports no feature or `app/` code; if it does, the import is to an old folder, which is allowed until that folder moves).
- [ ] **Step 3: Commit** `refactor(frontend): app/ and shared/`. End-of-task checks.

### Task 4: `domain/`, with the backend's paths

**Files:**
- Move: `src/config/*` → `src/domain/*`; `src/utils/applicationPrefillMapper.js`, `loanPayloadMapper.js`, `documentChecks.js`, `documentSlots.js`, `nrc.js` → `src/domain/` (business rules; the first is run by the backend). `src/utils/fileTree.js` and `localDraftStore.js` → `src/features/apply/lib/`; `src/utils/userAgent.js` → `src/features/audit/lib/` (browser helpers, not shared rules).
- Modify (backend, same commit): every `frontend/src/config/<file>` → `frontend/src/domain/<file>` and `frontend/src/utils/applicationPrefillMapper.js` → `frontend/src/domain/applicationPrefillMapper.js` in `backend/applications/export-policy.mjs`, `export-vocabulary.mjs`, `backend/configuration/export-ai.mjs`, `export-templates.mjs`, `backend/tests/test_application_helpers.py`, `test_appraisal_rules.py`, `test_batch_one.py`, `test_crb_compat.py`, `test_demo_wipe.py`, `test_policy_rules.py`, `test_prefill_mapper.py`, `test_report_periods.py`, `test_submission_rules.py`, `test_template_helpers.py`; `backend/tests/golden/record.py` `REFERENCE_PATHS = ["frontend/src/domain"]` and its docstring; `backend/tests/golden/README.md`. (These 16 files are every backend file naming those paths; fixtures name them only in provenance and are not touched.)

**Interfaces:**
- Produces: `src/domain/<name>.js` for every former `src/config/<name>.js` and the five utils above.

- [ ] **Step 1:** Make the moves and path updates. `git grep -n "src/config\|src/utils" -- frontend backend ':!backend/tests/golden/fixtures' ':!backend/docs'` afterwards. Expected: only historical mentions in comments that describe the Node backend.
- [ ] **Step 2:** Per-commit checks, then the backend suite. Expected: 857 passed, 9 skipped (or the current count), the golden live halves included.
- [ ] **Step 3: Commit** `refactor(frontend): domain/ for the business rules shared with the backend`. End-of-task checks.

### Task 5: Settings

**Recipe moves:** `admin/pages/SettingsPage.jsx`, `BrandingTab.jsx`, `ThemePanel.jsx`, `CrbTab.jsx`, `KycTab.jsx`, `DocumentTemplatesTab.jsx`, `DangerZoneTab.jsx` → `src/features/settings/` (`pages/SettingsPage.jsx`, `tabs/<Name>Tab.jsx`, `tabs/ThemePanel.jsx`).
`index.js` exports `SettingsPage` and the settings building blocks used by other features: `Toggle`, `SaveBar`, `useSettingGroup`, `SecretField` (move them from `SettingsPage.jsx` to `features/settings/components/settingsKit.jsx` in the move commit, re-exported unchanged).

**Split** `SettingsPage.jsx` (1,953): `tabs/WorkflowTab.jsx` (`WorkflowPointer`, `WorkflowTab`), `tabs/LmsTab.jsx`, `tabs/ZraTab.jsx`, `tabs/NotificationsTab.jsx`, `tabs/AiTab.jsx` (`AI_SERVICES`, `connectionLabel`, `TestResult`, `AiFieldInput`, `AiTab`), `tabs/RetentionTab.jsx`, `tabs/SecurityTab.jsx`, `tabs/LegalTab.jsx` (`LEGAL_LABELS`, `LegalTab`), `tabs/SampleData.jsx`. `SettingsPage.jsx` keeps `TAB_GROUPS` and the page.

**Data:** `features/settings/api.js`: `useSettings()`, `useSaveSettingGroup(key)`, and the connection tests (`useTestConnection(kind)`), templates and branding calls used by the tabs. `useSettingGroup` keeps its signature and builds on them.

- [ ] Steps: the recipe's three commits, each after the per-commit checks; end-of-task checks after the last.

### Task 6: Products, partners, branches, agents

**Recipe moves:**

| From | To |
| --- | --- |
| `admin/pages/ProductsTab.jsx` | `features/products/ProductsTab.jsx` |
| `admin/pages/PartnersTab.jsx`, `PartnerRequestsPage.jsx`, `admin/staffListFile.js` | `features/partners/` (`PartnersTab.jsx`, `pages/PartnerRequestsPage.jsx`, `lib/staffListFile.js`) |
| `admin/pages/BranchesPage.jsx`, `BranchDetailPage.jsx`, `BranchesTab.jsx` | `features/branches/` (`pages/…`, `BranchesTab.jsx`); `FigureTiles`, `PeriodPicker`, `usePeriod` → `features/branches/components/periods.jsx`, exported from `index.js` |
| `admin/pages/AgentsPage.jsx`, `AgentDetailPage.jsx` | `features/agents/pages/` |

`SettingsPage` imports `ProductsTab`, `PartnersTab`, `BranchesTab` through their features' `index.js`.

**Split** `ProductsTab.jsx` (1,687): `ProductList.jsx` (`Products`, `AddProductDialog`, `DeleteProductDialog`), `ProductEditor.jsx` (`ProductEditor`, `SaveCard`, `Toggle`, `PurposeField`), `fields/PreApprovalFields.jsx`, `fields/EligibilityFields.jsx`, `fields/PricingFields.jsx`, `fields/DocumentsEditor.jsx` (`CUSTOM`, `DocumentsEditor`), `LoanTypes.jsx`, `collateral/CollateralRules.jsx`, `collateral/CollateralTypes.jsx` (`asPercent`, `fromPercent`, `saveCatalog`, `CollateralTypes`), `collateral/CollateralItems.jsx`. Split `PartnersTab.jsx` (619) into the partner list and the staff-list upload.

**Data:** an `api.js` per feature (products catalogue, partners and their requests, branches with their figures, agents with theirs).

- [ ] Steps: the recipe per feature (products, partners, branches, agents), checks as in Task 5; `tests/staffListFile.test.js` imports from the new path.

### Task 7: Cases

**Recipe moves:** `admin/case/*` → `features/cases/case/`; `admin/pages/ApplicationsPage.jsx` → `features/cases/pages/ApplicationsPage.jsx`; `admin/DraftDialog.jsx`, `AssistedApplicationTypeDialog.jsx` → `features/cases/components/`; `admin/stages.js` → `features/cases/lib/stages.js` (exported from `index.js` for the pipeline). `tests/caseOwnership.test.js` follows `ownership.js`.

**Split:**
- `CasePage.jsx` (1,615): `CaseDialogs.jsx` (`AcceptOfferDialog`, `HandoffDialog`, `CaseDialogs`, `recommendVerdicts`, `decideVerdicts`), `CaseActions.jsx` (`buttonLabel`, `groupActions`, `Held`, `CaseActions`), `CaseDetails.jsx` (`Details`, `BranchPanel`, `Fact`, `BackLink`), `CaseDocuments.jsx` (`Documents`, `DocumentFindings`, `IdentityFlags`, `uploadStaffDocument`), `caseTabs.js` (`caseTabs`, `workStatus`, `scrollToPanel`, `withinAssignmentRange`, `CRB_FRESH_HOURS`); the `CasePage` component's data loading and handlers move to `useCase.js` (a hook returning what the JSX uses) so that `CasePage.jsx` is under 600 lines.
- `CasePanels.jsx` (965): one file per exported panel group: `panels/Qualification.jsx` (`ConditionsPanel`, `QualificationPanel`, `AddressComparison`, `AffordabilityPanel`, `FiguresForm`, `MANUAL_FIGURES`, `FACT_SNAPSHOT`), `panels/Verification.jsx` (`ZRA_STATUS`, `ZraResult`, `VerificationChecklist`), `panels/Progress.jsx` (`StagesPanel`, `AppraisalsPanel`, `LmsPanel`), `panels/Crb.jsx`, `panels/Location.jsx`, `panels/Signatures.jsx` (`SignaturesPanel`, `StageDocumentsPanel`, `ConsentPanel` and their labels). `CasePanels.jsx` re-exports them so its importers don't change.
- `CaseSummary.jsx` (830): `summary/evidence.js` (`expectedForSlot`, `documentProblems`, the evidence tables), `summary/cards.jsx` (`CardFrame`, `ScoreCard`, `AiSummary`, `Tile`, `Ring`, `CrbGauge`, `CrbTile`, `scoreBand`), `summary/UncheckedRules.jsx`; `CaseSummary.jsx` keeps the component.
- `UnderwritingPanel.jsx` (804): `underwriting/ValuationCard.jsx`, `underwriting/LegalCard.jsx` (`legalForm`, `checkState`, `LegalCard`, `CheckLine`), `underwriting/parts.jsx` (`SectionState`, `Missing`, `Labelled`, `Facts`, `SubHeading`, `FilePicker`).
- `ApplicationsPage.jsx` (653): the filters bar and the table into `components/`.

**Data:** `features/cases/api.js`: `useCase(id)`, `useCaseAction(id)`, applications list query (with its filters in the key), drafts, documents; the direct `fetch` calls in `CasePage.jsx` move here.

- [ ] Steps: the recipe; checks as in Task 5.

### Task 8: Rules, workflow, pipeline, home, audit

**Recipe moves:** `admin/pages/RulesPage.jsx`, `EligibilityRules.jsx`, `admin/rulesDiff.js` → `features/rules/`; `admin/pages/WorkflowPage.jsx`, `admin/workflow/*` → `features/workflow/`; `admin/pages/PipelinePage.jsx` → `features/pipeline/`; `admin/pages/HomePage.jsx`, `dashboardCharts.jsx`, `dashboardVisuals.jsx` → `features/home/`; `admin/pages/AuditPage.jsx` → `features/audit/` with `describeAction` moved to `features/audit/lib/describeAction.js` and exported from `index.js` (Home uses it). `tests/rulesDiff.test.js` follows.

**Split:**
- `RulesPage.jsx` (1,329): `PolicyEditor.jsx`, `RuleEditor.jsx`, `EligibleProducts.jsx`, `PolicyReadOnly.jsx`, `SimulationResult.jsx` (`OUTCOME_KEYS`, `OUTCOME_NAMES`, `SimulationResult`), `parts.jsx` (`StatusToggle`, `StatusBadge`, tones), `policy.js` (`nextId`, `blankRule`, `cloneRule`, `clonePolicy`, `download`, `ruleMatches`, `blankPolicy`, `CONFIRM_TEXT`); the page's state and handlers into `useRulesPage.js` so `RulesPage.jsx` is under 600 lines.
- `AuditPage.jsx` (699) and `PipelinePage.jsx` (621): filters and table/board components into `components/`.

**Data:** `api.js` per feature; the pipeline and applications share `features/cases` queries through its `index.js` where they read the same data.

- [ ] Steps: the recipe; checks as in Task 5.

### Task 9: Team, sign-in, profile, data requests, health, notifications

**Recipe moves:** `admin/pages/UsersPage.jsx`, `RolesPage.jsx`, `ProfilePage.jsx` → `features/team/pages/`; `admin/auth.jsx`, `admin/pages/AuthPages.jsx` → `features/auth/` (`AuthProvider`, `useAuth` and the route guards exported from `index.js`); `admin/pages/DataRequestsPage.jsx` → `features/data-requests/`; `admin/pages/HealthPage.jsx` → `features/health/`; `admin/NotificationBell.jsx` → `features/notifications/`.

**Split** `UsersPage.jsx` (701): invite dialog and user editor into `components/`.

**Data:** `api.js` per feature. `useAuth` keeps its return shape (`user`, `demoEnabled`, `features`, `roles`, `stages`, `requireAcceptance`, `workflow`, `status`, the sign-in functions); its loading may use a query underneath.

- [ ] Steps: the recipe; checks as in Task 5. After this task `src/admin/` is empty: remove it.

### Task 10: The application wizard

**Files:**
- Move (recipe commit 1): `pages/DashboardPage.tailwind.jsx` → `features/apply/pages/ApplyPage.jsx`; `pages/apply/*` → `features/apply/`; `components/application/*` (except `SignaturePad`, moved in Task 3) → `features/apply/components/`; `components/FaceCaptureCamera.tsx`, `SuccessModal.jsx`, `TermsModal.jsx` → `features/apply/components/`; `hooks/useApplicationDraft.js`, `useCustomerOptions.js`, `useDocumentAnalysis.js`, `usePolicyVerdicts.js` → `features/apply/hooks/`; `services/draftApi.js`, `aiApi.js`, `applicationsApi.js` → `features/apply/api/`. `tests/draftClient.test.js`, `applyProducts.test.js` follow. Landing and staff code that uses the draft calls or `usePolicyVerdicts` import them from `features/apply/index.js`.
- Create: `features/apply/validation.js`, `tests/applyValidation.test.js`

**Interfaces:**
- Produces: `validateStep(stepKey, state) → { [fieldKey]: message }` in `features/apply/validation.js` (the checks now inline in the page, unchanged). The existing error helpers keep their names and read the Task 2 error shape: `describeRequestError` (`shared/lib/requestError.js`), `isInvalidTokenError`, `isVerificationRequired`, `extractDraftErrorMessage`, `draftConflictCode` (`features/apply/api/draftApi.js`).

- [ ] **Step 1: Move** (recipe commit 1).
- [ ] **Step 2: Write `tests/applyValidation.test.js`** against the validation as it is, before extracting it:

```js
it('refuses a date of birth that makes the applicant younger than 18')   // 'Age must be between 18 and 65.' on personalInfo.birthDate
it('refuses a date of birth that makes the applicant older than 65')
it('accepts an applicant aged exactly 18 today, and one aged 65')
it('applies the same rule to a business applicant’s director')          // directorInfo.applicantBirthDate
```

  plus one case per other rule the extracted function holds, with today's messages. Expected first run: FAIL (module not found).
- [ ] **Step 3: Extract** the validation from `ApplyPage.jsx` into `validateStep`, moving the code as it is. Expected: the tests PASS; commit `refactor(apply): validation in its own module, with tests`.
- [ ] **Step 4: Split** (recipe commit 2):
  - `ApplyPage.jsx` (1,917): its state and handlers into hooks under `features/apply/hooks/` (`useApplyFlow` for steps and routing, `useApplySubmit` for submit, `usePrefill`), `AssistingAs` and `currentPosition`/`newSubmissionKey`/`initialLoanState` into their own modules; the page under 600 lines.
  - `WizardSteps.jsx` (1,623): one component per step under `features/apply/steps/`, the shared field renderers (`renderDateField`, `renderBirthDateField` and the others) into `steps/fields.jsx` as components taking explicit props; `WizardStep` becomes a dispatcher over `stepKey`.
  - `useApplicationDraft.js` (666): `draftRetry.js` (`isRetryable`, `isPermanentUploadFailure`, `uploadRetryDelay`, `withRetry`, `createSerialRunner`, the timing constants) and the hook.
- [ ] **Step 5: Date fields.** `steps/fields.jsx` renders `<input type="date">` with the existing input classes, `value` and `onChange` as `YYYY-MM-DD`, and `min`/`max` for the birth date (65 and 18 years before today). Update `tests/e2e/helpers.js` `typeDate(page, mmddyyyy, nth)` to fill the nth date input with the ISO date built from its argument (callers unchanged). Remove `@mui/*` and `@emotion/*` from `package.json`. Commit `refactor(apply): native date fields; MUI removed`.
- [ ] **Step 6: Data** (recipe commit 3): `features/apply/api/*` use the Task 2 client (`base: '/api'` for draft, OTP and AI calls; `token`; `timeout` 20 000 ms for draft calls, 90 000 ms for uploads and analysis, 120 000 ms for submit, 30 000 ms for match). The 14 readers of `error.response` use `error.status`, `error.code`, `error.data`. Tests first in `tests/applyErrors.test.js`:

```js
it('describes a timeout as "The server took too long to respond. Please try again."')  // extractDraftErrorMessage({ status: 0, code: 'timeout' })
it('reads a draft conflict code from the error')       // draftConflictCode({ status: 409, data: { code: 'draft_exists' } }) === 'draft_exists'
it('treats 401 as an invalid draft token')              // isInvalidTokenError({ status: 401 }) === true
it('leaves a cancelled document check silent')          // isAiUnavailable / the analysis hook ignore AbortError
```

  The product and prefill reads become query hooks; the draft save loop stays as it is (it is not cache-shaped).
- [ ] **Step 7:** End-of-task checks (the browser suite covers the personal, business and assisted applications end to end).

### Task 11: My applications and the landing page

**Recipe moves:** `pages/MyApplicationsPage.jsx` → `features/my-applications/pages/`; `pages/LandingPage.jsx`, `components/landing/*` → `features/landing/`. `SiteFooter` (used by both) and `SiteHeader` → `shared/ui/site/`.

**Split** `MyApplicationsPage.jsx` (929): `SignIn.jsx`, `ApplicationList.jsx` (`Applications`, `StatusPill`, `Progress`, `TONE`, `STAGES`, `stageIndex`), `ApplicationDetail.jsx` (`ApplicationDetail`, `viewLabel`), `OfferPanel.jsx` (`OfferDocuments`, `OfferPanel`), `StageDocuments.jsx` (`CLOSED_STATUSES`, `documentStatus`, `StageDocuments`, `SignDocument`, `UploadSignedCopy`), `Requests.jsx` (`WithdrawLink`, `RespondToRequest`).

**Data:** `api.js` per feature.

- [ ] Steps: the recipe; checks as in Task 5. After this task `src/pages/`, `src/components/`, `src/hooks/`, `src/services/`, `src/utils/`, `src/lib/` and `src/config/` are empty: remove them.

### Task 12: Finish

- [ ] **Step 1:** `tests/architecture.test.js`: `OVERSIZE` and `DIRECT_API` are empty; delete the allowlists so any new entry fails. Expected: PASS.
- [ ] **Step 2:** Remove `axios` (`git grep -n "from 'axios'" -- frontend/src` is empty first). Expected: lockfile updated, per-commit checks pass.
- [ ] **Step 3:** README: the project structure section shows the new `frontend/src` layout, with the import rules in two sentences; the testing section mentions `npm run typecheck` and that `swagger-ui-dist` is there for Django's ZRA test page. `backend/tests/golden/README.md` names `frontend/src/domain`.
- [ ] **Step 4:** Commit `refactor(frontend): finish the feature layout`; end-of-task checks, and a clean `git worktree` check as in the Node removal (`npm ci && npm run lint && npm run typecheck && npm test && npm run build` with no `node_modules` above `frontend/`).
