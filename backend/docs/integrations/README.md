# Configuration from other systems

The LOS can take its loan products, prices, limits and lending rules from another system, such as an LMS or a core banking system, instead of from its own Settings. This is category by category, so a deployment can be all internal, all external or a mix (hybrid). This folder is the technical record of how that works.

- **Nothing changes until somebody switches it on.** A new deployment is its own source for all 24 categories. Every page, endpoint and calculation works exactly as before until one category is switched to another system, and that takes two people.
- **It is backend only.** There are 45 new operations under `/api/v1/integrations`, `/api/v1/products/{id}/configuration` and `/api/v1/applications/{id}/configuration`. No page was added or changed.
- **It knows no vendor.** It speaks REST/JSON and SOAP/XML to an address and through a mapping that an administrator configures. No real LMS or FLEXCUBE specification was available, so none is claimed or built in. See [PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md).
- **It moves no money.** It only reads configuration. Financial transactions with another system are a contract that refuses every call ([DECISIONS.md](DECISIONS.md#d-14-no-financial-transactions)).
- **It is not production-verified.** Every test runs against a stand-in system of our own making. See [READINESS.md](READINESS.md) for what is outstanding.

## The documents

| For | Document |
|---|---|
| What existed, what was missing, and the endpoint inventory before any change | [ASSESSMENT.md](ASSESSMENT.md) |
| How it is built: layers, tables (ERD) and sequences | [ARCHITECTURE.md](ARCHITECTURE.md) |
| Administrators who connect a system and switch a category | [ADMIN-GUIDE.md](ADMIN-GUIDE.md) |
| Whoever connects a particular LMS or core banking system, and what to ask its owner for | [PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md) |
| Whoever runs the servers | [OPERATIONS.md](OPERATIONS.md) |
| Security reviewers | [SECURITY.md](SECURITY.md) |
| What stays true under concurrency, retries and failure | [INTEGRITY.md](INTEGRITY.md) |
| What happened to the API that existed before | [API-PRESERVATION.md](API-PRESERVATION.md) |
| Every decision taken, and the ones the institution still has to take | [DECISIONS.md](DECISIONS.md) |
| What is done, what was verified and what is outstanding | [READINESS.md](READINESS.md) |

The acceptance audit of 18 December 2026 added these:

| Audit section | For | Document |
|---|---|---|
| §2 | Every requirement of the specification, what meets it and how it was shown | [TRACEABILITY.md](TRACEABILITY.md) |
| §3 | Every part of the backend that reads products or collateral rules | [CONSUMERS.md](CONSUMERS.md) |
| §4, §5 | How products from another system are kept and offered | [PRODUCTS.md](PRODUCTS.md) |
| §6 | Scenarios A to G, end to end | [SCENARIOS.md](SCENARIOS.md) |
| §7, §8 | Versions, snapshots and switching sources | [SNAPSHOTS.md](SNAPSHOTS.md) |
| §9 | External products and the LOS's own credit policy | [POLICY-RULES.md](POLICY-RULES.md) |
| §13 | Performance at realistic sizes | [PERFORMANCE.md](PERFORMANCE.md) |
| §15 | Node, Django and the cut-over | [CUTOVER.md](CUTOVER.md) |
| §16 | Python packages, licences and known vulnerabilities | [DEPENDENCIES.md](DEPENDENCIES.md) |
| §21 | Everything not finished, verified or decided | [ISSUES.md](ISSUES.md) |
| §23 | Which files belong to this work, and the proposed commit | [MANIFEST.md](MANIFEST.md) |

Phase 2 (hardening and operational readiness, from 21 December 2026) added these, and brought several of the above up to date:

| Phase 2 section | For | Document |
|---|---|---|
| All | What Phase 2 did, how it was shown, and what is left | [PHASE2.md](PHASE2.md) |
| §2 | The 24 categories, each taken end to end | [COVERAGE.md](COVERAGE.md) |
| §3 | Known vulnerabilities, fixed | [DEPENDENCIES.md §3](DEPENDENCIES.md#3-known-vulnerabilities-fixed-in-phase-2) |
| §4 | PostgreSQL, Redis and Celery really failing, on disposable containers | [RECOVERY.md](RECOVERY.md) |
| §5 | Measured at 100, 1,000 and 10,000 records, and 50,000 refused | [PERFORMANCE.md §5–6](PERFORMANCE.md#5-phase-2-what-was-measured) |
| §6 | How the configuration in force is resolved, and one reading per task | [CONSUMERS.md §6](CONSUMERS.md#6-phase-2-how-the-configuration-in-force-is-resolved) |
| §7, §8 | The 45 operations reviewed, and credentials from creation to revocation | [SECURITY.md §8–9](SECURITY.md#8-credentials-from-creation-to-revocation) |
| §9 | Database roles and what each may do | [INTEGRITY.md §8](INTEGRITY.md#8-database-roles) |
| §10 | The test-only provider simulator (not FLEXCUBE, and not certification) | [SIMULATOR.md](SIMULATOR.md) |
| §11 | What to watch and when to alert | [MONITORING.md](MONITORING.md) |
| §12 | Cut-over: what is enforced, the checklist, acceptance and rollback | [CUTOVER.md §5](CUTOVER.md#5-phase-2-enforced-prerequisites-checklist-acceptance-and-rollback) |
| §13 | What kind of decision each open one is | [DECISIONS.md](DECISIONS.md#phase-2-what-kind-of-decision-each-is) |
| §14 | User acceptance tests, for the business to run and sign | [UAT.md](UAT.md) |
| §15 | The API compared with `0388b17` | [API-PRESERVATION.md §8](API-PRESERVATION.md#8-phase-2-compared-with-0388b17) |
| §18 | Readiness, issues and the proposed commit | [READINESS.md](READINESS.md), [ISSUES.md](ISSUES.md), [MANIFEST.md](MANIFEST.md) |

The API itself (requests, answers, permissions and every error code) is in `contract/openapi.integrations.yaml`, and in Swagger at `/api/docs` with the rest.

## In one paragraph

An administrator adds a **connection** (address, authentication, limits) and a **mapping** for each category (what to ask for, where the records are in the answer, and which of their fields become which of ours). Both are tried, then put into service by a second person. A **synchronisation** retrieves the records and stores them in the LOS as **records** with numbered **versions**. A new or changed version waits for approval unless the category's policy activates it automatically. A **source change** (assessed, proposed by one person, approved by another) makes a category come from that connection. From then on, what applicants are offered is laid over Settings from the approved versions at read time, and no request from an applicant or officer ever waits on the other system. Each submitted application keeps a **snapshot** of the configuration it was checked against. Later changes from the other system apply to later applications, and they reach an existing case only through an approved **amendment**.

## Where the code is

| Module | What it does |
|---|---|
| `integrations/models.py`, `migrations/` | The 14 tables, their constraints and the triggers that keep decided rows unchanged (0001); fields an override may replace (0002) |
| `integrations/categories.py` | The 24 categories, their fields, and where each field goes on a product |
| `integrations/providers/` | The adapter interface (`base.py`), the guarded HTTP client (`http.py`), REST/JSON, SOAP/XML, and the transaction contract (`transactions.py`) |
| `integrations/mapping.py` | Turning one of their records into one of ours, by configuration alone |
| `integrations/sync.py`, `tasks.py` | Retrieving, filing versions, and the schedule (Celery beat, every 60 s) |
| `integrations/versions.py`, `records.py`, `connections.py`, `mappings.py`, `sources.py` | The services behind the endpoints |
| `integrations/effective.py`, `middleware.py` | The configuration in force: Settings with the approved external values laid over it, read once per request |
| `integrations/snapshots.py` | What each application keeps, pinning and amendments |
| `integrations/governance.py`, `changes.py` | Permissions, and changes that one person proposes and another decides |
| `integrations/health.py` | The health report |
| `integrations/credentials.py`, `management/commands/reencrypt_integration_secrets.py` | Reading stored credentials with the current or a previous key, and re-encrypting them after the key changes |
| `integrations/routes.py`, `serializers.py`, `selectors.py` | The endpoints, their inputs and their answers |

Tests: `tests/test_integrations_flow.py`, `_security.py`, `_integrity.py`, `_resilience.py`, `_units.py`, `_scenarios.py` (the audit's scenarios A to G) and `_hardening.py` (what the audit asked to be shown), with `tests/integration_case.py` as the stand-in system and the people who use it. `tests/test_api_preserved.py` checks the API that existed before. `tests/perf_integrations_catalogue.py` measures large catalogues; it is run by hand, not by the suite ([PERFORMANCE.md](PERFORMANCE.md)).

Phase 2 added `_categories.py` (each of the 24 categories end to end), `_credentials.py` (rotating the key and revoking), `_cutover.py` (the prerequisites a switch enforces), `_monitoring.py` (health and alerts), `_privileges.py` (what each database role may do), `_resolver.py` (one reading of the configuration per background task) and `_simulator.py`, with `tests/provider_simulator.py` as the simulator. Two more are run by hand: `tests/perf_integrations_load.py` (100 to 50,000 records) and `tests/drill_integrations_infrastructure.py` (PostgreSQL, Redis and Celery really failing, on disposable containers; [RECOVERY.md](RECOVERY.md)).
