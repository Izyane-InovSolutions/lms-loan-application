# Assessment and gap analysis

This was written before the first change (17 December 2026, at commit `693c580`, branch `feat/django-backend`) and records what the backend had, what could be reused, what had to change and what was missing. The work followed this order: [ARCHITECTURE.md](ARCHITECTURE.md) is the design that came out of it.

## 1. What the backend was

- **Django 5.2 and DRF 3.16, ported from the Node backend** (`api/`), which stays the reference. Node's 24 tables never change. Django adds tables of its own only in its own migrations, with foreign keys to Node's tables written as SQL.
- **Routes in one list.** Each module has `ROUTES = [(method, "/path/:param", handler)]`, collected in `settings.LOS_V1_ROUTES`. A view is a plain function returning a dict. `@documented(...)` ties it to an operation in the contract, and `manage.py contract_diff` checks the served schema against `contract/openapi.node.yaml` (Node's 169 operations) and `openapi.django.yaml` (Django's own 38).
- **Configuration was Settings.** Loan products, collateral types, haircuts and LTVs were the `products` and `collateral` settings: one JSON row each in the Settings store (`core/settings_store.py`), built into products by `applications/products.py`. Buyout and consolidation rules were the `loanPurposes` setting, with drafts approved by a second person (`applications/loan_policy.py`). Credit rules were versioned rulesets (`applications/rulesets.py`).
- **Everything read Settings live.** Call sites in more than 20 modules built products or the collateral catalogue from the stored setting whenever they needed one. A case was always worked against today's Settings, as Node's still are.
- **One LMS, for one job.** `applications/lms.py` and `lms_sync.py` hand an approved application to a Frappe LMS and read loans back by email. That is about applications, not configuration, and it is unchanged.

## 2. What was reused

