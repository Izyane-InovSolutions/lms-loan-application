# Concurrency and data integrity

What stays true when two things happen at once, when a message is delivered twice, when a worker dies, and when somebody edits the database directly. For each guarantee, this says what enforces it and which test shows it. Tests named here are in `tests/test_integrations_integrity.py` unless another file is given. Those marked *race* commit on real connections of their own, as separate requests or workers would.

## 1. Synchronisations

| Guarantee | Enforced by | Test |
|---|---|---|
| At most one open run (queued, running or retrying) for each connection and category | Partial unique index `integration_sync_runs_open_key`. The loser gets 409 `sync_in_progress` with the open run's id | `test_one_synchronisation_at_a_time_for_each_category`; *race* `test_asked_for_at_the_same_moment_one_synchronisation_is_queued[several people]` |
| A request key makes one run, however often it is sent, and is never reused for another | Unique index `integration_sync_runs_request_key`, and the key is looked up again whenever an insert is refused (`sync.made_for`). Another category, kind or record with the same key is 409 `request_key_reused` | `test_a_request_key_gives_back_the_run_it_made_and_nothing_else`; *race* `…[the same request again]` |
| A run is carried out once, however often its message is delivered | Claiming is one `UPDATE … WHERE status = 'queued' OR (status = 'retrying' AND due)` that gives the run a new lease. A second delivery finds nothing to claim | `test_a_run_delivered_twice_is_carried_out_once`; *race* `test_two_workers_given_one_run_carry_it_out_once` |
| A worker that lost its run writes nothing | Every heartbeat updates only `WHERE lease = mine`. The writing transaction locks the run `WHERE lease = mine AND status = 'running'` first. Either failing raises `LeaseLost` | `test_a_worker_that_lost_its_run_writes_nothing` (while it retrieves, and before it writes) |
| A cancelled run writes nothing | Cancelling clears the lease, so the same checks stop it | `test_a_cancelled_run_writes_nothing` |
| One writer at a time for each category of each connection | `pg_advisory_xact_lock` on the connection and category (`sync.hold`), taken by every run's write and by a source change | Both race tests above |
| All or nothing | Everything a run changes is written in one transaction, after everything was retrieved. A failure before it changes only the run's status and the state's failure count | `test_an_error_of_theirs_is_tried_again_later_each_time_after_longer` (resilience) |
| A run doesn't write with a mapping or connection that changed while it was retrieving | Inside the transaction, the mapping must still be active and the connection still active at the same `config_version`. If not, the run is tried again | `test_a_connection_changed_while_a_run_was_retrieving_is_tried_again` |
| A source that suddenly sends nothing, or much less, changes nothing | An empty full list is refused while records are offered. More than `maxLossShare` % (20 by default) leaving at once is refused. Either can be accepted by somebody with `integrations.approve` (`acceptLosses`) | `test_too_many_products_leaving_at_once_need_somebody_to_say_so`, `test_an_empty_list_can_be_accepted_by_somebody_who_may_approve`; `test_integrations_flow.py::test_what_the_lms_stops_offering_…` |
| Missing is not discontinued | A record absent from a complete list is `missing`, and goes on being offered until `missingAfter` complete lists in a row (if the policy sets it). Only a record the source marks as closed is discontinued at once | `test_integrations_flow.py::test_what_the_lms_stops_offering_…`, `…::test_a_product_missing_from_so_many_complete_lists_is_gone` |
| An incomplete list changes nothing | A list shorter than the total it states, or with a page that repeats, fails the run | `tests/test_integrations_resilience.py::test_an_answer_with_part_of_the_list_changes_nothing`; security `test_an_answer_that_cant_be_trusted_changes_nothing` |
| An approval and a new version at the same moment don't mix | Both lock the record rows (ordered by id). If the approval goes first, the run files the next version as pending. If the run goes first, it replaces the pending version and the approval gets 409 `stale` | *race* `test_a_decision_and_a_synchronisation_at_the_same_moment` |
| A version is decided once | Decisions lock the versions and accept only `pending` ones | `test_a_version_decided_once_cant_be_decided_again`, `test_integrations_hardening.py::test_what_was_rejected_cant_be_approved_afterwards` |
| Requests with different keys at the same moment make one run | The open-run index, whatever the keys; every other request gets 409 `sync_in_progress` | *race* `test_integrations_hardening.py::test_requests_with_different_keys_at_the_same_moment_make_one_run[full]`, `[incremental]` |
| A failure halfway through writing leaves nothing, and the retry writes it once | The run's writes are one transaction; the retry starts from what is committed | `test_integrations_hardening.py::test_the_database_failing_halfway_through_writing_leaves_nothing_and_the_retry_writes_it_once` |
| Redis going away stops a run and nothing else | The run is retried later; what applicants are offered is read from the database alone | `test_integrations_hardening.py::test_redis_going_away_stops_a_run_and_nothing_else` |
| Mappings saved at the same moment leave one draft | Each save withdraws the draft it finds; one that meets another's new draft loses to the index `integration_mappings_draft_key` and gets 409 `stale` | *race* `test_mappings_saved_at_the_same_moment_leave_one_draft` |
| A mapping published while a run retrieves isn't used half-way | The run checks the mapping again inside its transaction and is tried again | `test_integrations_hardening.py::test_a_mapping_published_while_a_run_was_retrieving_is_tried_again` |

