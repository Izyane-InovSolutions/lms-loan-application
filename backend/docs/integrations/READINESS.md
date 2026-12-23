# Readiness

Where configuration from other systems stands on 21 December 2026, after Phase 2 (hardening and operational readiness): what is built, what was verified and how, and what has to happen before it is used for real. What Phase 2 did is in [PHASE2.md](PHASE2.md).

**It is not production-ready.** The LOS's side is built and tested against stand-in systems of our own, on real PostgreSQL, Redis and Celery workers. It has not been connected to any real LMS or core banking system, reviewed by an independent security reviewer, accepted by its users, or approved by the business. Passing tests against a stand-in or the simulator don't make it production-verified.

**Committed on 18 December 2026** (`0388b17`), as one signed commit on `feat/django-backend`, with the owner's explicit approval. The owner accepted it as an internally verified development milestone only: that is not UAT approval, external provider certification or production acceptance. **Phase 2's changes are not committed**: the commit proposed for them is [MANIFEST.md §4](MANIFEST.md#4-phase-2-the-proposed-commit). Nothing has been pushed, merged or deployed.

| Level | Where it stands |
|---|---|
| **Implementation completeness** | **Complete for what can be built without outside inputs.** Phase 2 added the key rotation, the enforced cut-over prerequisites, one reading per background task and a faster first synchronisation. Not built: a mapping for any real system (no specification, I-1), pages for administrators (backend only, B-8), financial transactions (deliberately, D-14), and a rate limit on staff calls (it would change the contract: B-14) |
| **Internal verification** | **Done, with stated limits.** Every requirement that could be shown here was shown by tests against the stand-in ([TRACEABILITY.md](TRACEABILITY.md)); all 24 categories end to end ([COVERAGE.md](COVERAGE.md)); PostgreSQL, Redis and Celery workers really failed and recovered ([RECOVERY.md](RECOVERY.md)); load measured at 100 to 10,000 records ([PERFORMANCE.md §6](PERFORMANCE.md#6-phase-2-measured-at-100-1000-and-10000)). Limits: one machine, not a staging cluster (I-18); no replicas, failover or network partition (I-19) |
| **External provider verification** | **Not started.** It needs a real system's specification, test environment and credentials (I-1, [PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md)). The test-only simulator ([SIMULATOR.md](SIMULATOR.md)) rehearses the flows; like the stand-in, it proves nothing about a real system, and it is not FLEXCUBE |
| **UAT readiness** | **The pack is ready; UAT hasn't started.** 37 cases are written for the business to run and sign ([UAT.md](UAT.md)); none is accepted. Running them needs the decisions B-1 to B-4 (I-4), a provider's test environment, and either pages for administrators (B-8) or an agreement to test through the API (I-3) |
| **Production readiness** | **Not ready.** Beyond the above, it needs an independent security review and penetration test (I-2), user acceptance (I-3), the deployment's own controls (I-5: egress firewall, key custody, a database role that doesn't own the tables, B-13, B-16), a load test on a staging cluster at the expected catalogue size (I-18), and the cut-over of [CUTOVER.md §5](CUTOVER.md#5-phase-2-enforced-prerequisites-checklist-acceptance-and-rollback) |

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
| Health report, audit trail, structured logs | Built and tested; what to watch and alert on is in [MONITORING.md](MONITORING.md) |
| A new `LOS_SECRETS_KEY` without entering credentials again (`LOS_SECRETS_PREVIOUS_KEYS`, `manage.py reencrypt_integration_secrets`) | Built and tested in Phase 2 (D-26) |
| A switch refused without a running scheduler, or with credentials this deployment can't read; the database role reported | Built and tested in Phase 2 (D-27) |
| One reading of the configuration for each background task | Built and tested in Phase 2 ([CONSUMERS.md §6](CONSUMERS.md#6-phase-2-how-the-configuration-in-force-is-resolved)) |
| The API: 45 operations, documented; the 207 that existed preserved, one changing as approved | Built and tested, each operation on its own ([API-PRESERVATION.md](API-PRESERVATION.md)) |
| Settings refusing what another system owns (`400 externally_owned`) | Built, tested, **approved** by the owner on 18 December 2026 |
| `lxml` declared in `requirements.txt` | Done, **approved** on 18 December 2026 ([DEPENDENCIES.md](DEPENDENCIES.md)) |
| Financial transactions with another system | **Deliberately not built.** A contract that refuses every call ([DECISIONS.md D-14](DECISIONS.md#d-14-no-financial-transactions)) |
| Pages for administrators | **Not part of this work** (backend only) |
| A mapping for any real system (FLEXCUBE or another LMS) | **Not built:** no approved specification or test environment was available |

## 2. What was verified

All runs use PostgreSQL 18 and Redis 8 in isolated Docker stacks, never a shared or production database, and never a real outside system.

### 2.1 Phase 2 (21 December 2026)

On the final code, with the upgraded packages. Details and how each failure met on the way was resolved: [PHASE2.md §5](PHASE2.md#5-regression-17).

| Check | Result |
|---|---|
| The whole Django suite | **1,692 passed, 7 skipped, none failed** (the 7 are the live ClamAV tests) |
| The integration tests within it | **283 passed** (228 at `0388b17`) |
| The parity suite, against Node's snapshots | **965 passed, 85 skipped, none failed**, the same as at `0388b17` |
| Real PostgreSQL, Redis and Celery failures ([RECOVERY.md](RECOVERY.md)) | **13 of 13 scenarios passed, none failed**, on the final code with the upgraded packages (28 minutes, fresh containers, none left behind): workers killed, competing deliveries, PostgreSQL paused, restarted and cut off mid-write, Redis down and restarted, the provider failing midway, everything restarted, a long outage, history protected, throughput ([RECOVERY.md §2.3](RECOVERY.md#23-the-final-run-on-the-final-code)) |
| Load at 100, 1,000 and 10,000 records, and 50,000 refused ([PERFORMANCE.md §6](PERFORMANCE.md#6-phase-2-measured-at-100-1000-and-10000)) | 4 of 4 passed; Celery throughput 2 of 2 |
| The served schema compared with `0388b17` | Byte-identical; `contract_diff` matches; `--fail-on-warn` passes |
| `pip-audit` | No known vulnerabilities (17 advisories at `0388b17`) |
| `check`, `makemigrations --check`, `ruff`, `bandit` | No issues, no changes, nothing, the same three explained findings |

### 2.2 The acceptance audit (18 December 2026)

Kept as it was recorded then.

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
| 1 | Approve, or not, the signed commit proposed for Phase 2 ([MANIFEST.md §4](MANIFEST.md#4-phase-2-the-proposed-commit)); then decide when to push and merge `feat/django-backend`. `0388b17` is committed and signed; nothing is pushed or merged | The owner |
| 2 | Take the business decisions B-1 to B-4, then the others as their features are wanted ([DECISIONS.md §2](DECISIONS.md#2-decisions-for-the-institution)) | The institution |
| 3 | Get each system's approved specification and a test environment, then write and verify its mappings there ([PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md)) | The system's owner and the institution |
| 4 | An independent security review and a penetration test of the 45 operations and of the outbound connections | The institution |
| 5 | User acceptance testing by administrators and the credit department, with the pack in [UAT.md](UAT.md), through the API or through pages if they are wanted (B-8) | The institution |
| 6 | Put the deployment's own controls in place: egress firewall, a database role that doesn't own the tables ([INTEGRITY.md §8](INTEGRITY.md#8-database-roles)), key custody and rotation ([SECURITY.md §8](SECURITY.md#8-credentials-from-creation-to-revocation)), alerts ([MONITORING.md](MONITORING.md)) ([SECURITY.md §4](SECURITY.md#4-what-the-deployment-must-provide)) | Infrastructure, Information Security |
| 7 | Deploy: migrate, restart the API, worker and beat, and check routing ([OPERATIONS.md](OPERATIONS.md#deploying)) | Whoever runs the servers |
| 8 | Move every route to Django and stop Node's scheduled jobs before the first switch ([CUTOVER.md](CUTOVER.md)) | Whoever runs the servers |
| 9 | Connect the production system, retrieve, compare with the system's own screens, and switch one group of categories at a time | Administrators, two of them |

Until items 2 to 6 are done, it must not be described as production-verified, whatever the tests say. Everything outstanding is in [ISSUES.md](ISSUES.md).
