# Files and the proposed commit

Which changes in the working tree belong to configuration from other systems, which don't, and the signed commit proposed for them. **Committed on 18 December 2026** with the owner's explicit approval, as the one signed commit of §3, accepted as an internally verified development milestone only (not UAT, provider certification or production acceptance). Nothing has been pushed, merged or deployed. The changes of §1 were left out of it and are still in the working tree.

Branch `feat/django-backend`, above `693c580` ("docs(backend): add the loan buyout guides, decisions and release checklist"). Paths are from the repository root.

## 1. Not part of this work: left exactly as found

| Path | State | Whose | What it does |
|---|---|---|---|
| `backend/ai/engine.py` | Modified | Another development session | Adds `checkDocs()` and an unfinished `checkOcr()`. `checkOcr` calls `read_settings()`, which doesn't exist (the module has `read_setting()`), and its body stops after one check. Nothing calls either function and both names are only read when called, so the module imports, and every test passes with it. Calling `checkOcr` would raise `NameError`. It is neither changed nor committed here |
| `Izyane LOS KYC Business Case DRAFT - revised.docx` | Deleted | Not this work | Left deleted, not restored and not staged |
| `Izyane LOS KYC Business Case Updated.docx` | Deleted | Not this work | Left deleted, not restored and not staged |

`backend/ai/routes.py` is in the same folder as `engine.py` but its change is this work's (§2.2). The two files are separate, so committing one doesn't touch the other.

## 2. This work's files

### 2.1 New (64)

| Where | Files |
|---|---|
| `backend/integrations/` (30) | `__init__.py`, `apps.py`, `categories.py`, `changes.py`, `connections.py`, `effective.py`, `governance.py`, `health.py`, `mapping.py`, `mappings.py`, `middleware.py`, `models.py`, `records.py`, `routes.py`, `selectors.py`, `serializers.py`, `snapshots.py`, `sources.py`, `sync.py`, `tasks.py`, `versions.py`; `migrations/__init__.py`, `migrations/0001_initial.py`, `migrations/0002_source_overridable_fields.py`; `providers/__init__.py`, `providers/base.py`, `providers/http.py`, `providers/rest_json.py`, `providers/soap_xml.py`, `providers/transactions.py` |
| `backend/contract/` (2) | `openapi.integrations.yaml` (the 45 operations), `baseline-2026-12-17.json` (the 207 operations from before, fingerprinted, with the approved change) |
| `backend/tests/` (10) | `integration_case.py`, `test_integrations_flow.py`, `test_integrations_security.py`, `test_integrations_integrity.py`, `test_integrations_resilience.py`, `test_integrations_units.py`, `test_integrations_hardening.py`, `test_integrations_scenarios.py`, `test_api_preserved.py`, `perf_integrations_catalogue.py` (timings, run by hand: its name keeps it out of the default run) |
| `backend/docs/integrations/` (22) | `README.md`, `ASSESSMENT.md`, `ARCHITECTURE.md`, `ADMIN-GUIDE.md`, `PROVIDER-ONBOARDING.md`, `OPERATIONS.md`, `SECURITY.md`, `INTEGRITY.md`, `API-PRESERVATION.md`, `DECISIONS.md`, `READINESS.md`, `TRACEABILITY.md`, `CONSUMERS.md`, `PRODUCTS.md`, `SCENARIOS.md`, `SNAPSHOTS.md`, `POLICY-RULES.md`, `PERFORMANCE.md`, `CUTOVER.md`, `DEPENDENCIES.md`, `ISSUES.md`, `MANIFEST.md` |

`__pycache__` folders are ignored by `.gitignore` and aren't part of it.

### 2.2 Changed (40)

