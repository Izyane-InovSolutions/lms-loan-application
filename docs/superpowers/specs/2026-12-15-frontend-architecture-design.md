# Frontend architecture: organise by feature, one data layer, one UI kit

**Status:** approved approach and design, 15 December 2026. Branch `feat/frontend-architecture`, cut
from `chore/remove-node` (the frontend only lives in `frontend/` there), so it lands after that branch.

## Intent

More features are coming to the loan origination app, on the applicant side and in the staff
workspace. Today each new feature is harder to add than the last: code is filed by type on the public
side and loosely by feature in the workspace, six files have grown past 1,300 lines, there are three
ways of calling the backend, and two UI toolkits. The goal is a structure where a new feature has an
obvious home, its code stays in that home, and the pieces it needs (backend calls, loading and error
handling, UI building blocks, types) already exist.

## Goals

- Every screen belongs to one feature folder that holds its pages, components, hooks and backend calls.
- One way to call the backend, and one way to load and cache server data.
- One UI toolkit (Tailwind and Radix, as most of the app already uses).
- No source file over 600 lines, except in `domain/` (business rules) where the length is the rules.
- TypeScript available for new code, with backend response types generated from the API contract.
- Lint rules that keep the structure in shape after the refactor is done.

## Non-goals

- No new features, no redesign, no change to routes or URLs.
- No change to the backend or its API.
- No full TypeScript conversion. Existing files are converted only when they are being split anyway.
- No new state-management library for client state (React context stays for auth, branding, toasts).

## Anti-goals

- **A big-bang rewrite.** Each step lands on its own with every check green; the app works after each.
- **Behaviour changes hidden in moves.** A step that moves files changes imports only.
- **Breaking the backend's tests.** The backend runs `frontend/src/config` and `frontend/src/utils`
  under Node to check Django against them (golden tests, live in CI).

## Constraints

- Checks that must pass after every step: `npm run lint` (0 errors), `npm test`, `npm run build`, the
  Playwright suite against Django, and the backend suite (`pytest`, with Node and `frontend/node_modules`).
