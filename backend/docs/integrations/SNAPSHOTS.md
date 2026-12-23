# Versions, snapshots and switching sources

What a change at another system does and doesn't touch: versions of what it says (§1), the copy each application keeps (§2), and how both resist being changed (§3). Then switching a category from one source to another (§4). This answers the acceptance audit's §7 and §8, and the original specification's §11 and §12. Tests are in `tests/test_integrations_hardening.py` unless another file is named.

## 1. Versions

- What a source says about one product (or collateral type) in one category is a **record**. Each time it says something different, a **version** is added: number, values, checksum, changes from the one before, source version, the run and mapping that brought it, and effective and expiry dates.
- A new version is `pending` until a second person approves it. The exception is a category whose approved policy says `activation: automatic`, and that policy is itself a change another person approves (`test_automatic_activation_is_itself_a_change_somebody_else_approves`).
- Only the version that was reviewed can be approved. If a newer one arrives meanwhile, the older one is `replaced`, and approving it is refused with 409 `stale` (`test_only_the_version_that_was_reviewed_can_be_approved`).
- An approved version is never changed or deleted. A newer approved version takes over, and the older one stays, readable, with who approved it (`test_integrations_scenarios.py::test_g_…`).

## 2. What each application keeps

**What a snapshot holds** (`configuration_snapshots.content`):
- the whole product as offered: rate, basis and method, amounts, tenures, frequencies, fee, eligibility and affordability figures, and collateral requirements;
- the collateral catalogue, with haircuts and LTVs;
- every recorded rule: terms and conditions, penalties, grace periods, insurance and the like;
- the consent text version;
- for every category, where it came from: connection, external id and code, version number and id, approver.

Snapshots are stored once per distinct content (by checksum). An application points at one through `application_configurations` (number, reason, `pinned`, who and when).

| Stage | What applies | Where |
|---|---|---|
| Draft | Today's configuration: nothing is agreed yet | `today()` |
| Submitted | A snapshot is taken **in the same transaction** as the application, from the same reading the checks used. While anything is external it is pinned. While everything is internal the case follows Settings, as Node's do, unless the governance says `internalConfiguration: keep` | `snapshots.capture` |
| Submitted, if the governance says `follow_until_approval` | Today's configuration until approval, then the snapshot it was approved under | `snapshots.at_approval` |
| Approved, offered, accepted, booked | The snapshot kept. Nothing at the source changes it | `configuration_for(application)` |
| Changed on purpose | Before agreement only: an **amendment** to today's configuration, proposed by one person and approved by another with `cases.decide`. It is refused once the amount is approved: agreed terms change only through the workflow's own reapproval, or a new loan | `snapshots.propose_amendment`, `amend` |
| A source switch | Every case not yet pinned is pinned to what was in force before, in the switch's own transaction | `snapshots.pin_existing` |

The specification's 18 % → 22 % example, and the same for fees, tenures, collateral requirements and terms: [SCENARIOS.md, scenario G](SCENARIOS.md#g-a-change-at-the-source).

## 3. What can't change a snapshot or a decided version

| Way in | Why it can't | Test |
|---|---|---|
| The API | No endpoint updates or deletes a snapshot, a version or an application's configuration row. The only write is an amendment, which adds a new row after four-eyes approval | `test_integrations_security.py::test_every_endpoint_turns_away_whoever_may_not_use_it`; the route list in `integrations/routes.py` |
| ORM `update`, `save`, `bulk_update`, `delete` | `los_configuration_fixed` on `configuration_snapshots` and `configuration_record_versions`, and `los_added_only` on `application_configurations`, refuse them at the database | `test_what_was_decided_cant_be_changed_through_the_orm_either` |
| SQL from the application's database role | The same triggers, whoever connects | `test_integrations_integrity.py::test_the_database_never_changes_what_was_decided` |
| Background tasks | Synchronisation and the tick never write to snapshot tables. They write only records, versions, runs and notices, and the same triggers apply to them | `integrations/sync.py`, `tasks.py`; both integrity tests above |
| Administrative services | There is no Django admin for these tables. The integration services only add | |
| Concurrent synchronisation | A run adds versions and never touches what a case keeps | `test_integrations_integrity.py::test_a_decision_and_a_synchronisation_at_the_same_moment` |
| A product update (Settings or the source) | The case reads its snapshot (`Kept`), not today's | `test_integrations_scenarios.py::test_g_…`, `test_integrations_flow.py::test_a_change_of_source_pins_every_case_already_filed` |
| A source switch | Pinning takes `SHARE ROW EXCLUSIVE` on `application_configurations`, and a submission's snapshot takes `ROW EXCLUSIVE`. Each waits for the other, so a case is never given a mixture | *race* `test_integrations_integrity.py::test_a_case_filed_while_the_source_changes_keeps_what_it_was_checked_against[the case]`, `[the switch]` |
| Taking the tables out | Reversing the migrations is refused while an application keeps its configuration, and while a category names the fields an override may replace | `test_taking_the_tables_out_is_refused_while_it_would_change_what_is_in_use` |