| Path | Why |
|---|---|
| `backend/los/settings.py` | The app, the `OneReading` middleware, the routes, the Celery import and beat entry, and four settings: `LOS_CURRENCY`, `LOS_INTEGRATION_PRIVATE_HOSTS`, `LOS_INTEGRATIONS_SECONDS`, `LOS_INTEGRATION_ADAPTERS` (with `LOS_INTEGRATION_EXTRA_ADAPTERS`) |
| `backend/requirements.txt` | `lxml>=6.2,<7` declared, approved ([DEPENDENCIES.md](DEPENDENCIES.md)) |
| `backend/core/contract.py` | Merges `openapi.integrations.yaml` into the served schema; documents the approved 400 on `PUT /settings/{key}` |
| `backend/configuration/settings_views.py` | `PUT /settings/{key}` asks `integrations.sources.check_settings` first (the approved refusal) |
| `backend/applications/` (20): `activation.py`, `buyout_estimate.py`, `cases.py`, `customer.py`, `eligibility.py`, `facts.py`, `lms_sync.py`, `loan_policy.py`, `loan_purposes.py`, `matching.py`, `non_performing.py`, `obligation_routes.py`, `obligations.py`, `offer_documents.py`, `own_loans.py`, `preapproval.py`, `public.py`, `rule_routes.py`, `submission.py`, `terms.py` | Every reader of products and collateral goes through `integrations/effective.py` ([CONSUMERS.md](CONSUMERS.md)). `submission.py` keeps a snapshot. `terms.py` and `eligibility.py` honour the two product rules of D-15. `facts.py` and `matching.py` value a draft with the catalogue in force |
| `backend/workflow/` (5): `actions.py`, `case_routes.py`, `case_view.py`, `case_work_routes.py`, `document_routes.py` | The same, for cases; `actions.py` keeps a copy at approval |
| `backend/ai/routes.py` | Its product lookup goes through `products_in_force()` |
| `backend/tests/` (6): `test_api_docs.py`, `test_application_helpers.py`, `test_db_schema.py`, `test_match_commitments.py`, `test_models_roundtrip.py`, `test_schema_contract.py` | Reviewed one by one in [API-PRESERVATION.md §5](API-PRESERVATION.md#5-the-six-existing-test-files-that-changed): each follows a new table, file or function, and none loses an assertion |
| `backend/HANDOFF.md` | A section for this work |
| `backend/contract/README.md` | The two new contract files |
| `backend/docs/coverage/README.md` | The count of operations only Django has |
| `backend/docs/loan-buyouts.md` | Points to the 45 operations, which aren't in `openapi.django.yaml` |

Nothing under `api/` (Node), `web/` (pages), `parity/` or any snapshot recorded from Node was changed.

## 3. The proposed commit

### 3.1 Staging, by name only

So that nothing of another session's is picked up, the files are added by path. Never `git add -A`, `git add .` or `git commit -a`.

```sh
git add -- \
  backend/integrations \
  backend/contract/openapi.integrations.yaml backend/contract/baseline-2026-12-17.json backend/contract/README.md \
  backend/docs/integrations backend/docs/coverage/README.md backend/docs/loan-buyouts.md backend/HANDOFF.md \
  backend/los/settings.py backend/requirements.txt backend/core/contract.py backend/configuration/settings_views.py backend/ai/routes.py \
  backend/applications/activation.py backend/applications/buyout_estimate.py backend/applications/cases.py backend/applications/customer.py \
  backend/applications/eligibility.py backend/applications/facts.py backend/applications/lms_sync.py backend/applications/loan_policy.py \
  backend/applications/loan_purposes.py backend/applications/matching.py backend/applications/non_performing.py \
  backend/applications/obligation_routes.py backend/applications/obligations.py backend/applications/offer_documents.py \
  backend/applications/own_loans.py backend/applications/preapproval.py backend/applications/public.py \
  backend/applications/rule_routes.py backend/applications/submission.py backend/applications/terms.py \
  backend/workflow/actions.py backend/workflow/case_routes.py backend/workflow/case_view.py \
  backend/workflow/case_work_routes.py backend/workflow/document_routes.py \
  backend/tests/integration_case.py backend/tests/test_integrations_flow.py backend/tests/test_integrations_security.py \
  backend/tests/test_integrations_integrity.py backend/tests/test_integrations_resilience.py backend/tests/test_integrations_units.py \
  backend/tests/test_integrations_hardening.py backend/tests/test_integrations_scenarios.py backend/tests/test_api_preserved.py \
  backend/tests/perf_integrations_catalogue.py \
  backend/tests/test_api_docs.py backend/tests/test_application_helpers.py backend/tests/test_db_schema.py \
  backend/tests/test_match_commitments.py backend/tests/test_models_roundtrip.py backend/tests/test_schema_contract.py
```

Then, before committing, check that exactly 104 files are staged and that none of §1 is among them:

```sh
git diff --cached --name-only | wc -l          # 104
git diff --cached --name-only | grep -E 'ai/engine.py|\.docx$'   # nothing
```

### 3.2 The message

```text
feat(backend): take lending configuration from an LMS or core banking system

Each of 24 configuration categories (products, prices, limits, fees,
collateral, eligibility, affordability and the rest) can come from the
LOS's own Settings, an LMS or a core banking system, independently. A
new deployment is its own source for all 24, so nothing changes until
two people switch a category.

Connections speak REST/JSON or SOAP/XML through mappings configured by
administrators, with encrypted credentials, SSRF checks, timeouts,
retries and a circuit breaker. Synchronisation runs in Celery, keeps
versions and history, and needs a second person to approve what
changes. Every reader of products and collateral now goes through the
configuration in force, and each application keeps a snapshot of what
it was checked against.

Adds 45 operations and keeps the 207 that existed. The one change to an
existing operation, PUT /settings/{key} refusing values another system
owns with 400 externally_owned, was approved by the owner. Declares
lxml, which the SOAP adapter imports.

Tested against stand-in systems only. No real LMS or FLEXCUBE system
has been connected, and it is not production-ready: see
backend/docs/integrations/READINESS.md.
```

Signed with `git commit -S` (Pinentry asks for the passphrase). Not pushed, merged or deployed.

### 3.3 If the owner prefers smaller commits

The same files split the way the loan buyout work was committed: `feat(backend)` for `integrations/`, the readers, settings, contract and requirements; `test(backend)` for the tests; `docs(backend)` for the documents and the handoff, in that order.
