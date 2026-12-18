# Readiness

Where configuration from other systems stands on 18 December 2026, after the acceptance audit: what is built, what was verified and how, and what has to happen before it is used for real.

**It is not production-ready.** The LOS's side is built and tested against a stand-in system of our own, on real PostgreSQL and Redis. It has not been connected to any real LMS or core banking system, reviewed by an independent security reviewer, accepted by its users, or approved by the business.

**Committed on 18 December 2026**, as one signed commit on `feat/django-backend`, with the owner's explicit approval. The owner accepted it as an internally verified development milestone only: that is not UAT approval, external provider certification or production acceptance. Nothing has been pushed, merged or deployed.

| Level | Where it stands |
|---|---|
| **Implementation completeness** | **Complete for what can be built without outside inputs.** Not built: a mapping for any real system (no specification, I-1), pages for administrators (backend only, B-8), and financial transactions (deliberately, D-14) |
| **Internal verification** | **Done, with stated limits.** Every requirement that could be shown here was shown by tests against the stand-in ([TRACEABILITY.md](TRACEABILITY.md)). Limits: no load test (I-18), Redis and database failures simulated rather than caused (I-19), 16 of the 24 categories switched end to end (I-17), and no live Celery worker in the tests |
| **External provider verification** | **Not started.** It needs a real system's specification, test environment and credentials (I-1, [PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md)). Passing tests against the stand-in proves nothing about a real system |
| **UAT readiness** | **Not ready.** It needs the decisions B-1 to B-4 (I-4), a provider's test environment, and either pages for administrators (B-8) or an agreement to test through the API (I-3) |
| **Production readiness** | **Not ready.** Beyond the above, it needs an independent security review and penetration test (I-2), user acceptance (I-3), the deployment's own controls (I-5), a load test at the expected catalogue size (I-6, I-18), and the cut-over order of [CUTOVER.md](CUTOVER.md) |

## 1. What is built