**Limit, for operations.** Triggers stop ordinary statements by the application's own role. A PostgreSQL superuser can turn them off (`session_replication_role = replica`), and the owner of a table can drop or disable them. So the role the API, worker and beat run as must be neither a superuser nor the owner of these tables. Migrations should run as a separate owner role ([OPERATIONS.md](OPERATIONS.md), [CUTOVER.md](CUTOVER.md)). That is an infrastructure control. This code can't enforce it.

### One operation, one set of values

- **One reading per request.** Every module that asks during one request gets the same configuration (`today()` and `one_reading()`, put around every request by `integrations.middleware.OneReading`). So a version approved halfway through is not seen by that request. Tests: `test_one_request_reads_the_configuration_once_however_many_modules_ask`, `test_a_version_approved_meanwhile_isnt_seen_by_an_operation_under_way`.
- **Submission** checks, prices, stamps collateral and keeps the snapshot from that one reading, in one transaction. The scenarios check that the stored instalment, the case page, the approval and the offer letter all agree with `price_loan` on the kept product (`test_integrations_scenarios.py` `priced_as_filed`, B, C, D and G).
- **Background tasks and the workflow** work from `configuration_for(application)`, the snapshot.

## 4. Switching sources

| Step of the audit's lifecycle | How | Endpoint or code |
|---|---|---|
| 1. Select a proposed source | Categories, a connection (or none, for the LOS itself) and a policy | `POST /integrations/sources/assessment`, `POST /integrations/sources/changes` |
| 2. Validate the connection | It must be in service and tested at its current `config_version`. A production LOS needs a production connection | check `connection`, `environment` |
| 3. Validate capabilities | The connection must say it supplies each category | check `capability` |
| 4. Validate mappings | An active (published) mapping for each category | check `mapping` |
| 5. Initial synchronisation | A successful run for each category | check `synced` |
| 6. Identify conflicts | No open conflict. Every record matched to a product of ours, or to a new one | checks `conflicts`, `matched` |
| 7. Present the changes | Every product's figures before and after, what would stop being offered, and the routes still served by Node | `impact`, checks `offered`, `lost`, `routes`, `nodeJobs` |
| 8. Approval | A second person. Every blocking check runs again inside the approval's transaction | `POST /integrations/changes/{id}/decision` |
| 9. Activate atomically | One transaction holds the source lock, the synchronisation locks of each category, pinning and every source row. It all goes through or none of it does | `sources.put_in_force` |
| 10. Keep history | The previous arrangement is kept on the source (`previous`). Records, versions and snapshots stay | |
| 11. Roll back | To the previous arrangement, with a second person, and with the same checks | `POST /integrations/sources/{category}/rollback` |

| Switch | Test |
|---|---|
| The LOS → an LMS, and back | `test_integrations_flow.py::test_products_come_from_the_lms_once_the_switch_is_approved`; `…::test_a_change_of_source_pins_every_case_already_filed` (rollback to the LOS) |
| The LOS → a core banking system | `test_integrations_scenarios.py::test_b_and_c_…[core_banking]` |
| A core banking system → the LOS, one category at a time | `test_integrations_scenarios.py::test_from_core_banking_back_to_the_los_one_category_at_a_time` (through hybrid to internal; a case filed under the bank keeps the bank's) |
| An LMS → a core banking system, and back | `test_integrations_scenarios.py::test_from_an_lms_to_a_core_banking_system_and_back` |
| LMS A → LMS B | `test_integrations_scenarios.py::test_e_two_lmses_each_keep_their_own_records` |
| External ↔ hybrid | **Partly verified.** `mode()` gives `lms` or `core_banking` only when all 24 categories come from one kind of system (`test_what_the_arrangement_amounts_to`). Hybrid works end to end in scenario D, and the test above moves from hybrid to internal. A deployment with all 24 categories external wasn't run end to end, because the stand-in provider maps 16 of them. Each switch is the same code, category by category |
| A switch that can't go through | `test_integrations_scenarios.py::test_a_switch_that_cant_go_through_leaves_the_source_in_force` (409 `not_ready`, the old source in force, the proposal still pending) |
| A failure halfway | `test_integrations_scenarios.py::test_a_switch_is_all_or_nothing`: nothing switched, nothing pinned |
| Two switches at once | `test_two_changes_to_one_category_cant_wait_at_once` (409 `change_pending`) |

No switch changes an agreed loan's terms. Every scenario above checks that a case filed before the switch keeps what it was filed under.
