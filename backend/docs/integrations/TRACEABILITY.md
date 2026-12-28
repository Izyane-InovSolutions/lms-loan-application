# Requirements traceability

Every requirement of the specification "Enterprise LOS Backend – Configurable LMS and Core Banking System Integration" (§2 to §22), what meets it, how that was shown, and what is left. Checked on 18 December 2026, on the working tree of `feat/django-backend` above `693c580`.

## How to read it

**Status** uses the audit's classifications:

| Status | Means here |
|---|---|
| Fully implemented and verified | Built, and shown end to end by automated tests on real PostgreSQL 18 and Redis 8, against a stand-in system of our own. **Never against a real LMS or core banking system** ([ISSUES.md](ISSUES.md) I-1) |
| Implemented but partially verified | Built, but some of its behaviour isn't shown by a test, or only part of its range is |
| Partially implemented | Some of it is built and some isn't |
| Not implemented | Not built |
| Blocked by external dependency | Can't be done without something from outside the development work |
| Awaiting business decision | Built as far as it can be without a decision only the institution can take |
| Not applicable | Doesn't apply, for the reason given |

A requirement isn't counted as met because a model, an endpoint or a service exists. Each "verified" names the test that shows the behaviour.

**Tests** are in `backend/tests/`. Short names: `flow` = `test_integrations_flow.py`, `sec` = `_security.py`, `int` = `_integrity.py`, `res` = `_resilience.py`, `units` = `_units.py`, `hard` = `_hardening.py`, `scen` = `_scenarios.py`, `pres` = `test_api_preserved.py`. The stand-in system and the people who use it are in `tests/integration_case.py`. The latest results of every suite are in [READINESS.md §2](READINESS.md#2-what-was-verified).

**Endpoints**: `…/x` means `/api/v1/integrations/x`. Others are written in full.

**Code**: files under `backend/integrations/` unless a folder is given. Tables are named by model (`Record` is `configuration_records`; the ERD is in [ARCHITECTURE.md](ARCHITECTURE.md)).

## §2 Existing system assessment

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-2.1 | Analyse the architecture, models, products, settings, configuration, collateral, eligibility and affordability, interest, workflow, T&C, integrations, auth, Celery and Redis, audit, endpoints, OpenAPI and tests | Fully implemented and verified | — | — | [ASSESSMENT.md](ASSESSMENT.md). The whole suite on `693c580` before any change: 1,403 passed, 1 failed (I-20), 7 skipped | — |
| R-2.2 | Identify what exists, what can be reused, what needs refactoring and what is missing; a gap analysis and plan before changing the architecture | Fully implemented and verified | — | — | [ASSESSMENT.md](ASSESSMENT.md) | — |
| R-2.3 | Don't duplicate models, services, endpoints or business logic | Fully implemented and verified | `effective.py` lays approved values over Settings. No second product model or product endpoint; existing readers call `configuration_for` or `today` | `/api/v1/products`, `/api/v1/settings` unchanged | [PRODUCTS.md](PRODUCTS.md), [CONSUMERS.md](CONSUMERS.md); `scen::test_the_existing_endpoints_give_whichever_products_are_in_force` | — |

## §3 Configurable data source management

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-3.1 | A central mechanism for authorised administrators to choose where each kind of configuration comes from | Fully implemented and verified | `sources.py`, `changes.py`, `governance.py`; `Source`, `Change` | `GET …/sources`, `GET …/sources/{category}`, `POST …/sources/assessment`, `POST …/sources/changes`, `POST …/changes/{id}/decision` | `flow::test_products_come_from_the_lms_once_the_switch_is_approved`, `sec::test_every_endpoint_turns_away_whoever_may_not_use_it` | — |
| R-3.2 | Sources: the LOS, an LMS, a core banking system, other providers | Fully implemented and verified | `Connection.system_type` (`lms`, `core_banking`, `other`); no connection means the LOS | `POST …/connections` | `scen::test_a_the_los_on_its_own_needs_no_other_system`, `scen::test_b_and_c_another_system_is_the_source_throughout_origination` (LMS and core banking) | — |
| R-3.3 | Each of the 24 named categories has its own source | Implemented but partially verified | `categories.py` (all 24); `Source` keyed by category | `GET …/catalogue`, `…/sources/{category}` | `scen::test_d_products_from_core_banking_collateral_and_fees_from_an_lms_the_rest_ours`, `scen::test_what_the_arrangement_amounts_to` | The stand-in maps 16 of the 24, so all 24 external at once wasn't run (I-17) |
| R-3.4 | Other relevant categories found during the analysis | Not applicable | — | — | The 24 are the specification's list. What else the LOS configures stays its own by design: credit rulesets, workflow, documents and purposes ([POLICY-RULES.md](POLICY-RULES.md)) | A further category is a row in `categories.py` and a mapping |
| R-3.5 | Not restricted to one external source | Fully implemented and verified | Any number of `Connection`s; each category from one | — | `scen::test_d_…`, `scen::test_e_two_lmses_each_keep_their_own_records` | Two sources for one category: I-7, B-10 |
| R-3.6 | Which system supplies which category | Awaiting business decision | — | — | — | B-1 |

## §4 Operating modes

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-4.1 | Internal mode | Fully implemented and verified | A new deployment is its own source for all 24 | `GET …/sources` (`mode: internal`) | `flow::test_a_new_deployment_is_its_own_source_and_offers_what_settings_say`, `scen::test_a_…`; the whole existing suite and the parity suite run in this mode | — |
| R-4.2 | LMS mode | Fully implemented and verified | `health.mode()` | as R-3.1 | `scen::test_b_and_c_…[lms]`, `scen::test_what_the_arrangement_amounts_to` | Against a stand-in only (I-1) |
| R-4.3 | Core banking mode | Fully implemented and verified | as R-4.2 | as R-3.1 | `scen::test_b_and_c_…[core_banking]` | Against a stand-in only; no FLEXCUBE (I-1) |
| R-4.4 | Hybrid mode | Fully implemented and verified | Category by category | as R-3.1 | `scen::test_d_…`, `scen::test_from_core_banking_back_to_the_los_one_category_at_a_time` | — |
| R-4.5 | Configured through the API, without code changes or redeployment | Fully implemented and verified | — | as R-3.1 | Every scenario test changes mode through the API | — |
| R-4.6 | Source changes validated, audited and subject to configurable approval | Fully implemented and verified | `sources.assess` (blocking checks at proposal and at approval, D-17), `changes.py`, `Governance.approvals` | `POST …/sources/assessment`, `…/changes/{id}/decision`, `PUT …/governance` | `scen::test_a_switch_that_cant_go_through_leaves_the_source_in_force`, `sec::test_one_person_cant_approve_what_they_set_in_motion`, `sec::test_significant_steps_are_in_the_audit_trail` | — |

## §5 Vendor-independent architecture

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-5.1 | Adapter, strategy, dependency inversion, service layer, registry or factory | Fully implemented and verified | `providers/base.py` (`Adapter`, `adapter_for`), `rest_json.py`, `soap_xml.py`; a service per area; transforms as named strategies (`mapping.TRANSFORMS`) | — | [ARCHITECTURE.md](ARCHITECTURE.md); `res::test_rates_from_a_soap_operation` and the REST tests go through one interface | — |
| R-5.2 | Standard contracts that providers implement | Fully implemented and verified | `providers/base.Adapter` (configuration), `providers/transactions.py` (transactions, refusing) | — | as R-5.1; `hard::test_nothing_financial_can_be_reached_or_switched_on` | — |
| R-5.3 | The lending logic doesn't depend on FLEXCUBE, an LMS, their formats or protocols | Fully implemented and verified | `applications/` and `workflow/` read only `effective.py`; nothing outside `integrations/` imports a provider | — | [CONSUMERS.md](CONSUMERS.md); no vendor name in any code file | — |
| R-5.4 | Adding a provider needs no substantial change to origination | Implemented but partially verified | A REST or SOAP system is a connection and mappings, without code. Another protocol is one `Adapter` subclass | — | Two stand-in LMSes and a stand-in bank are added by configuration alone in `scen` | No real provider has been added (I-1) |
| R-5.5 | Several connections; each category from the one chosen | Fully implemented and verified | as R-3.5 | — | `scen::test_d_…`, `scen::test_e_…` | — |
| R-5.6 | No hard-coded provider names, URLs, credentials, mappings or financial policies | Fully implemented and verified | Everything is a `Connection`, `Mapping`, `Source` policy or `Governance` row | — | A search of `integrations/` finds no vendor name, address or figure; the stand-ins exist only in tests | — |

## §6 External connection configuration

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-6.1 | Create, update, test, activate and deactivate connections | Fully implemented and verified | `connections.py`; `Connection` | `GET`/`POST …/connections`, `GET`/`PATCH …/connections/{id}`, `PUT …/connections/{id}/credentials`, `POST …/connections/{id}/test`, `POST …/connections/{id}/activation` | `flow::test_a_connection_is_tested_and_approved_before_it_is_used`, `flow::test_a_connection_out_of_service_stops_its_runs_at_once` | — |
| R-6.2 | Name, provider type and identifier, base URL, environment, API version, authentication, credentials, OAuth 2.0, API key, mutual TLS, headers, timeouts, retries, rate limits, schedules, capabilities, status | Fully implemented and verified | `Connection`: `name`, `system_type`, `key` and `adapter`, `base_url`, `environment`, `api_version`, `auth_type` (`none`, `basic`, `bearer`, `api_key`, `oauth2_client_credentials`) with `auth_settings` and encrypted `secrets` (including a client certificate and key), `ca_certificate`, `headers`, `limits` (`connectTimeoutMs`, `readTimeoutMs`, `maxAttempts`, `backoffMs`, `requestsPerMinute`, `maxResponseKb`, `maxPages`, `maxRecords`, `circuitFailures`, `circuitOpenSeconds`), `capabilities`, `status`. Schedules are per category on `Source` (`syncEveryMinutes`, `fullEveryHours`) | as R-6.1 | `hard::test_each_way_of_signing_in_sends_what_it_should_and_nothing_more` (basic, bearer, API key with either header, OAuth 2.0), `hard::test_a_server_is_trusted_only_as_far_as_its_connection_says_and_ours_is_presented` (mutual TLS), `res::test_within_one_attempt_a_connection_asks_again_after_a_pause`, `res::test_a_connection_failing_again_and_again_is_left_alone_for_a_while` | `apiVersion` is recorded, not sent (D-7). A schedule belongs to the category, because one connection may supply several on different rhythms |
| R-6.3 | REST, SOAP and other protocols through adapters | Fully implemented and verified (REST, SOAP) | `providers/rest_json.py`, `providers/soap_xml.py`; another protocol is a new `Adapter` | — | `flow` (REST throughout), `res::test_rates_from_a_soap_operation`, `res::test_a_soap_fault_changes_nothing_and_isnt_repeated` | — |
| R-6.4 | Credentials encrypted or held in a secret manager | Fully implemented and verified | AES-256-GCM with `LOS_SECRETS_KEY` (`core/security/secrets.py`, as for Settings) | `PUT …/connections/{id}/credentials` | `sec::test_credentials_go_in_and_never_come_out` (stored as `enc:v1:`) | A KMS or vault, if required: B-7, I-14 |
| R-6.5 | Credentials never in answers, logs, audit or errors | Fully implemented and verified | `connections.describe`; provider errors in our own words (`providers/http.py`) | — | `sec::test_credentials_go_in_and_never_come_out` (answers, health, audit, logs, changes, an error that repeats the secret), `sec::test_the_connection_service_never_puts_a_secret_in_what_it_describes`, `sec::test_a_credential_cant_be_put_where_it_would_be_shown`, `hard::test_a_server_is_trusted_only_…` (a private key isn't shown, and isn't left on disk) | — |

## §7 Local persistence

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-7.1 | Validated, mapped, normalised and saved in the LOS's database | Fully implemented and verified | `mapping.py`, `categories.clean`, `sync.py`; `Record`, `RecordVersion` | `GET …/records`, `GET …/records/{id}` | `flow::test_products_come_from_the_lms_once_the_switch_is_approved`, `units::test_a_record_that_cant_be_used_says_why_field_by_field` | — |
| R-7.2 | No call to the other system when somebody asks for products or applies | Fully implemented and verified | `effective.py` reads only the database | — | `res::test_applicants_are_served_from_what_is_kept_here_while_the_lms_is_down`, `scen::test_products_are_records_of_their_own_here_and_are_used_without_asking_again` | — |
| R-7.3 | Use what is kept here, approved and in effect | Fully implemented and verified | `effective.Overlay` (approved, within `effective_from` and `effective_to`) | — | `scen::test_a_version_that_has_ended_isnt_used`, `flow::test_products_come_from_the_lms_…` | — |
| R-7.4 | Metadata: internal id, external system, external id, product code, provider, source version, last sync, last success, effective and expiry dates, sync status, active status, record version, checksum, timestamps | Fully implemented and verified | `Record`: `id`, `internal_key`, `connection`, `external_id`, `external_code`, `source_version`, `last_sync_at`, `confirmed_at`, `sync_status`, `status`, `checksum`, `created_at`, `updated_at`. `RecordVersion`: `number`, `effective_from`, `effective_to`. `SyncState.last_success_at` | `GET …/records/{id}`, `GET …/products/{id}` | `flow::test_the_history_of_a_product_and_of_its_synchronisations`; the field table in [PRODUCTS.md](PRODUCTS.md) | — |
| R-7.5 | Database constraints against duplicates | Fully implemented and verified | Unique keys on `Record` (category, connection and external id; category, connection and internal key), `RecordVersion` (one pending per record), `SyncRun` (one open per category), `Source` (one per category) | — | `int::test_a_run_delivered_twice_is_carried_out_once`, `int::test_two_workers_given_one_run_carry_it_out_once`, `int::test_one_synchronisation_at_a_time_for_each_category` | — |
| R-7.6 | External ids never replace the LOS's own | Fully implemented and verified | `internal_key` and `external_id` are separate columns; a check constraint keeps each record's identity | `POST …/records/{id}/match` | `flow::test_a_product_only_the_lms_has`, `scen::test_e_…` | — |
| R-7.7 | Traceability between the LOS's records and the other system's | Fully implemented and verified | as R-7.4; `RecordVersion.run` and `.mapping` | `GET …/records/{id}`, `GET …/products/{id}`, `GET /api/v1/products/{id}/configuration` | `flow::test_the_history_of_a_product_and_of_its_synchronisations` | — |

## §8 Synchronisation

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-8.1 | Manual, full, incremental, single-record and per-category synchronisation | Fully implemented and verified | `sync.py`; `SyncRun.kind`; every run is one category | `POST …/syncs` | `flow::test_incremental_and_single_record_synchronisations`, `flow::test_products_come_from_the_lms_…` | Incremental needs the provider to support it (onboarding checklist) |
| R-8.2 | Scheduled, at configurable intervals, in Celery | Implemented but partially verified | `tasks.py` (`synchronise`, `tick`), the beat entry `los-integrations` in `los/settings.py`, `Source.sync_every_minutes` and `full_every_hours` | — | `res::test_the_schedule_starts_what_is_due_and_nothing_twice` runs the task bodies | No test starts a Celery worker or beat process. The tasks use the project's existing queue (`core.after`). Run beat and a worker on UAT ([OPERATIONS.md](OPERATIONS.md)) |
| R-8.3 | Retries with exponential backoff | Fully implemented and verified | `sync.py`, `providers/http.py` | — | `res::test_an_error_of_theirs_is_tried_again_later_each_time_after_longer`, `res::test_within_one_attempt_a_connection_asks_again_after_a_pause`, `res::test_refused_credentials_are_not_asked_again` | — |
| R-8.4 | Idempotency, concurrency protection, duplicate detection | Fully implemented and verified | Request keys; one open run per category (unique index); leases | `POST …/syncs` | `int::test_a_request_key_gives_back_the_run_it_made_and_nothing_else`, `hard::test_requests_with_different_keys_at_the_same_moment_make_one_run`, `int::test_asked_for_at_the_same_moment_one_synchronisation_is_queued`, `int::test_two_workers_given_one_run_carry_it_out_once`, `int::test_a_worker_that_lost_its_run_writes_nothing` | On one machine (I-18) |
| R-8.5 | Change detection | Fully implemented and verified | `Record.checksum`; a new `RecordVersion` only on a change | — | `scen::test_g_a_change_at_the_source_leaves_agreed_terms_alone` | — |
| R-8.6 | History, failure reporting, notifications | Fully implemented and verified | `SyncRun`, `SyncItem`, `health.py`, `staff.notify` | `GET …/syncs`, `GET …/syncs/{id}`, `GET …/health` | `flow::test_the_history_of_a_product_and_of_its_synchronisations`, `int::test_people_are_told_once_what_needs_them` | — |
| R-8.7 | Safe recovery after a failed run | Fully implemented and verified | Leases, recovery in `tick`, one transaction for a run's writes | `POST …/syncs/{id}/cancellation` | `res::test_a_run_whose_worker_stopped_is_started_again`, `hard::test_the_database_failing_halfway_through_writing_leaves_nothing_and_the_retry_writes_it_once`, `int::test_a_cancelled_run_writes_nothing` | — |
| R-8.8 | New, changed, unchanged, discontinued, invalid and conflicting records told apart | Fully implemented and verified | `SyncRun.counts`, `SyncItem`, `Conflict` | `GET …/syncs/{id}`, `GET …/conflicts` | `flow::test_what_the_lms_stops_offering_stops_at_once_and_what_is_merely_missing_does_not`, `flow::test_an_override_of_ours_needs_the_policy_and_a_second_person` (a conflict), `units::test_a_record_that_cant_be_used_says_why_field_by_field` | — |
| R-8.9 | A failed or partial run corrupts nothing and deactivates nothing valid | Fully implemented and verified | Complete-list checks, `maxLossShare`, `acceptLosses` (D-19) | `POST …/syncs` with `acceptLosses` | `res::test_an_answer_with_part_of_the_list_changes_nothing`, `int::test_too_many_products_leaving_at_once_need_somebody_to_say_so`, `int::test_an_empty_list_can_be_accepted_by_somebody_who_may_approve`, `hard::test_redis_going_away_stops_a_run_and_nothing_else` | — |
| R-8.10 | Discontinuation told apart from a failure to retrieve | Fully implemented and verified | `missing` after `missingAfter` complete lists; `discontinued` only when the source says so | — | `flow::test_what_the_lms_stops_offering_…`, `flow::test_a_product_missing_from_so_many_complete_lists_is_gone` | — |
| R-8.11 | Transactional where needed | Fully implemented and verified | `transaction.atomic` around a run's writes, each decision and each switch | — | `hard::test_the_database_failing_halfway_…`, `scen::test_a_switch_is_all_or_nothing` | — |

## §9 Configurable mapping

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-9.1 | A standard internal representation per category | Fully implemented and verified | `categories.py` fields, types and bounds | `GET …/catalogue` | `units::test_a_record_that_cant_be_used_says_why_field_by_field` | — |
| R-9.2 | Field mapping, type conversion, enumerations, currencies, dates, decimal precision, percentages, tenure units, required fields, external ids, nesting, provider-specific transforms | Fully implemented and verified | `mapping.py`: read-only paths (names, positions, `a[code=X]`); `values` lists for enumerations and currency codes; 15 `TRANSFORMS` such as `percent_to_fraction`, `basis_points_to_fraction`, `years_to_months`, `days_to_months` and `minor_units`; 9 date formats (`DATES`); `round: half_up`; `default`; `constant`. Required fields come from `categories.py` | `PUT …/connections/{id}/mappings/{category}` | `units::test_each_transform_does_one_thing_exactly`, `units::test_a_transform_doesnt_guess`, `units::test_their_words_are_translated_only_when_the_mapping_lists_them`, `units::test_a_path_only_reads`, `units::test_xml_is_read_as_a_mapping_sees_it` | — |
| R-9.3 | Mappings configured through the API | Fully implemented and verified | `mappings.py`; `Mapping` (drafts, publication by a second person) | `GET`/`PUT …/connections/{id}/mappings/{category}`, `…/preview`, `…/publication` | `flow::test_a_mapping_is_tried_then_published_by_somebody_else` | — |
| R-9.4 | No arbitrary executable expressions | Fully implemented and verified | Paths only read; transforms come from a fixed list | — | `flow::test_a_mapping_is_configuration_and_nothing_that_runs`, `units::test_what_looks_like_code_in_a_path_is_only_a_name`, `units::test_anything_else_isnt_a_path` | — |
| R-9.5 | Decimal precision for money, never floating point | Fully implemented and verified | `categories.decimal_of` reads a JSON number by its text; values are kept as exact decimal text; extra places are refused unless `round: half_up` | — | `units::test_each_transform_does_one_thing_exactly` | The LOS's existing calculations, unchanged and shared with Node, take numbers as Settings always gave them |
| R-9.6 | Real FLEXCUBE and LMS mappings from approved specifications; nothing invented | Blocked by external dependency | None built | — | No vendor mapping exists in the code or the tests | I-1: the specification, a test environment and credentials ([PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md)) |

## §10 Ownership and local overrides

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-10.1 | Record- or field-level ownership policies | Fully implemented and verified | `Source.ownership` per category; `Source.overridable_fields` per field; `Override` per record and field | `PUT …/sources/{category}/policy` | `hard::test_an_override_replaces_only_the_fields_the_policy_names` | — |
| R-10.2 | Internal ownership | Fully implemented and verified | A category with no connection | `PUT …/internal-records/{category}/{key}` | `flow::test_a_new_deployment_is_its_own_source_…`, `flow::test_values_kept_here_for_a_category_no_setting_holds` | — |
| R-10.3 | External read-only | Fully implemented and verified | `external_read_only`; Settings refuses with 400 `externally_owned`, approved on 18 December 2026 | `PUT /api/v1/settings/{key}` | `flow::test_settings_can_no_longer_change_what_the_lms_owns`, `hard::test_settings_refuses_only_what_another_system_is_the_source_of` | — |
| R-10.4 | Local override of specifically permitted fields | Fully implemented and verified | `local_override` with `overridableFields`; a second person; expiry | `POST …/records/{id}/overrides`, `GET …/overrides`, `POST …/overrides/{id}/withdrawal` | `flow::test_an_override_of_ours_needs_the_policy_and_a_second_person`, `hard::test_an_override_replaces_only_the_fields_the_policy_names`, `res::test_an_override_ends_when_it_expires` | — |
| R-10.5 | Approval required; automatic activation where governance permits | Fully implemented and verified | `Source.activation` (`approval_required`, `automatic`); choosing `automatic` is itself approved by a second person | `GET …/versions`, `POST …/versions/decisions` | `flow::test_products_come_from_the_lms_…`, `hard::test_automatic_activation_is_itself_a_change_somebody_else_approves` | Which categories, if any, may be automatic: B-2 |
| R-10.6 | Separate traceability of external and overridden values | Fully implemented and verified | `Override.value` and `.external_value`; provenance per field | `GET /api/v1/products/{id}/configuration`, `GET …/products/{id}` | `flow::test_an_override_of_ours_…` | — |
| R-10.7 | Configurable conflict resolution; a sync never silently overwrites an approved override | Fully implemented and verified | `Source.conflicts` (`manual`, `external_wins`, `local_wins`); `Conflict` | `GET …/conflicts`, `POST …/conflicts/{id}/resolution` | `flow::test_an_override_of_ours_needs_the_policy_and_a_second_person` (the conflict, and its resolution by a second person) | — |
| R-10.8 | The authoritative source of each value is clear | Fully implemented and verified | Provenance from `effective.Configuration` | as R-10.6 | `scen::test_d_…` | — |
| R-10.9 | No unauthorised change to externally owned financial configuration | Fully implemented and verified | The Settings refusal; permissions; a second person | as R-10.3 | as R-10.3; `sec::test_every_endpoint_turns_away_whoever_may_not_use_it` | — |

## §11 Versioning and historical protection

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-11.1 | Product and configuration versions | Fully implemented and verified | `RecordVersion` (numbered, decided once) | `GET …/versions`, `GET …/records/{id}` | `flow::test_the_history_of_a_product_and_of_its_synchronisations`, `int::test_a_version_decided_once_cant_be_decided_again` | — |
| R-11.2 | External changes never alter existing applications or approved or disbursed loans; a rate going from 18 % to 22 % makes a new version | Fully implemented and verified | `snapshots.py`; `Snapshot`, `ApplicationConfiguration` | — | `scen::test_g_a_change_at_the_source_leaves_agreed_terms_alone` (rate, amount, tenure and fee), `int::test_a_case_filed_while_the_source_changes_keeps_what_it_was_checked_against` | — |
| R-11.3 | A snapshot per application: rate, method, amount, tenure, fees, repayment rules, collateral requirements, T&C, other policies | Fully implemented and verified | `Snapshot.content` (every category in force, with provenance) | `GET /api/v1/applications/{id}/configuration` | [SNAPSHOTS.md](SNAPSHOTS.md); `flow::test_a_change_of_source_pins_every_case_already_filed` | — |
| R-11.4 | Explicit policies for draft, submitted, approved and disbursed | Awaiting business decision | Built: `Governance.applications.submitted` (`keep` or `follow_until_approval`) and `internalConfiguration`. A draft follows today's configuration; an approved case and everything after it always keeps its own | `PUT …/governance` | [SNAPSHOTS.md](SNAPSHOTS.md) | Which setting to use: B-4. The default, `keep`, is the safe one |
| R-11.5 | Agreed terms change only by an authorised amendment or restructuring | Fully implemented and verified | Amendments by a second person; restructuring rules are recorded only | `POST /api/v1/applications/{id}/configuration/amendments` | `flow::test_a_change_of_source_pins_every_case_already_filed`, `sec::test_one_person_cant_approve_what_they_set_in_motion` | Restructuring as a calculation: B-6 |
| R-11.6 | Discontinued products retired without breaking history; nothing deleted while referenced | Fully implemented and verified | `PROTECT` foreign keys; triggers `los_configuration_fixed` and `los_added_only`; no delete endpoint | — | `flow::test_what_the_lms_stops_offering_…`, `int::test_the_database_never_changes_what_was_decided`, `hard::test_what_was_decided_cant_be_changed_through_the_orm_either`, `hard::test_taking_the_tables_out_is_refused_while_it_would_change_what_is_in_use` | A table owner or superuser can bypass the triggers (I-12) |

## §12 Source switching

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-12.1 | The LOS to core banking, core banking to an LMS, an LMS to the LOS, and back | Fully implemented and verified | `sources.py` | as R-3.1; `POST …/sources/{category}/rollback` | `scen::test_b_and_c_…[core_banking]`, `flow::test_products_come_from_the_lms_…`, `scen::test_from_an_lms_to_a_core_banking_system_and_back`, `scen::test_from_core_banking_back_to_the_los_one_category_at_a_time`; every pair in [SNAPSHOTS.md](SNAPSHOTS.md) | Not with FLEXCUBE (I-1) |
| R-12.2 | Assessment, connection and mapping validation, initial sync, matching, duplicate prevention, conflicts, approval, controlled activation, history, rollback | Fully implemented and verified | `sources.assess` and its blocking checks; `changes.py` | `POST …/sources/assessment`, `…/sources/changes`, `…/changes/{id}/decision`, `…/sources/{category}/rollback` | The 11-step lifecycle in [SNAPSHOTS.md](SNAPSHOTS.md), each step with its test | — |
| R-12.3 | No activation before every mandatory requirement is met | Fully implemented and verified | Checks at proposal, and again inside the approval (D-17) | — | `scen::test_a_switch_that_cant_go_through_leaves_the_source_in_force`, `sec::test_a_live_los_takes_its_configuration_only_from_a_live_system` | — |
| R-12.4 | Switching never changes loan contracts or history | Fully implemented and verified | Every case not yet pinned is pinned in the switch's transaction | — | `flow::test_a_change_of_source_pins_every_case_already_filed`, `scen::test_a_switch_is_all_or_nothing` | — |

## §13 Failure and resilience

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-13.1 | Use the last approved configuration, within a maximum staleness | Fully implemented and verified | `maxAgeMinutes`, `whenUnavailable` | `PUT …/sources/{category}/policy` | `res::test_applicants_are_served_from_what_is_kept_here_while_the_lms_is_down`, `flow::test_what_is_too_old_to_rely_on_isnt_used_unless_the_policy_says_to_use_ours` | The age for each category: B-2 |
| R-13.2 | Circuit breaker, timeouts, automatic retry | Fully implemented and verified | `providers/http.py` | — | `res::test_a_connection_failing_again_and_again_is_left_alone_for_a_while`, `res::test_an_answer_that_takes_too_long_is_given_up_on_and_tried_later`, `res::test_an_error_of_theirs_is_tried_again_later_each_time_after_longer` | — |
| R-13.3 | Notifications and health monitoring | Fully implemented and verified | `health.py`, `staff.notify` | `GET …/health` | `res::test_what_is_too_old_stops_people_are_told_once_and_it_comes_back_when_confirmed`, `int::test_people_are_told_once_what_needs_them` | — |
| R-13.4 | Suspension of affected products; controlled restriction of new applications | Fully implemented and verified | `whenUnavailable: suspend`; a product that can't be used is listed `enabled: false` | `POST …/sources/{category}/suspension`, `POST …/records/{id}/suspension` | `scen::test_f_while_the_lms_is_down_nothing_is_used_beyond_what_policy_allows` | — |
| R-13.5 | Recovery once the system is back | Fully implemented and verified | `confirmed_at` moves on a run that confirms | — | `res::test_what_is_too_old_stops_…_and_it_comes_back_when_confirmed` | — |
| R-13.6 | No silent fallback to internal products; nothing stale beyond its validity | Fully implemented and verified | D-5 | — | `flow::test_what_is_too_old_to_rely_on_…`, `flow::test_a_product_without_a_price_of_its_own_isnt_offered` | — |
| R-13.7 | Existing applications stay usable while the provider is down | Fully implemented and verified | Snapshots | — | `scen::test_f_…` | — |

## §14 Configuration and transactions kept apart

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-14.1 | A clear separation | Fully implemented and verified | `providers/transactions.py` stands apart; no configuration code imports it | — | `hard::test_nothing_financial_can_be_reached_or_switched_on` | — |
| R-14.2 | An architecture that accommodates the 14 transactional capabilities | Implemented but partially verified | The contract a transactional adapter would implement (`submit`, `outcome`, `recorded`) and the instruction it would take | — | Only its refusal is tested | Each capability needs D-14's five items (B-9) |
| R-14.3 | No financial transaction without specification, authorisation, idempotency, reconciliation and verification | Fully implemented and verified | `transactions.execute` refuses every operation | — | `hard::test_nothing_financial_can_be_reached_or_switched_on` | — |
| R-14.4 | Configuration sync never triggers a transaction | Fully implemented and verified | Adapters only read (`base.only_reads`) | — | `sec::test_configuration_is_only_ever_read`, `hard::test_a_mapping_cant_send_anything_but_a_reading` | — |

## §15 Architecture and code quality

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-15.1 | Views, serializers, models, services, selectors, adapters, mapping, sync, validation, permissions, tasks, exceptions, audit and tests kept apart; views lightweight; services independent of views | Fully implemented and verified | `routes.py`, `serializers.py`, `models.py`, the services, `selectors.py`, `providers/`, `mapping.py`, `sync.py`, `categories.py`, `governance.py`, `tasks.py`, `core.http.fail`, `core.audit` | — | [ARCHITECTURE.md](ARCHITECTURE.md); no service imports `routes` | — |
| R-15.2 | No duplicated logic; provider code isolated; policies configurable | Fully implemented and verified | as R-2.3 and R-5.3 | — | [CONSUMERS.md](CONSUMERS.md) | — |
| R-15.3 | Deterministic financial calculations | Fully implemented and verified | Decimals in mapping; existing calculations unchanged | — | `units::test_each_transform_does_one_thing_exactly`; the parity suite | — |
| R-15.4 | ORM where practical; raw SQL justified, parameterised, isolated and tested | Fully implemented and verified | Raw SQL only for locks, advisory locks, the pin insert and counts, all with parameters; `selectors.py` reuses the existing visibility scope | — | ruff and bandit ([SECURITY.md §6](SECURITY.md#6-the-audits-list-of-attacks)); the integrity tests run each statement | — |
| R-15.5 | No circular imports; no unnecessary dependencies | Fully implemented and verified | — | — | `manage.py check`; a clean install; no new package ([DEPENDENCIES.md](DEPENDENCIES.md)) | — |
| R-15.6 | Optimised queries; no N+1; indexes and constraints | Implemented but partially verified | Unique and check constraints on every table, and an index for each query the services make. Reading the configuration takes the same queries for any number of products | — | `hard::test_reading_the_configuration_takes_the_same_queries_for_any_number_of_products`; [PERFORMANCE.md](PERFORMANCE.md) | Python time grows with the catalogue (I-6) |
| R-15.7 | Background work in Celery and Redis | Implemented but partially verified | as R-8.2 | — | as R-8.2 | as R-8.2 |
| R-15.8 | Safe, backward-compatible migrations | Fully implemented and verified | `integrations/migrations/0001` and `0002`: new tables and one nullable column. Reversal is refused while it would change what is in use | — | `tests/test_db_schema.py`, `hard::test_taking_the_tables_out_is_refused_while_it_would_change_what_is_in_use`; forward, back and forward again on an isolated stack | — |
| R-15.9 | No over-engineering, no microservices | Fully implemented and verified | One Django app, in the existing web process, worker and beat | — | — | — |

## §16 Security and governance

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-16.1 | Role-based access, granular permissions | Fully implemented and verified | `governance.py`: `integrations.view`, `.manage`, `.sync`, `.approve`; `Governance.access` | `GET`/`PUT …/governance` | `sec::test_every_endpoint_turns_away_whoever_may_not_use_it` (all 45 operations), `sec::test_access_is_granted_by_one_person_and_approved_by_another` | Who holds what: B-3 |
| R-16.2 | Maker-checker and separation of duties | Fully implemented and verified | `changes.decide`, `versions.decide`, the connection's `editors` | `…/changes/{id}/decision`, `…/versions/decisions` | The 10 points in [SECURITY.md §5](SECURITY.md#5-maker-checker) | — |
| R-16.3 | Secure credentials, encryption, masking | Fully implemented and verified | as R-6.4 and R-6.5 | — | as R-6.4 and R-6.5 | B-7 |
| R-16.4 | TLS certificate verification | Fully implemented and verified | The platform's trust store, or the CA certificate given for the connection; host names checked; TLS 1.2 or later | — | `hard::test_a_server_is_trusted_only_as_far_as_its_connection_says_and_ours_is_presented` (an unknown authority and a certificate for another address are refused), `hard::test_certificates_are_checked_as_strictly_as_the_platform_does` | No pinning (I-15) |
| R-16.5 | SSRF protection | Fully implemented and verified | `providers/http.py` `check_address`, `allowed_address`, `Pinned` | — | The SSRF rows of [SECURITY.md §6](SECURITY.md#6-the-audits-list-of-attacks), including `hard::test_a_name_is_looked_up_once_and_the_connection_goes_where_it_was_checked` | An independent penetration test (I-2) |
| R-16.6 | External response validation; request size limits | Fully implemented and verified | `maxResponseKb`, `maxPages`, `maxRecords`; strict JSON; XML without DTD; strict serializers | — | `sec::test_an_answer_that_cant_be_trusted_changes_nothing`, `hard::test_xml_nested_too_deeply_or_too_large_is_refused`, `sec::test_what_is_sent_is_checked_and_nothing_unknown_is_ignored`, `hard::test_every_operation_that_takes_input_refuses_what_it_doesnt_accept_and_changes_nothing` (all 23 that take a body) | — |
| R-16.7 | Rate limiting | Partially implemented | Outbound: `requestsPerMinute` per connection, and one open run per category. Inbound: no limit on these endpoints | — | `res::test_within_one_attempt_a_connection_asks_again_after_a_pause` | A per-user limit on test, preview and sync (I-16) |
| R-16.8 | Replay protection where applicable | Fully implemented and verified | Request keys on syncs; a change or version is decided once; a proposal whose subject moved is `stale` | — | `int::test_a_request_key_gives_back_the_run_it_made_and_nothing_else`, `int::test_a_version_decided_once_cant_be_decided_again`, `hard::test_only_the_version_that_was_reviewed_can_be_approved` | — |
| R-16.9 | Secure exception handling; transaction integrity | Fully implemented and verified | Provider errors in our own words; `transaction.atomic` | — | `sec::test_credentials_go_in_and_never_come_out` (an error that repeats the secret), `scen::test_a_switch_is_all_or_nothing` | — |
| R-16.10 | Audit of connections, source changes, imports, modifications, overrides, approvals, sync failures, activation and deactivation, and credential changes (names only) | Fully implemented and verified | `core.audit.record_audit` from every service | — | `sec::test_significant_steps_are_in_the_audit_trail` | — |
| R-16.11 | Audit records keep the user, time, previous and new value, approval status and reason | Implemented but partially verified | `audit_log` (actor, time, action, entity, and `detail` with `before` and `after` where a value changes); `Change` keeps `before`, `after`, status, decider and reason | `GET …/changes/{id}` | The audit test checks that each action is recorded, not each field of it | A field-by-field assertion for each action |

## §17 Observability and administration

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-17.1 | APIs to manage connections, test them, manage providers, sources and mappings, start syncs, see their history and errors, see imported records, conflicts and pending changes, approve or reject, manage overrides, see health and freshness, and see product version history | Fully implemented and verified | `routes.py`: 42 operations under `/api/v1/integrations` | All of them, in `contract/openapi.integrations.yaml` | `sec::test_every_endpoint_turns_away_whoever_may_not_use_it`; the flow and scenario tests use each | No pages (B-8) |
| R-17.2 | Structured logs and operational metrics | Implemented but partially verified | The `los.integrations` logger writes one JSON line per request to another system (connection, method, outcome, duration, request id). The health report's `work` gives runs in the last day by status, their average length, and the versions, changes, conflicts, unmatched and invalid records waiting | `GET …/health` | `sec::test_credentials_go_in_and_never_come_out` reads the logs for secrets | No metrics exporter: the LOS has none to plug into |
| R-17.3 | No credentials or sensitive answers in monitoring | Fully implemented and verified | `health.py` gives statuses, times and counts | `GET …/health` | `sec::test_credentials_go_in_and_never_come_out` | — |

## §18 API preservation

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-18.1 | An inventory, and the OpenAPI schema, before any change | Fully implemented and verified | `contract/baseline-2026-12-17.json` (207 operations, fingerprinted) | — | [ASSESSMENT.md](ASSESSMENT.md) | — |
| R-18.2 | URLs, methods, requests, answers, status codes, authentication, authorisation, pagination, filtering, versioning, behaviour and clients preserved | Fully implemented and verified | — | The 207 | `pres::test_every_operation_there_was_is_still_there`, `pres::test_no_operation_there_was_has_changed`; an independent schema comparison with `693c580`; the parity suite; the whole suite | [API-PRESERVATION.md](API-PRESERVATION.md) |
| R-18.3 | Nothing removed, renamed or broken without approval | Fully implemented and verified | One change, approved on 18 December 2026: `PUT /settings/{key}` answers 400 `externally_owned` | `PUT /api/v1/settings/{key}` | `pres::test_only_what_the_owner_approved_has_a_new_fingerprint` | — |
| R-18.4 | New functions as additive APIs; Swagger updated | Fully implemented and verified | `contract/openapi.integrations.yaml` | The 45 added | `pres::test_what_was_added_is_only_what_was_reviewed`; `spectacular --validate --fail-on-warn`; every answer checked against its schema, for all 45 ([API-PRESERVATION.md §6](API-PRESERVATION.md#6-the-45-new-operations-one-by-one)), with `hard::test_what_only_the_permission_test_reached_answers_as_documented` | — |
| R-18.5 | Contract regression tests; the schemas compared | Fully implemented and verified | `tests/test_api_preserved.py` | — | `pres::test_a_change_would_be_noticed`; [API-PRESERVATION.md](API-PRESERVATION.md) | — |

## §19 Testing

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-19.1 | Functional: internal, LMS, core banking, hybrid, several connections, retrieval, persistence, mapping, activation, versioning, overrides, approvals, switching | Fully implemented and verified | — | — | `flow`, `scen` ([SCENARIOS.md](SCENARIOS.md)) | The breadth of hybrid (I-17) |
| R-19.2 | Security: unauthorised management, escalation, credential exposure, SSRF, malformed answers, injection, unauthorised changes, maker-checker bypass, audit integrity | Fully implemented and verified | — | — | `sec`, `hard`; injection by `sec::test_their_text_is_kept_as_text` and `units::test_what_looks_like_code_in_a_path_is_only_a_name` | Not a penetration test (I-2) |
| R-19.3 | Concurrency: simultaneous syncs, duplicates, concurrent updates, races, rollback, interruption, worker termination, repeated delivery, idempotency | Fully implemented and verified | — | — | `int`, `hard` ([INTEGRITY.md](INTEGRITY.md)) | On one machine (I-18, I-19) |
| R-19.4 | Resilience: unavailability, timeouts, invalid authentication, partial answers, expiry, failed syncs, recovery, invalid mappings, unexpected structures | Fully implemented and verified | — | — | `res`, `units`, `sec::test_an_answer_that_cant_be_trusted_changes_nothing` | — |
| R-19.5 | Regression: contracts, applications, workflows, approvals, calculations, products, buyouts and consolidation, settings | Fully implemented and verified | — | — | The whole suite, and the parity suite against Node's recorded answers ([READINESS.md §2](READINESS.md#2-what-was-verified)) | — |
| R-19.6 | Real PostgreSQL and Redis; mocked providers where real ones aren't available | Fully implemented and verified | Isolated Docker stacks; stand-in HTTP and HTTPS servers | — | `tests/integration_case.py` | — |
| R-19.7 | Not production-verified because mocked tests pass | Fully implemented and verified | — | — | [READINESS.md](READINESS.md) says so throughout | — |

## §20 Phases

| ID | Requirement | Status | Code and tables | Endpoints | Tests and evidence | Issues and remediation |
|---|---|---|---|---|---|---|
| R-20.1 | Each phase documented and tested, with real results, defects fixed and dependencies identified | Fully implemented and verified | — | — | This folder. Defects found and fixed: [SECURITY.md §3](SECURITY.md#3-problems-found-and-fixed-during-this-work), [INTEGRITY.md §5](INTEGRITY.md#5-problems-found-and-fixed-during-this-work), [ISSUES.md §5](ISSUES.md#5-closed-during-the-audit) | — |
| R-20.2 | Unblocked work carried on; what is blocked identified | Fully implemented and verified | — | — | [ISSUES.md](ISSUES.md), [DECISIONS.md §2](DECISIONS.md#2-decisions-for-the-institution) | — |

## §21 Deliverables

| ID | Deliverable | Status | Where |
|---|---|---|---|
| R-21.1 | Existing system assessment | Fully implemented and verified | [ASSESSMENT.md](ASSESSMENT.md) |
| R-21.2 | Gap analysis | Fully implemented and verified | [ASSESSMENT.md](ASSESSMENT.md) |
| R-21.3 | Architecture | Fully implemented and verified | [ARCHITECTURE.md](ARCHITECTURE.md) |
| R-21.4 | Database design and ERD | Fully implemented and verified | [ARCHITECTURE.md](ARCHITECTURE.md) |
| R-21.5 | Sequence diagrams | Fully implemented and verified | [ARCHITECTURE.md](ARCHITECTURE.md) |
| R-21.6 | The backend | Fully implemented and verified, except where this matrix says otherwise | `backend/integrations/` and the files in [MANIFEST.md](MANIFEST.md) |
| R-21.7 | Migrations | Fully implemented and verified | `integrations/migrations/` |
| R-21.8 | API documentation | Fully implemented and verified | `contract/openapi.integrations.yaml`; Swagger at `/api/docs` |
| R-21.9 | API preservation report | Fully implemented and verified | [API-PRESERVATION.md](API-PRESERVATION.md) |
| R-21.10 | Automated tests | Fully implemented and verified | `tests/test_integrations_*.py`, `tests/test_api_preserved.py`, `tests/integration_case.py` |
| R-21.11 | Security assessment | Fully implemented and verified | [SECURITY.md](SECURITY.md) |
| R-21.12 | Concurrency and integrity assessment | Fully implemented and verified | [INTEGRITY.md](INTEGRITY.md) |
| R-21.13 | Provider onboarding guide | Fully implemented and verified | [PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md) |
| R-21.14 | Administrator guide | Fully implemented and verified | [ADMIN-GUIDE.md](ADMIN-GUIDE.md) |
| R-21.15 | Deployment and operations guide | Fully implemented and verified | [OPERATIONS.md](OPERATIONS.md), [CUTOVER.md](CUTOVER.md) |
| R-21.16 | Dependencies and decisions register | Fully implemented and verified | [DECISIONS.md](DECISIONS.md), [DEPENDENCIES.md](DEPENDENCIES.md), [ISSUES.md](ISSUES.md) |
| R-21.17 | Readiness report | Fully implemented and verified | [READINESS.md](READINESS.md) |

## §22 Definition of done

| ID | Criterion | Status | Evidence, and what is left |
|---|---|---|---|
| R-22.1 | The LOS works on its own configuration | Fully implemented and verified | R-4.1 |
| R-22.2 | It can take configuration from providers implementing the agreed contracts | Implemented but partially verified | Shown with stand-ins. No contract has been agreed with a real provider (I-1) |
| R-22.3 | Categories can use different sources | Fully implemented and verified | R-4.4 |
| R-22.4 | Retrieved configuration is kept here securely | Fully implemented and verified | R-7.1, R-6.4 |
| R-22.5 | Synchronisation is reliable, transactional and idempotent | Fully implemented and verified | §8; on one machine (I-18) |
| R-22.6 | Product changes don't corrupt historical records | Fully implemented and verified | §11 |
| R-22.7 | Overrides and ownership are governed | Fully implemented and verified | §10 |
| R-22.8 | Credentials are protected | Fully implemented and verified | R-6.4, R-6.5 |
| R-22.9 | Failures are handled safely | Fully implemented and verified | §13 |
| R-22.10 | Existing contracts are preserved | Fully implemented and verified | §18 |
| R-22.11 | All required automated tests pass | Fully implemented and verified | [READINESS.md §2](READINESS.md#2-what-was-verified) |
| R-22.12 | No unresolved critical or high-severity defect | Fully implemented and verified, for the code | No known defect in the code. The high-severity items still open are outside it: I-1 to I-5, and I-13 during the cut-over |
| R-22.13 | Everything new is documented | Fully implemented and verified | This folder and the contract |
| R-22.14 | Provider verification and external dependencies reported accurately | Fully implemented and verified | [READINESS.md](READINESS.md), [ISSUES.md](ISSUES.md) |
| — | No placeholders, incomplete methods, hard-coded rules or simulated production success | Fully implemented and verified | The only code that refuses is `transactions.execute`, deliberately (D-14). No success is simulated outside the tests |
| — | No claim of production readiness while verification, review, UAT or approvals are outstanding | Fully implemented and verified | [READINESS.md](READINESS.md): not production-ready |
