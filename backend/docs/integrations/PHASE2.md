# Phase 2: hardening and operational readiness

What Phase 2 did to configuration from other systems, how each part was shown, and what is left. It started from the signed commit `0388b17` of 18 December 2026 and was done on 21 December 2026, backend only.

**What this is and isn't.** It is internal development work, verified internally. Nothing here is UAT acceptance, an external provider's certification, an independent penetration test or production acceptance. Every test ran against stand-ins of our own making, on disposable PostgreSQL and Redis. No real LMS or FLEXCUBE system was connected. Nothing was committed, pushed, merged or deployed: the commit proposed for this work is in [MANIFEST.md §4](MANIFEST.md#4-phase-2-the-proposed-commit), and waits for the owner's approval.

## 1. Where it started

| | |
|---|---|
| Branch | `feat/django-backend` |
| HEAD | `0388b174058b2bacef22c82d2bd73ce27b243f53` (signed, not pushed). Not amended |
| Staged | Nothing, at the start and at the end |
| Another session's changes, left exactly as found | `backend/ai/engine.py` (modified), and the two deleted Business Case Word documents at the repository root. Not opened for editing, reverted, staged or committed ([MANIFEST.md §1](MANIFEST.md#1-not-part-of-this-work-left-exactly-as-found)) |

## 2. Section by section

| § | Asked for | What was done | Shown by | Where |
|---|---|---|---|---|
| 2 | All 24 categories end to end | Each category taken from the LOS, then an LMS, then a core banking system and back, in 11 steps, read where the LOS uses it. One defect found and fixed: an override of buyout or consolidation rules didn't reach the loan-policy draft | `test_integrations_categories.py` (26 tests) | [COVERAGE.md](COVERAGE.md) |
| 3 | Dependency vulnerabilities | `cryptography`, `djangorestframework`, `pytest` and `werkzeug` upgraded within their major versions; `openapi-schema-validator` declared for the parity tests. `pip-audit`: 17 advisories before, none after | `pip-audit`, the whole suite on the upgraded set | [DEPENDENCIES.md §3](DEPENDENCIES.md#3-known-vulnerabilities-fixed-in-phase-2) |
| 4 | Real PostgreSQL, Redis and Celery failures | 13 scenarios on disposable containers with real workers and beat: a worker killed mid-run, a task delivered twice to competing workers, PostgreSQL paused, restarted and cut off mid-write, Redis down and restarted, the provider failing midway, the application restarted, a long outage, history protected. Every scenario passed; one drill expectation and one health-report defect were corrected on the way | `drill_integrations_infrastructure.py`, evidence kept | [RECOVERY.md](RECOVERY.md) |
| 5 | Performance at 100, 1,000, 10,000 and 50,000 | Measured, not projected. A first synchronisation made five queries a record; now two. 50,000 is refused before it is all read | `perf_integrations_load.py`, the drill's `throughput` scenario, and a query-count test | [PERFORMANCE.md §5–6](PERFORMANCE.md#5-phase-2-what-was-measured) |
| 6 | Resolver consistency, PostgreSQL authoritative | A background task could see the configuration change halfway through; it now reads it once per task, as a request does. No cache was added: PostgreSQL stays the only source | `test_integrations_resolver.py` (mutation-checked) | [CONSUMERS.md §6](CONSUMERS.md#6-phase-2-how-the-configuration-in-force-is-resolved) |
| 7 | Security review of the 45 operations | Phase 2's list reviewed operation by operation. Added: a test that what a case keeps is shown only to staff who may see the case, and one that the cached OAuth token is encrypted in Redis. Rate limiting would change the contract (429), so it waits for approval (B-14). This is the developers' own review, not an independent penetration test | `test_integrations_security.py` | [SECURITY.md §9](SECURITY.md#9-phase-2s-list-against-the-45-operations) |
| 8 | Credential lifecycle | Credentials survive a new `LOS_SECRETS_KEY` (`LOS_SECRETS_PREVIOUS_KEYS` and `manage.py reencrypt_integration_secrets`). Credentials the deployment can't read block a switch. Without a key, nothing is saved (`500 secrets_key_missing`) | `test_integrations_credentials.py` | [SECURITY.md §8](SECURITY.md#8-credentials-from-creation-to-revocation) |
| 9 | Database integrity and least privilege | Representative roles created inside the test's transaction: an application role runs the whole flow and is refused every way round the triggers; a reader can't see credentials; the owner can switch the triggers off, which is why deployments must not connect as the owner. Nothing destructive was run outside a rolled-back transaction | `test_integrations_privileges.py` | [INTEGRITY.md §8](INTEGRITY.md#8-database-roles) |
| 10 | A test-only simulator | REST/JSON and SOAP/XML, sign-in, pages, changes since, and nine kinds of fault. Of our own design: it is not FLEXCUBE and claims no FLEXCUBE endpoint | `test_integrations_simulator.py` (13 tests) | [SIMULATOR.md](SIMULATOR.md) |
| 11 | Monitoring | Every item of §11 mapped to a field of the health report, with alert conditions. The report now stays within its contract while Redis is down | `test_integrations_monitoring.py` | [MONITORING.md](MONITORING.md) |
| 12 | Cut-over | Prerequisites enforced when a category is switched: routes, a running scheduler, credentials this deployment can read; the database role reported. A checklist, acceptance criteria and rollback. No live infrastructure touched | `test_integrations_cutover.py` | [CUTOVER.md §5](CUTOVER.md#5-phase-2-enforced-prerequisites-checklist-acceptance-and-rollback) |
| 13 | Decisions | Every decision classified as technical, business, provider or infrastructure. The technical ones were taken and recorded (D-25 to D-30); four new ones need someone else (B-13 to B-16). B-5, approved on 18 December, is unchanged. No credit policy was invented or approved on anybody's behalf | — | [DECISIONS.md](DECISIONS.md#phase-2-what-kind-of-decision-each-is) |
| 14 | UAT pack | 37 cases, each with what it needs, its steps, what to expect and fields for the tester and the business to fill. Nothing is marked accepted | — | [UAT.md](UAT.md) |
| 15 | API compared with `0388b17` | The served schema is byte-identical; no contract file changed | `spectacular`, `contract_diff`, `test_api_preserved.py` | [API-PRESERVATION.md §8](API-PRESERVATION.md#8-phase-2-compared-with-0388b17) |
| 16 | Architecture quality | Each change made in the module that owns it; no new service, table or production dependency | §4 below | — |
| 17 | Full regression | Every check of §17, compared with `0388b17` | §5 below | — |

## 3. What changed in the code

| File | Change | Why | Test |
|---|---|---|---|
| `integrations/versions.py`, `records.py`, `sources.py` | An override of buyout or consolidation rules, and its end, reach the loan-policy draft (`ours`, `refile_rules`, `propose_rules`) | §2 found the draft ignored them | `test_integrations_categories.py` |
| `integrations/versions.py`, `sync.py` | A record created by a synchronisation files its first version without asking for versions it can't have (`file_version(first=True)`) | §5: five queries a new record, now two | `test_integrations_hardening.py::test_each_record_a_first_synchronisation_brings_costs_two_queries` |
| `integrations/middleware.py`, `apps.py` | One reading of the configuration for each background task, as for each request; the integration's own tasks excepted | §6: a task could see two configurations | `test_integrations_resolver.py` |
| `integrations/sources.py`, `sync.py`, `health.py` | A switch is refused unless the scheduler ran in the last five minutes and the connection's credentials can be read; the database role is reported. The health report shows the scheduler | §12, D-27 | `test_integrations_cutover.py`, `test_integrations_monitoring.py` |
| `integrations/credentials.py` (new), `management/commands/reencrypt_integration_secrets.py` (new), `core/security/secrets.py`, `los/settings.py`, `connections.py` | Reading credentials with the current or a previous key, re-encrypting them, and refusing to save without a key | §8, D-26, D-30 | `test_integrations_credentials.py` |
| `integrations/providers/http.py`, `health.py` | Redis failing is a retryable `store_unavailable` for the run and nothing is asked of the other system; the health report stays within its contract (`open`, 0 failures, and why) | §4 found the report broke its contract | `test_integrations_monitoring.py`, `test_integrations_hardening.py`, the drill |
| `requirements.txt`, `parity/requirements.txt` | Upgrades within major versions, and a declared test dependency | §3 | The whole suite and the parity suite |

The 45 operations, their inputs, answers and permissions are unchanged ([API-PRESERVATION.md §8](API-PRESERVATION.md#8-phase-2-compared-with-0388b17)).

## 4. Architecture and code quality (§16)

| §16 asks for | Where it stands after Phase 2 |
|---|---|
| Lightweight views; services and selectors apart | Unchanged: `routes.py` reads, checks permission and calls a service or selector. Phase 2 added no route |
| Isolated provider adapters | Unchanged. Redis failing is turned into a provider error inside `providers/http.py` (`shared()`), so no adapter or caller handles `RedisError` |
| Centralised configuration resolution | Still `integrations/effective.py` only. Phase 2 extended the one reading per request to background tasks (`middleware.py`), with no second resolver and no cache |
| Clear boundaries; no duplicated logic | Stored credentials are read in one place (`credentials.reveal`): by the adapter, the certificate checks, the health report, the cut-over check and re-encryption alike. The OAuth token cached in Redis is read with the current key only; one that can't be read is fetched again. The deployment checks are one generator (`sources.deployment_checks`), used by the assessment and by the switch |
| No unnecessary raw SQL | One statement added: the fixed catalogue query (`pg_roles`, `pg_class`) behind the `databaseRole` check, with no input. The ORM can't express it |
| No hard-coded institution policy | None added. B-13 to B-16 are left to the people they belong to |
| No circular dependencies | None at module level among the 31 modules of `integrations/` (checked with a script over the import graph) |
| Indexes and constraints | No table, column, index or migration added. `makemigrations --check`: no changes |
| Clear exception handling | Redis: `store_unavailable`, retryable. No key: `500 secrets_key_missing`, nothing saved. A credential the deployment can't read: named in the switch's refusal, never shown |
| Maintainable tests | Seven new test files, one concern each, on the shared `integration_case` fixtures. Two new behaviours were mutation-checked: with the change undone, their tests fail |
| `ruff`, `bandit` | `ruff` (F, E4, E7, E9, B): nothing. `bandit`: the same three findings as at `0388b17`, explained in [SECURITY.md §6](SECURITY.md#6-the-audits-list-of-attacks) |

No microservice was introduced and no working component rewritten.

## 5. Regression (§17)

On the final code, 21 December 2026, with the upgraded packages (`djangorestframework` 3.18.3, `cryptography` 50.0.2, `pytest` 9.0.3, `werkzeug` 3.1.9) in a venv of their own. Disposable PostgreSQL 18 and Redis 8 only. Evidence is in the Phase 2 scratch folder (`…\phase2\regression`, `…\phase2\perf`, `…\phase2\infra`).

| §17 asks for | Result | At `0388b17` |
|---|---|---|
| The full Django suite | **1,692 passed, 7 skipped, none failed** of 1,699 collected (22 minutes). The 7 skipped are the live ClamAV tests, which need a disposable clamd | 1,637 passed, 7 skipped |
| The integration tests (`test_integrations_*.py`, part of the suite) | **283 passed**: the 228 of `0388b17`, 2 added to existing files, and 53 in the seven new files | 228 passed |
| The Node parity suite | **965 passed, 85 skipped, none failed** (39 minutes, slot 12 recreated, Django and the client on the upgraded packages). The 85 skipped are the same as before: ZRA UAT mode and demo access need a stack started for them | 965 passed, 85 skipped |
| API contract and OpenAPI | `spectacular --validate --fail-on-warn` passes; `contract_diff`: "The served schema matches the contract"; the served schema is byte-identical to `0388b17`'s | The same |
| Security, concurrency (in the suite) | `test_integrations_security.py` 50 passed, `_integrity.py` 24, `_privileges.py` 3 | 49 and 24 |
| Real infrastructure failures | **13 of 13 scenarios passed, none failed**, on the final code with the upgraded packages (28 minutes, fresh containers, none left behind): workers killed, competing deliveries, PostgreSQL paused, restarted and cut off mid-write, Redis down and restarted, the provider failing midway, everything restarted, a long outage, history protected, throughput ([RECOVERY.md §2.3](RECOVERY.md#23-the-final-run-on-the-final-code)) | Not run |
| Performance and load | 4 of 4 passed (100, 1,000, 10,000 and 50,000 refused); the drill's `throughput` 2 of 2 ([PERFORMANCE.md §6](PERFORMANCE.md#6-phase-2-measured-at-100-1000-and-10000)) | Not run |
| Dependency vulnerabilities | `pip-audit -r requirements.txt -r requirements-dev.txt`: no known vulnerabilities | 17 advisories |
| Django system checks | `manage.py check`: no issues | The same |
| Migration consistency | `makemigrations --check`: no changes. Phase 2 added no migration | The same |
| Forward and rollback migrations | `test_db_schema.py`, in the suite: forward, back and forward again, and reversal refused while it would change what is in use | The same |
| Static analysis | `ruff` (F, E4, E7, E9, B) on every changed file: nothing. `bandit` on `integrations/` and `core/security/secrets.py`: the same three findings as before, no new one. No import cycle | The same |
| Documentation | Every relative link and anchor in `docs/integrations/` and `HANDOFF.md` resolves; every test name the documents cite exists | — |

**Failures met on the way, and what they were.**

- **One real failure, from Phase 2 itself.** `test_integrations_resilience.py::test_within_one_attempt_a_connection_asks_again_after_a_pause` compared the circuit with an exact dictionary, and D-28 had added `known`. The assertion now also expects `known: True`; nothing it checked was dropped. It passes, with the other 13 in its file.
- **186 failures that weren't the code's.** The first full run was going when the development session restarted. From then on the surviving pytest process could start no Node child process (Windows status `0xC0000142`, DLL initialisation failed), and every test that compares with Node failed. The same tests pass in a new process (264 of 264 in the two files tried), and the whole suite was run again from the start.
- **20 tests skipped for want of a database.** A run whose `DATABASE_URL` named a database that exists only as a test database skipped the 20 tests that inspect that database itself. The suite was run again with `DATABASE_URL` naming slot 8's real database, as at `0388b17`.
- **The parity harness's `httpx` warning (I-21) is still printed**, 828 times. The upgrades didn't remove it; it changes no result.

## 6. What is left

Only work that needs someone outside development, an independent reviewer, the infrastructure, or the business:

| Kind | What | Register |
|---|---|---|
| External provider | A real system's approved specification, test environment and credentials; then its mappings, verified there | I-1 |
| Independent review | A security review and penetration test of the 45 operations and the outbound connections | I-2 |
| Business | Running and signing the UAT pack; the decisions B-1 to B-4 and, as features are wanted, the rest of B-1 to B-16 | I-3, I-4, [DECISIONS.md](DECISIONS.md) |
| Infrastructure | Egress firewall, key custody, a database role that doesn't own the tables, shipping the audit trail (B-16), a load test on a staging cluster with the institution's catalogue | I-5, I-12, I-18, I-25 |
| Owner | Approving the contract change a rate limit needs (B-14), the cut-over order (I-13), and this commit | I-16, I-13 |

The full register, with each issue marked resolved, partially resolved, outstanding or requiring external input, is [ISSUES.md](ISSUES.md#phase-2-status-21-december-2026). Readiness, level by level, is [READINESS.md](READINESS.md).