| Existing | Used for |
|---|---|
| `core/security/secrets.py` (AES-256-GCM, `enc:v1:`) | Every credential of a connection |
| `core/audit.py` (`audit_log`) | Every significant action, without secret values |
| `staff/notify.py` | Telling approvers and managers what needs them |
| `core/rbac.py`, `core/roles.py` | Staff sign-in and roles. The four integration permissions sit beside them ([DECISIONS.md D-1](DECISIONS.md#d-1-permissions-of-their-own)) |
| `core/after.py` (`enqueue` after commit), Celery and beat | Synchronisations and the schedule |
| `core/kv.py` (Redis) | Circuit breakers, rate limits, OAuth tokens and the schedule's lock |
| `applications/products.py` builders | Still the only place a product is built. External values are laid over what they build |
| `applications/loan_policy.py` drafts | Buyout and consolidation rules from another system become a draft of the loan policy, with that policy's own approval |
| `applications/activation.py` `routes_check` | A switch is refused unless Django answers every route |
| `core/contract.py`, `contract_diff`, drf-spectacular | The new operations are documented and checked the same way |
| `tests/_integration_servers.py` `HttpStub` | The stand-in systems of the tests |

## 3. What had to change in existing code

- **The read path.** Every caller that built products or the collateral catalogue from the stored setting now reads them through `integrations/effective.py`: `Configuration()` for today's, `configuration_for(application)` for a case's. While every category is internal, both give exactly what Settings gives, and the full suite passes with its assertions unchanged. The callers are in `applications/` (cases, customer, own_loans, public, buyout_estimate, loan_purposes, matching, activation, loan_policy, rule_routes, obligations, obligation_routes, non_performing, preapproval, offer_documents, lms_sync, submission), `workflow/` (case_view, case_routes, case_work_routes, document_routes, actions) and `ai/routes.py`. Settings' own validators and `delete_product` still read the stored setting, as they edit it.
- **Submission and approval.** `applications/submission.py` reads the configuration once and keeps a snapshot of it, in the same transaction as the new application. `workflow/actions.py` keeps one at approval for a case that followed today's configuration until then.
- **Two rules an integration can bring.** `applications/terms.py` refuses a repayment frequency or interest calculation that a product doesn't allow, but only for a product that lists them, which only an integration does. `applications/eligibility.py` `monthly_budget` leaves a minimum disposable income, but only where an affordability rule supplies one.
- **The Settings guard.** `PUT /settings/products` and `/settings/collateral` refuse a change to a value another system owns ([API-PRESERVATION.md §4](API-PRESERVATION.md#4-what-behaves-differently-and-when)).
- **Settings and wiring.** In `los/settings.py`: the app, its routes, its Celery task and beat entry, and three settings ([OPERATIONS.md](OPERATIONS.md#settings)). `core/contract.py` also merges `contract/openapi.integrations.yaml`.

## 4. Gap analysis

The numbers in this table refer to the sections of the specification.

| § | Required | Before | Now |
|---|---|---|---|
| 3 | A source for each category of configuration | Settings only | 24 categories, each internal or from one connection (`categories.py`, `configuration_sources`) |
| 4 | Internal, LMS, core banking and hybrid modes, set by API, validated, audited and approved | None | The mode follows from the sources. Switching is assessed, proposed and approved, and audited |
| 5 | Adapters, strategy, dependency inversion, a registry, no vendor in the core | One Frappe client for applications | `Adapter` interface, `LOS_INTEGRATION_ADAPTERS` registry, REST/JSON and SOAP/XML. The core imports no adapter |
| 6 | Connection APIs, several authentication types, timeouts, retries, rate limits, capabilities, encrypted credentials | None | 8 operations. None, basic, bearer, API key, OAuth2 client credentials, and a client certificate (mTLS) with any of them |
| 7 | Validated, normalised local storage; no outside call when products are read or applications made | None | Records and versions, with constraints and triggers. Requests from applicants and officers read only the database |
| 8 | Manual, scheduled, full, incremental and single synchronisations; retries, idempotency, concurrency, history, recovery; failures that corrupt nothing | None | `sync.py`: leases, heartbeats, an advisory lock per category, request keys, backoff, loss limits, recovery and history |
| 9 | Mapping by API, no executable expressions, exact decimals | None | `mapping.py`: read-only paths, 15 named transforms, `Decimal` throughout, preview before publishing |
| 10 | Ownership and overrides; approved overrides never overwritten silently | None | Read-only or local override per category. An override has an expiry, and a conflict opens when their value moves under it |
| 11 | A snapshot for each application; agreed terms change only by an authorised amendment; referenced products retired, never deleted | Cases followed Settings | `configuration_snapshots`, `application_configurations` (only ever added to), and amendments approved by a second person |
| 12 | Impact assessment, matching, duplicates, conflicts, approval, history and rollback for a switch | None | `sources.py`: assessment, blocking checks repeated at approval, pinning of every case, history and rollback |
| 13 | Last approved configuration in use, staleness, circuit breakers, no silent fallback | None | Approved versions stay in force when retrieval fails. `maxAgeMinutes` makes them stale, and only `whenUnavailable: use_internal` falls back to Settings |
| 14 | No financial transactions without specifications, authorisation, idempotency and reconciliation | Frappe hand-off of approved applications (unchanged) | A contract that refuses every call. Synchronisation can't reach it |
| 15 | Separation of concerns, light views, ORM, indexes and constraints, safe migrations | — | Services by area, views of a few lines, ORM except for locks and triggers. The migration reverses cleanly |
| 16 | RBAC, maker-checker, SSRF, response validation, size limits, rate limits, masking, audit | RBAC and secrets existed | Four permissions, four-eyes on every decision, a resolver-pinned HTTP client, limits on everything read ([SECURITY.md](SECURITY.md)) |
| 17 | Administration and observability | None | 45 operations, and `GET /integrations/health` |
| 18 | Endpoint inventory and contract before changes, nothing broken | Contract existed | Baseline of 207 operations, and `tests/test_api_preserved.py` ([API-PRESERVATION.md](API-PRESERVATION.md)) |
| 19 | Functional, security, concurrency, resilience and regression tests on PostgreSQL and Redis | — | 147 tests in `tests/test_integrations_*.py` and 4 in `tests/test_api_preserved.py`, on PostgreSQL 18 and Redis 8 (the CI images), plus the whole existing suite and the parity suite |

What could not be done: real provider mappings (no specification or test environment), financial transactions (§14 forbids them without one), and anything that needs a person outside the codebase. [READINESS.md](READINESS.md) lists these.

## 5. The endpoint inventory before any change

`contract/baseline-2026-12-17.json` has every operation the server gave at `693c580` before the first change, each with its `operationId` and a SHA-256 fingerprint of everything its schema says (parameters, bodies, responses and every schema they reference). There are 207 operations: Node's 169 and Django's own 38. By path:

| Path | Operations |
|---|---|
| `/api/v1/applications` | 51 |
| `/api/v1/admin` | 38 |
| `/api/v1/auth` | 14 |
| `/api/v1/me`, `/api/v1/settings` | 13 each |
| `/api/v1/rules` | 7 |
| `/api/v1/roles`, `/users`, `/zra` | 6 each |
| `/api/draft`, `/api/v1/drafts`, `/api/v1/reports` | 5 each |
| `/api/v1/partner` | 4 |
| `/api/otp` | 3 |
| `/api/ai`, `/api/v1/audit`, `/branding`, `/demo`, `/kyc`, `/loan-purposes`, `/notifications`, `/verification` | 2 each |
| `/api/cron`, `/api/v1/client-errors`, `/customer-options`, `/dashboard`, `/legal`, `/match`, `/officers`, `/overview`, `/own-loans`, `/partners`, `/prefill`, `/products`, `/referrals`, `/stages`, `/workflow` | 1 each |

The per-endpoint list with each one's purpose and permissions is in `docs/coverage/endpoints-*.md` and the two contract files. Before any change, `spectacular --validate --fail-on-warn` passed, and `contract_diff` matched all 169 of Node's operations and found the 38 of Django's own.