## 2. Configuration and applications

| Guarantee | Enforced by | Test |
|---|---|---|
| A case keeps what it was checked against when it was filed | Submission reads the configuration once, and keeps exactly that, in the same transaction as the application | `test_integrations_flow.py::test_products_come_from_the_lms_once_the_switch_is_approved` |
| A case filed while a source changes is never given a mixture | The snapshot takes `ROW EXCLUSIVE` on `application_configurations`, and the switch's pinning takes `SHARE ROW EXCLUSIVE`, so each waits for the other's transaction. If the case goes first, the switch pins it to what was in force before. If the switch goes first, the case keeps what it read and is pinned at once | *race* `test_a_case_filed_while_the_source_changes_keeps_what_it_was_checked_against` (both orders) |
| Every case not yet pinned is pinned in the switch's own transaction | `snapshots.pin_existing`, one insert for each product in use | `test_integrations_flow.py::test_a_change_of_source_pins_every_case_already_filed` |
| What the other system says later doesn't change an approved or pinned case | The case is worked from its snapshot. Only an approved amendment adds a newer one | `test_integrations_flow.py::test_products_come_from_the_lms_…` |
| A synchronisation during a switch never puts in force what nobody approved | The run's write and the switch's approval take the same lock (`sync.hold`). If the switch goes first, it is applied and the run's version waits for approval. If the run goes first, the switch's checks, run again inside its approval, find a version waiting and refuse with 409 `not_ready`; the proposal stays pending and goes through once the version is decided | *race* `test_a_synchronisation_while_the_source_changes_never_puts_in_force_what_nobody_approved` (both orders) |
| A case filed while a run activates a new rate keeps the rate it was checked against | The case reads the configuration once (`OneReading`, `today`) and keeps exactly that. With `automatic` activation the run puts the new rate in force as it commits; the case being filed keeps the old one whichever commits first, and the next case gets the new one | *race* `test_a_case_filed_while_a_synchronisation_activates_a_new_rate_keeps_the_rate_it_was_checked_against` (both orders); `test_integrations_hardening.py::test_a_version_approved_meanwhile_isnt_seen_by_an_operation_under_way` |
| Two switches can't overlap | `pg_advisory_xact_lock` on all sources, and at most one pending change for each kind and subject (`integration_changes_pending_key`). A proposal that overlaps a pending one is 409 `change_pending` | `test_integrations_flow.py` |
| A decision applies what was proposed, or nothing | Every blocking check runs again inside the decision's transaction, after its locks. A proposal whose subject moved since is 409 `stale` and stays pending until it is rejected or withdrawn | `test_integrations_flow.py::test_a_mapping_is_tried_then_published_by_somebody_else` |
| Settings is never written by the integrations | The configuration in force is computed at read time (`effective.py`) | `test_integrations_flow.py::test_a_new_deployment_is_its_own_source_and_offers_what_settings_say` |

## 3. What the database itself refuses

These hold for anybody who connects, including Node, scripts and somebody at a database prompt.