- `domain/` (today's `config/` and `utils/`) stays plain ESM JavaScript with relative imports only: the
  backend's tests import these files with Node directly, without Vite, so no JSX, no `@/` alias, no
  TypeScript syntax. Types for it come from JSDoc or `.d.ts` files beside it.
- Moving `config/` and `utils/` is one commit that also updates the 16 backend files that name their
  paths (golden test scripts, `backend/tests/golden/record.py` `REFERENCE_PATHS`, four exporters, the
  golden README). No fixture is touched: no recorded case input contains these paths (checked; they
  appear only in provenance metadata).
- The browser tests' helpers (`tests/e2e/helpers.js`) are updated with any UI change they drive, such
  as the date fields.

## Approaches

1. **Feature folders, migrated incrementally (chosen).** `app/`, `features/<name>/`, `shared/`,
   `domain/`. Moves happen one feature at a time, each with no behaviour change, so feature work can
   continue between steps. Costs many small steps and import churn while it runs.
2. **Keep the folders by type, only split the large files.** Cheapest, but a new feature still spreads
   across `pages/`, `components/`, `hooks/` and `services/`, which is the problem being solved.
3. **Rewrite in a new framework or full TypeScript.** Would get there in one go, but stops feature work
   for weeks, and risks behaviour changes the tests don't catch. Ruled out.

## Design

### Folder structure

```text
frontend/src/
├── app/                      # what wires the app together
│   ├── main.jsx, App.jsx     #   entry, top-level routes
│   ├── providers.jsx         #   QueryClient, Branding, Auth, Toasts
│   └── staff/                #   AdminApp routes, Shell, navigation, route guards
├── features/
│   ├── landing/              # public site (LandingPage, landing sections)
│   ├── apply/                # application wizard (DashboardPage.tailwind.jsx → ApplyPage, steps,
│   │                         #   application components, draft/AI/match calls, their hooks)
│   ├── my-applications/      # customer page
│   ├── auth/                 # staff sign-in, password pages, auth context
│   ├── home/                 # staff dashboard and its charts
│   ├── cases/                # applications list and the case page (admin/case/*)
│   ├── pipeline/
│   ├── rules/                # credit rules editor, eligibility rules
│   ├── workflow/             # workflow editor (admin/workflow/*)
│   ├── settings/             # Settings page shell; one folder per tab (branding, crb, kyc, templates,
│   │                         #   theme, danger zone, …)
│   ├── products/             # loan products tab (large enough to stand alone)
│   ├── partners/             # partners tab and partner requests
│   ├── team/                 # users, roles, profile
│   ├── branches/, agents/
│   ├── audit/, data-requests/, health/
│   └── notifications/
├── shared/
│   ├── api/                  # client.js (one fetch client), schema.d.ts (generated), query keys
│   ├── ui/                   # components/ui/* plus the workspace primitives in admin/components.jsx
│   ├── form/                 # FormField, FieldGroup, FileUploadField
│   ├── brand/                # Logo, BrandingProvider
│   ├── hooks/                # useObjectUrl and other cross-feature hooks
│   └── lib/                  # today's lib/* helpers
├── domain/                   # today's config/ and utils/: business rules shared with the backend
└── assets/
```

Inside a feature: `pages/` (route components), `components/`, `hooks/`, `api.js` (its backend calls
and query hooks), and `index.js` exporting only what other code may use. A feature imports from
`shared/`, `domain/` and another feature's `index.js`, never from another feature's internals.
`shared/` and `domain/` import from no feature.

Routes stay as they are; `app/` imports each feature's pages lazily, as `App.jsx` and `AdminApp.jsx`
do today.

### Backend calls and server data

- `shared/api/client.js` grows from `admin/api.js` (fetch, same-origin cookie, errors carrying
  `status` and `code`). It adds what the axios clients provide today: a per-call timeout
  (`AbortSignal.timeout`, combined with the caller's signal), a bearer token for the draft endpoints,
  `FormData` bodies, and a base path other than `/api/v1` for `/api/draft`, `/api/ai` and `/api/otp`.
  Axios is removed once nothing uses it.
- **TanStack Query** loads and caches server data. Each feature's `api.js` exports query and mutation
  hooks (`useCase(id)`, `useUpdateSettings()`), and pages stop keeping their own loading and error
  state in `useEffect`. Query keys live in one place per feature, so a mutation can refresh what it
  changed.
- Direct `fetch` calls in components (case page, templates, data requests, branding, terms, lookups)
  move into their feature's `api.js`.

### UI toolkit

Tailwind with the Radix-based building blocks in `shared/ui/` is the one toolkit. The only MUI use,
the two date fields in the wizard (`WizardSteps.jsx`, date of birth with its 18–65 range, and one
other date), becomes a native `<input type="date">` styled with the existing input classes, with
`min` and `max` for the age range. It stores the same `YYYY-MM-DD` value. MUI, its date pickers and
Emotion are then removed. *My call:* the native picker looks like the browser's own rather than MUI's;
if the MUI look must stay, `react-day-picker` in a Radix popover is the alternative.

### Splitting the large files

| File (lines) | Split into |
| --- | --- |
| `admin/pages/SettingsPage.jsx` (1,953) | the page shell (tab list, save bar) and one module per tab under `features/settings/` |
| `pages/DashboardPage.tailwind.jsx` (1,917) | `ApplyPage` (routing between steps, submit) plus hooks for its state (validation, submit, prefill) |
| `admin/pages/ProductsTab.jsx` (1,687) | product list, product editor, and its sections (pricing, limits, documents, eligibility) |
| `pages/apply/WizardSteps.jsx` (1,623) | one file per step |
| `admin/case/CasePage.jsx` (1,615) | page shell, header and actions, and the data hooks; panels already live beside it |
| `admin/pages/RulesPage.jsx` (1,329) | rule list, rule editor, draft testing, publishing |

Each split moves code without changing it; behaviour is fixed by the existing unit and browser tests.

### TypeScript

- `tsconfig.json` with `allowJs`, `checkJs: false`, `strict` for `.ts`/`.tsx`, `noEmit`; `npm run
  typecheck` (`tsc --noEmit`) joins lint in CI.
- `shared/api/schema.d.ts` generated from `backend/contract/openapi.node.yaml` with
  `openapi-typescript` (`npm run api:types`). The contract is what Django serves (`manage.py
  contract_diff`). Feature `api.js` files may become `api.ts` and use these types.
- New files may be `.ts`/`.tsx`. Existing files convert only when they are split. `domain/` stays
  JavaScript (constraint above).

### Guardrails

- ESLint: `import/no-restricted-paths` (or `no-restricted-imports` patterns) for the import rules
  above; `max-lines` at 600 (warning while the refactor runs, error at the end, `domain/` exempt).
- `package.json`: runtime libraries (React, React Router, Radix, Recharts, Leaflet, face-api, QR,
  Tailwind's runtime helpers) under `dependencies`; build and test tools under `devDependencies`;
  `ioredis` (browser tests only) moves to `devDependencies`. `swagger-ui-dist` stays a dependency
  with a comment: Django serves its files for the ZRA test page.
- The `@/` alias (already in `vite.config.js`) for imports outside the current feature, outside
  `domain/`.

### Order of work (my call)

The staff workspace first, where most large files and most new features are, then the applicant side.

1. Groundwork: `package.json` fix, `tsconfig` and `typecheck`, generated API types, ESLint rules as
   warnings, TanStack Query and the shared client (with tests), `app/` and `shared/` folders.
2. `domain/`: move `config/` and `utils/` with the backend's paths in the same commit.
3. Staff workspace, one feature per step: settings (and its split), products, cases (and the case
   page split), rules, workflow, then the smaller pages.
4. Applicant side: wizard (split, date fields, MUI removed), my applications, landing.
5. Axios removed; lint rules switched to errors; old empty folders gone; README's project structure
   updated.

## Left to the builder

- Exact file names inside each feature, and where a component used by two features lives (`shared/`
  when it has no feature logic, else the feature that owns it, exported from its `index.js`).
- Which pages move to TanStack Query in the step that moves them, and which follow later.
- Query cache settings (stale time per kind of data), within "no behaviour change" for what users see.
