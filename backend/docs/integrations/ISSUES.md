# Outstanding issues

Everything known about configuration from other systems that is not finished, not verified or not decided, on 18 December 2026. Each item says how serious it is, what it stops, and who can close it. The decisions themselves (B-1 to B-12) are in [DECISIONS.md §2](DECISIONS.md#2-decisions-for-the-institution); an item here that waits on one says which.

"Blocks" means what can't go ahead until the item is closed: further **development**, user acceptance testing (**UAT**), or use in **production**.

## 1. Waiting on someone outside the development work

| # | Issue | Severity | Blocks | Who closes it |
|---|---|---|---|---|
| I-1 | **No real system has been connected.** Every test runs against a stand-in of our own. No LMS or FLEXCUBE specification, test environment or credentials were available, so no mapping for a real system exists and none is claimed ([PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md)) | High | UAT with a real system, production | The system's owner and the institution |
| I-2 | **No independent security review or penetration test.** The code-level tests show the controls against a stand-in. They don't replace either ([SECURITY.md](SECURITY.md)) | High | Production | The institution |
| I-3 | **No user acceptance testing.** Administrators and the credit department haven't used it, and there are no pages for it (B-8) | High | Production | The institution |
| I-4 | **Business decisions open:** B-1 to B-12 | High for B-1 to B-4; the rest before the feature they concern | The first switch (B-1 to B-4), production | The institution |
| I-5 | **Infrastructure controls** that code can't enforce: an egress firewall, the database role, the custody of `LOS_SECRETS_KEY`, who sets `LOS_INTEGRATION_PRIVATE_HOSTS` ([SECURITY.md §4](SECURITY.md#4-what-the-deployment-must-provide)) | High | Production | Whoever runs the servers |

## 2. Known limits of what was built

| # | Issue | Severity | Blocks | What would close it |
|---|---|---|---|---|
| I-6 | **A large catalogue is slow to list.** At 1,000 products, `GET /products` takes about 700 ms on one thread and serves 1.6 a second with 8 at once, because the configuration in force is computed on every request. At 50 to 200 products it is 60 to 170 ms ([PERFORMANCE.md](PERFORMANCE.md)) | Medium; low at today's catalogue sizes | Production with a catalogue of several hundred products | A cache of the configuration in force, invalidated on every approval, switch and Settings change. Outlined in [PERFORMANCE.md §4](PERFORMANCE.md#4-what-is-left), not built, because a cache that missed one invalidation would show applicants figures that are no longer approved |
| I-7 | **One external source per category.** Two systems can't both supply loan products. Each can supply different categories (B-10, [PRODUCTS.md](PRODUCTS.md)) | Low until two systems are wanted for one category | Nothing today | A decision (B-10), then a change of the `configuration_sources` key |
| I-8 | **One facility fee per product.** A source with several fees needs a mapping that names the one the LOS charges. The others aren't charged ([PRODUCTS.md](PRODUCTS.md)) | Medium if a real product has several fees | Production of such a product | A specification of how the LOS should charge several fees: a business rule nobody has given |
| I-11 | **Seven categories are recorded but not calculated with:** penalties, grace periods, repayment methods, insurance, terms and conditions, collateral valuation and restructuring rules (D-9, B-6) | Low; they are shown and kept in snapshots | Using them for more than display | B-6, then the product rules to calculate with them |
| I-12 | **A table owner or superuser can bypass the triggers** that keep decided rows unchanged. No database can stop its owner ([SNAPSHOTS.md](SNAPSHOTS.md)) | Medium | Production | The LOS connects with a role that is neither (I-5) |
| I-13 | **Node knows nothing of other systems.** If a request reaches Node after a category is switched, Node files against Settings. A switch refuses to go ahead unless Django answers every route and Node's scheduled jobs have stopped, and the health report counts any application filed without a configuration (`unrecordedApplications`). Nothing stops a proxy from being changed back later ([CUTOVER.md](CUTOVER.md)) | High during the cut-over; none after Node is retired | Switching any category while Node still serves | The cut-over plan; the operations rule to roll back categories before moving any route back to Node |
| I-14 | **Changing `LOS_SECRETS_KEY` means entering every credential again.** There is no external secret manager and no re-encryption step (B-7) | Medium | Production, if the institution's key policy requires rotation | B-7; a KMS or vault behind `core/security/secrets.py` |
| I-15 | **No certificate pinning.** TLS certificates are checked against the trust store, or a CA certificate given for the connection | Low | Nothing, unless the institution's policy requires pinning | A decision, then a pinned public key on the connection |
| I-16 | **No limit on how often staff may call the integration endpoints.** The LOS limits sign-in, one-time codes, AI and ZRA lookups. The integration endpoints are staff-only and need a permission, and what they reach outside is limited per connection (`requestsPerMinute`), with one open synchronisation per category. A member of staff could still call a test or a preview repeatedly | Low | Nothing | A per-user limit on `test`, `preview` and `sync` with `core/security/ratelimit.py` |

## 3. Verification that is incomplete

| # | Issue | Severity | Blocks | What would close it |
|---|---|---|---|---|
| I-17 | **External ↔ hybrid switching is tested on 16 of the 24 categories.** The stand-in system maps 16 categories, so a deployment with all 24 external wasn't run end to end. The other 8 are switched by the same code, category by category ([SNAPSHOTS.md §4](SNAPSHOTS.md#4-switching-sources)) | Low | Nothing; recommended before UAT | A stand-in mapping for all 24, and one test that switches each in and out |
| I-18 | **No load test.** Concurrency was tested on one machine with real PostgreSQL and Redis. It shows the locks and indexes are right, not how a cluster behaves under load ([INTEGRITY.md](INTEGRITY.md)) | Medium | Production | A load test on a staging cluster, with the institution's expected catalogue and traffic |
| I-19 | **Redis and database failures are simulated, not caused.** The tests make Redis and the database raise the errors they raise when they go away, at the moment that matters. A worker that stopped and a worker that lost its run are tested. A real outage and a network partition between workers weren't ([INTEGRITY.md](INTEGRITY.md)) | Low | Nothing | A fault-injection run on a staging cluster |

## 4. Housekeeping

| # | Issue | Severity | Blocks | What would close it |
|---|---|---|---|---|
| I-9 | **Known vulnerabilities in four pinned packages,** none new: `cryptography` 45.0.7 and `djangorestframework` 3.16.1 (deployed), `pytest` and `werkzeug` (tests only). Not upgraded, as the audit asked ([DEPENDENCIES.md §3](DEPENDENCIES.md#3-known-vulnerabilities)) | Medium for the two deployed | Production, by the institution's patch policy | The planned dependency upgrade, in its own change |
| I-10 | **`openapi_schema_validator` is imported by tests but not declared.** It comes with `openapi-core` (`parity/requirements.txt`), as it already did for two tests at `693c580` ([DEPENDENCIES.md §5](DEPENDENCIES.md#5-what-the-integration-code-imports)) | Low | Nothing | Declare it in `requirements-dev.txt` in the same dependency change as I-9 |
| I-20 | **`test_the_database_under_test_matches_too` fails on a database that Node's migrator never set up.** It predates this work and passes on a stack that Node migrated | Low | Nothing | Run it only on a Node-migrated stack, as now |
| I-21 | **The parity test client prints a deprecation warning from `httpx`** on every request (828 on the last run). It predates this work and changes no result | Low | Nothing | The planned dependency upgrade |
| I-22 | **A parity slot set up before a new migration must be recreated.** The parity harness saves every table once, on a slot's first run, and restores it before each test, `django_migrations` included. On a slot set up before `integrations` 0002, the restore takes 0002's record away while its column stays, and the next `restart-django` fails with "column overridable_fields already exists". Found on 18 December 2026; that slot was recreated (`stack.sh down`, `up`, `up-django`) and the suite run again | Low | Nothing; a slot set up after this work is unaffected | Recreate any parity slot set up before this work |

## 5. Closed during the audit

So that nothing is lost, the audit's findings that were fixed rather than left:

| Found | Fixed | Evidence |
|---|---|---|
| A `local_override` policy let an override replace any field | `overridableFields` names the fields that may be replaced, and both the policy change and its approval refuse while an override outside the list is in force | `test_an_override_replaces_only_the_fields_the_policy_names` |
| Reversing the migration could silently widen overrides | Reversal is refused while a category names its fields | `test_taking_the_tables_out_is_refused_while_it_would_change_what_is_in_use` |
| A request could see two configurations if a switch landed halfway through | One reading per request (`OneReading` middleware) | `test_one_request_reads_the_configuration_once_however_many_modules_ask`, `test_a_version_approved_meanwhile_isnt_seen_by_an_operation_under_way` |
| A draft was valued with built-in haircuts while collateral came from another system | It is valued with the catalogue in force ([CONSUMERS.md §4](CONSUMERS.md#4-one-inconsistency-found-and-corrected-one-left-for-a-decision)) | `test_a_draft_is_valued_with_the_haircuts_in_force_once_one_comes_from_another_system` |
| An application filed by Node after a switch went unnoticed | Counted in the health report, and a notice to administrators | `test_an_application_filed_outside_this_backend_is_noticed` |
| `lxml` was imported but not declared | Declared | [DEPENDENCIES.md §1](DEPENDENCIES.md#1-the-one-change-lxml-is-declared) |
| The product list was built twice when some products existed only in another system, and thousands of record ids were sent back to the database | Built once, and the database chooses versions and overrides with a subquery ([PERFORMANCE.md §3](PERFORMANCE.md#3-what-was-changed)) | `test_reading_the_configuration_takes_the_same_queries_for_any_number_of_products`, `tests/perf_integrations_catalogue.py` |
| Untested: sign-in by API key and basic authentication, mutual TLS, and a TLS refusal against a real handshake | Tests against a TLS server of our own, with its own authority and client certificates | `test_a_server_is_trusted_only_as_far_as_its_connection_says_and_ours_is_presented`, `test_each_way_of_signing_in_sends_what_it_should_and_nothing_more` |
| Untested: approving what a second person had already rejected; an external DTD; a synchronisation during a switch or while a case is filed; mappings saved at the same moment | Tested; each behaved as designed | `test_what_was_rejected_cant_be_approved_afterwards`, `test_xml_with_a_document_type_is_refused`, the races in [INTEGRITY.md §6](INTEGRITY.md#6-the-audits-list) |
| Six of the 45 new operations were called by no test but the 401/403 one, and 16 of the 23 operations that take a body had never answered 400 to anything | Each used as an administrator would, its answer checked against its schema; every operation that takes a body sent unknown names and a non-object | `test_what_only_the_permission_test_reached_answers_as_documented`, `test_every_operation_that_takes_input_refuses_what_it_doesnt_accept_and_changes_nothing` ([API-PRESERVATION.md §6](API-PRESERVATION.md#6-the-45-new-operations-one-by-one)) |