| Table | Refused | Trigger or constraint |
|---|---|---|
| `configuration_record_versions` | Any change of values, checksum, dates or record. Any change at all once decided. Any delete | `los_configuration_fixed` |
| `integration_changes` | The same: a decided change is final | `los_configuration_fixed` |
| `integration_mappings` | Any change but its status, and any delete | `los_configuration_fixed` |
| `configuration_snapshots` | Any change. A delete while an application keeps it | `los_configuration_fixed`; foreign key from `application_configurations` |
| `application_configurations` | Any change, and any delete while its application exists | `los_added_only` |
| All | A second pending version for a record, a second draft or active mapping, a second active override of a field, a second open conflict of a kind, values outside their lists | Partial unique indexes and check constraints ([ARCHITECTURE.md §3](ARCHITECTURE.md#3-tables)) |

Test: `test_the_database_never_changes_what_was_decided`.

## 4. The schedule

- **Once a minute, and harmless twice.** Celery beat sends `los.integrations.tick` every `LOS_INTEGRATIONS_SECONDS` (60). A Redis `SET NX` with a 50-second expiry makes a second tick in the same minute do nothing.
- **A worker that stops.** A run whose heartbeat is older than 15 minutes (`sync.LEASE`, longer than any task may run) is marked `retrying` with `interrupted`, or `failed` after its fifth attempt. Nothing it retrieved was written (`test_integrations_resilience.py::test_a_run_whose_worker_stopped_is_started_again`).
- **A lost message.** A run still queued after five minutes, or due to be tried again, is sent again. Claiming makes a duplicate harmless.
- **Due categories.** A scheduled category is retrieved when `syncEveryMinutes` has passed since the last attempt and no run of it is open. The run is incremental if a full one with the same mapping succeeded within `fullEveryHours`, and full otherwise. An incremental run asks for changes since five minutes before the last success, so that clocks that differ lose nothing (`…::test_the_schedule_starts_what_is_due_and_nothing_twice`).
- **Expiry.** An override past its expiry ends at the next tick, and their value applies again (`…::test_an_override_ends_when_it_expires`).
- **Notices.** Approvers are told about new versions, and managers about failures and stale records, after the transaction commits. A repeated failure or a stale category is told once every `notifications.repeatHours` (24) (*race* `test_people_are_told_once_what_needs_them`, `…resilience::test_what_is_too_old_stops_people_are_told_once_…`).

## 5. Problems found and fixed during this work

- **The same request key at the same moment** could be refused with 409 `sync_in_progress` instead of giving back the run it had just made. Of the two unique indexes, the one for open runs could be the one that refused it. Now the key is looked up again whenever an insert is refused.
- **The snapshot trigger** compared nothing, because `TG_ARGV` is NULL for a trigger with no arguments ([SECURITY.md §3](SECURITY.md#3-problems-found-and-fixed-during-this-work)).

## 6. The audit's list

The acceptance audit (§12) asked for adversarial tests of these, on real PostgreSQL and Redis. Each is shown by the test named (in `tests/test_integrations_integrity.py` unless another file is given).

| Asked for | Shown by |
|---|---|
| Simultaneous full synchronisation requests | *race* `test_asked_for_at_the_same_moment_one_synchronisation_is_queued[several people]`; `test_integrations_hardening.py::test_requests_with_different_keys_at_the_same_moment_make_one_run[full]` |
| Simultaneous incremental requests | `test_integrations_hardening.py::test_requests_with_different_keys_at_the_same_moment_make_one_run[incremental]` |
| The same idempotency key repeated | `test_a_request_key_gives_back_the_run_it_made_and_nothing_else`; *race* `…[the same request again]` |
| Different keys at the same moment | `test_integrations_hardening.py::test_requests_with_different_keys_at_the_same_moment_make_one_run` |
| A key reused for a different request | `test_a_request_key_gives_back_the_run_it_made_and_nothing_else` (409 `request_key_reused`) |
| Several workers on the same run and records | *race* `test_two_workers_given_one_run_carry_it_out_once`; `test_a_run_delivered_twice_is_carried_out_once` |
| A worker stopped during a run | `test_integrations_resilience.py::test_a_run_whose_worker_stopped_is_started_again`; `test_a_worker_that_lost_its_run_writes_nothing` |
| The database failing while writing | `test_integrations_hardening.py::test_the_database_failing_halfway_through_writing_leaves_nothing_and_the_retry_writes_it_once` |
| Redis going away | `test_integrations_hardening.py::test_redis_going_away_stops_a_run_and_nothing_else` |
| A retry after a partial failure | The two above; `test_integrations_resilience.py::test_an_error_of_theirs_is_tried_again_later_each_time_after_longer` |
| A synchronisation during a switch | *race* `test_a_synchronisation_while_the_source_changes_never_puts_in_force_what_nobody_approved` |
| A synchronisation during an approval | *race* `test_a_decision_and_a_synchronisation_at_the_same_moment` |
| A synchronisation while an application is filed | *race* `test_a_case_filed_while_a_synchronisation_activates_a_new_rate_keeps_the_rate_it_was_checked_against`; *race* `test_a_case_filed_while_the_source_changes_keeps_what_it_was_checked_against` |
| Concurrent changes to mappings | *race* `test_mappings_saved_at_the_same_moment_leave_one_draft` (one draft afterwards; a save that meets another at the same moment gets 409 `stale`); `test_integrations_hardening.py::test_a_mapping_published_while_a_run_was_retrieving_is_tried_again` |
| Concurrent product updates | `test_a_connection_changed_while_a_run_was_retrieving_is_tried_again`; *race* `test_a_decision_and_a_synchronisation_at_the_same_moment`; `test_integrations_hardening.py::test_only_the_version_that_was_reviewed_can_be_approved` |
| A failed transaction rolled back | `test_integrations_hardening.py::test_the_database_failing_halfway_…`; `test_integrations_scenarios.py::test_a_switch_is_all_or_nothing` |
| Slow streaming answers and an overall deadline | `test_integrations_resilience.py::test_an_answer_that_takes_too_long_is_given_up_on_and_tried_later` (an answer sent a byte at a time) |
| Oversized or incomplete answers | `test_integrations_security.py::test_an_answer_that_cant_be_trusted_changes_nothing`; `test_integrations_resilience.py::test_an_answer_with_part_of_the_list_changes_nothing` |
| A partial run never deactivates valid products | `test_integrations_resilience.py::test_an_answer_with_part_of_the_list_changes_nothing`, `test_too_many_products_leaving_at_once_need_somebody_to_say_so`, `test_integrations_flow.py::test_what_the_lms_stops_offering_stops_at_once_and_what_is_merely_missing_does_not` |

## 7. Limits of what was shown

- The race tests use threads on one machine and one PostgreSQL. They show the locks and indexes are right, not how a cluster of workers behaves under load. *Phase 2 measured load on one machine ([PERFORMANCE.md §6](PERFORMANCE.md#6-phase-2-measured-at-100-1000-and-10000)); a staging cluster is still needed (I-18).*
- In the suite, Redis and the database going away are simulated: the tests make them raise, at the moment that matters, the errors they raise when they go away. *Phase 2 caused the real failures, with real Celery workers and beat, on disposable containers ([RECOVERY.md](RECOVERY.md)). A network partition between workers wasn't caused (I-19).*
- The suite runs the task bodies, as a worker would ([TRACEABILITY.md](TRACEABILITY.md) R-8.2). The Phase 2 drill runs real worker and beat processes.
- `LEASE` (15 minutes) has to stay longer than Celery's `CELERY_TASK_TIME_LIMIT` (12 minutes now). If the time limit is raised, raise the lease too.

## 8. Database roles

Phase 2 §9 asked for the database's permissions to be tried with representative roles for the application, migrations and administration. This deployment's development and test databases have one role, which owns everything (as most do). So the roles were made inside the test's own transaction, on the isolated test database, and are gone when it rolls back. Nothing outlives the test, and no other database was touched. Test: `tests/test_integrations_privileges.py`.

| Role | Granted | What it was shown to do | What it was refused |
|---|---|---|---|
| **Application** (API, worker, beat) | `USAGE` on the schema; `SELECT`, `INSERT`, `UPDATE`, `DELETE` on every table; `USAGE`, `SELECT`, `UPDATE` on sequences. Not superuser; owns nothing | Connect a system, publish a mapping, retrieve, match, approve, switch, and file a case priced from it: the whole flow, as that role. The `databaseRole` check says `ok` | Changing or deleting an approved version, a decided change or a snapshot; deleting a case's configuration (the triggers, `23514`). Disabling a trigger, dropping one, replacing or dropping its function, setting `session_replication_role` to `replica`, emptying a table, dropping a table, adding a column (`42501`: not the owner, or not allowed) |
| **Reader** (reports, support) | `USAGE`; `SELECT` on every table except `integration_connections`, where only `id`, `key`, `name`, `system_type`, `environment` and `status` | Read versions, connections without their secrets, and the audit trail | Reading `secrets` or every column of connections; any change, the audit trail included (`42501`) |
| **Owner** (migrations) | Owns the tables (a superuser here) | Disable `los_configuration_fixed` and change an approved version. Shown inside a savepoint, then undone, and the trigger checked enabled again | Nothing |

**What follows for a deployment.**

- **The application must connect with a role like the first.** Only the owner, or a superuser, can take away what keeps decided rows unchanged ([SECURITY.md §4](SECURITY.md#4-what-the-deployment-must-provide)). Migrations run as the owner, from the deployment's release step.
- **Whether a switch should be refused otherwise** is B-13. Today `databaseRole` is shown and doesn't block.
- **The audit log isn't protected the same way.** The application role can change and remove `audit_log` entries, because retention removes old ones and erasure renames people (`privacy/retention.py`, `privacy/views.py`). The integrations' own decisions are protected; the platform's log isn't (B-16, I-25).
- **A deployment without separate roles** (one role for everything) works, and is told so by `databaseRole`. It doesn't have this protection: an operator could switch off the triggers by mistake or on purpose. That is the case documented here, not hidden.

**Migrations.**

- **Forward and back.** Both integration migrations apply and reverse cleanly on an empty database (`tests/test_db_schema.py`).
- **Reversal is refused** while it would lose a decision: an application's kept configuration, or a category's named override fields (D-23).
- **Nothing destructive in Phase 2.** No migration was added. Every raw SQL statement Phase 2 added is in the tests and the drill (roles, grants, `SET ROLE`, locks). Each has its values as parameters, or names chosen by the test.