| Area | State |
|---|---|
| 24 categories, each internal or from one connection; internal, LMS, core banking and hybrid modes | Built and tested |
| Connections: REST/JSON and SOAP/XML; none, basic, bearer, API key and OAuth2 client credentials, with an optional client certificate; limits, rate limits, retries, circuit breaker; encrypted credentials | Built and tested, including mutual TLS against a real handshake |
| Mappings without code: read-only paths, 15 transforms, exact decimals, preview, four-eyes publication | Built and tested |
| Synchronisation: manual and scheduled; full, incremental and single; leases, idempotency, loss limits, recovery, history, notices | Built and tested |
| Records, versions, approval, matching, new external-only products, overrides with expiry (limited to named fields if the policy says so), conflicts | Built and tested |
| Source switching with assessment, blocking checks, pinning, history, policy changes, suspension and rollback | Built and tested |
| Snapshots for every application, amendments by a second person | Built and tested |
| Configuration in force laid over Settings, read once per request, and every existing reader moved onto it ([CONSUMERS.md](CONSUMERS.md)) | Built. Tested by the whole existing suite with its assertions intact, and by the parity suite |
| Health report, audit trail, structured logs | Built and tested |
| The API: 45 operations, documented; the 207 that existed preserved, one changing as approved | Built and tested, each operation on its own ([API-PRESERVATION.md](API-PRESERVATION.md)) |
| Settings refusing what another system owns (`400 externally_owned`) | Built, tested, **approved** by the owner on 18 December 2026 |
| `lxml` declared in `requirements.txt` | Done, **approved** on 18 December 2026 ([DEPENDENCIES.md](DEPENDENCIES.md)) |
| Financial transactions with another system | **Deliberately not built.** A contract that refuses every call ([DECISIONS.md D-14](DECISIONS.md#d-14-no-financial-transactions)) |
| Pages for administrators | **Not part of this work** (backend only) |
| A mapping for any real system (FLEXCUBE or another LMS) | **Not built:** no approved specification or test environment was available |

## 2. What was verified

All runs use PostgreSQL 18 and Redis 8 in isolated Docker stacks, never a shared or production database, and never a real outside system.

| Check | Result |
|---|---|
| `tests/test_integrations_flow.py`: from the first connection to an application that keeps what it was offered | 23 passed |
| `tests/test_integrations_security.py`: permissions, four-eyes, credentials, SSRF, hostile answers, read-only, audit | 49 passed |
| `tests/test_integrations_integrity.py`: concurrency, idempotency, leases, losses, database triggers, races on real connections | 24 passed |
| `tests/test_integrations_resilience.py`: down, slow, refused, circuit breaker, schedule, recovery, expiry, staleness, partial answers, SOAP | 14 passed |
| `tests/test_integrations_units.py`: paths, transforms, terms and budget rules, XML | 43 passed |
| `tests/test_integrations_scenarios.py`: the audit's scenarios A to G ([SCENARIOS.md](SCENARIOS.md)) | 19 passed |
| `tests/test_integrations_hardening.py`: what the audit asked to be shown: snapshots, switching, maker-checker, TLS and sign-in, every operation's input and answers, performance seams | 56 passed |
| `tests/test_api_preserved.py`: the 207 operations from before, present, and unchanged but for the approved one | 5 passed |
| Every one of the 45 new operations: who may call it, its input refused, each status checked against its schema | All 45 ([API-PRESERVATION.md §6](API-PRESERVATION.md#6-the-45-new-operations-one-by-one)) |
| An independent comparison of the served schema with `693c580`, without the baseline or contract files | 0 removed, 206 identical, 1 changed as approved (prose only), 45 added ([API-PRESERVATION.md §3](API-PRESERVATION.md#3-an-independent-comparison-with-693c580)) |
| `manage.py check`, `makemigrations --check` | No issues, no changes |
| `spectacular --validate --fail-on-warn`, `contract_diff` | Pass; "The served schema matches the contract" |
| `contract/openapi.node.yaml`, `openapi.django.yaml` | Unchanged since `693c580` |
| Migrations forward, back and forward again; reversal refused while it would lose a decision | Pass (`tests/test_db_schema.py`, `test_taking_the_tables_out_is_refused_while_it_would_change_what_is_in_use`) |
| A clean install of `requirements.txt`, `pip check`, `pip-audit` | Installs; no broken requirements; 17 known advisories in 4 packages pinned before this work, none new ([DEPENDENCIES.md](DEPENDENCIES.md)) |
| `ruff` and `bandit` on the integration code and tests | Clean; bandit's 3 findings are explained in [SECURITY.md §6](SECURITY.md#6-the-audits-list-of-attacks) |
| The parity suite (`parity/`): Django's HTTP answers against the snapshots recorded from Node, on its own stack | **965 passed, 85 skipped, none failed** (38 minutes, on a slot recreated for this run: I-22). The skipped ones need a stack started in ZRA UAT mode (64) or with demo access, which Django has off in production (20), and one is a known difference in when staff are emailed; the same 85 as on any run. The 828 warnings are `httpx`'s deprecation notice (I-21) |
| The whole suite, on the final code | **1,637 passed, 7 skipped, none failed**, of the 1,644 collected (37 minutes). The run was started with pytest's logging plugin switched off, which removes the `caplog` fixture, so the only two tests that use it (`test_credentials_go_in_and_never_come_out`, `test_integration_sms.py::test_a_failed_customer_text_is_logged`) couldn't start. Both passed when run again normally on the same code. The 7 skipped are the live ClamAV tests, which need a disposable clamd |

The whole suite on the untouched code (`693c580`) gave 1,403 passed, 1 failed and 7 skipped. The one failure, `test_the_database_under_test_matches_too`, needs a database that Node's migrator set up (I-20). So nothing that passed before fails now.

**Bugs found by these tests and fixed** (details in [SECURITY.md §3](SECURITY.md#3-problems-found-and-fixed-during-this-work), [INTEGRITY.md §5](INTEGRITY.md#5-problems-found-and-fixed-during-this-work) and [ISSUES.md §5](ISSUES.md#5-closed-during-the-audit)):

- an SSRF route through NAT64, 6to4 and Teredo addresses;
- a slow answer that could hold a worker past its time limit;
- a database trigger that protected nothing on one table;
- a race that answered 409 to a repeated request instead of giving back its run;
- a 500 on a switch where a product existed only in the other system;
- an override that could replace any field under `local_override`;
- a request that could see two configurations if a switch landed halfway through it;
- a draft valued with built-in haircuts while collateral came from another system;
- an application filed by Node after a switch going unnoticed.

**What was not run:**

- a load test (I-18);
- tests against any real provider (I-1);
- an independent penetration test (I-2). The code-level security tests don't replace one.

## 3. Before it is used for real

| # | What | Who |
|---|---|---|
| 1 | Decide when to push and merge `feat/django-backend`. Committed and signed on 18 December 2026 ([MANIFEST.md](MANIFEST.md)); not pushed or merged | The owner |
| 2 | Take the business decisions B-1 to B-4, then the others as their features are wanted ([DECISIONS.md §2](DECISIONS.md#2-decisions-for-the-institution)) | The institution |
| 3 | Get each system's approved specification and a test environment, then write and verify its mappings there ([PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md)) | The system's owner and the institution |
| 4 | An independent security review and a penetration test of the 45 operations and of the outbound connections | The institution |
| 5 | User acceptance testing by administrators and the credit department, through the API or through pages if they are wanted (B-8) | The institution |
| 6 | Put the deployment's own controls in place: egress firewall, database roles, key custody ([SECURITY.md §4](SECURITY.md#4-what-the-deployment-must-provide)) | Infrastructure, Information Security |
| 7 | Deploy: migrate, restart the API, worker and beat, and check routing ([OPERATIONS.md](OPERATIONS.md#deploying)) | Whoever runs the servers |
| 8 | Move every route to Django and stop Node's scheduled jobs before the first switch ([CUTOVER.md](CUTOVER.md)) | Whoever runs the servers |
| 9 | Connect the production system, retrieve, compare with the system's own screens, and switch one group of categories at a time | Administrators, two of them |

Until items 2 to 6 are done, it must not be described as production-verified, whatever the tests say. Everything outstanding is in [ISSUES.md](ISSUES.md).
