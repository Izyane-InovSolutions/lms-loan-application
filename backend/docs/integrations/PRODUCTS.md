# Products from other systems: how they are kept and offered

The acceptance audit's §4 and §5 asked two things:
- Are products retrieved from another system saved here as complete, durable records, or only laid over Settings?
- Do the existing endpoints offer them as they offer the LOS's own?

This answers both, with the tables, the fields and the tests that show it.

## 1. How a product is kept

A product from another system is **a set of records, one for each category that describes it**. Each record has numbered **versions**. All of them are PostgreSQL rows that no cache stands in for.

- `configuration_records` holds one row for each product (or collateral type) and category, for each source. Its `internal_key` is our product id (`personal`, or a new id such as `school-fees`). `external_id` and `external_code` are theirs. Neither ever stands in for the other.
- `configuration_record_versions` holds what the record said, version by version. Values are exact decimals kept as text. A version is never changed once written, and never deleted (`los_configuration_fixed`).
- The records of one product are joined by `internal_key`. A product is complete when every essential category has an approved version for it.

**Why not one product table.** The LOS already has a product model: the `products` setting, built by `applications/products.build_products`. Every existing reader and every existing answer uses it. A second product table would have needed a second set of readers, and the two could drift apart. So the external records are laid over that model at read time (`integrations/effective.py`). The product the rest of the backend sees has exactly the shape it always had. The audit asked not to "create duplicate product models unnecessarily", and this is how that is met. Records are also kept per category because the specification asked for each category to have its own source. For example, a core banking system may give the rate and an LMS the fees for the same product.

## 2. What is kept for each product

| Asked for | Kept in | Category or column |
|---|---|---|
| Stable internal product identifier | `configuration_records.internal_key` | Our product id. A new one for a product only the other system has (`newProduct` when matching) |
| External product identifier | `configuration_records.external_id` | Unique for each category and connection (`configuration_records_external_key`) |
| External product code | `configuration_records.external_code` | Two records with the same code open a `duplicate_code` conflict |
| Name and description | version values | `loan_products`: `name`, `tagline`, `description`, `form` |
| Source provider | `configuration_records.connection_id` → `integration_connections` | Name, system type and environment |
| Product status | `configuration_records.status` (`active`, `missing`, `discontinued`), `suspended_at`; `loan_products.available` | Closed by the source, missing from a list, or suspended here |
| Currency | `currencies.currency` | Anything but `LOS_CURRENCY` keeps the product off offer |
| Interest rate | `interest_rates`: `interestRate`, `interestBasis`, `interestType` | |
| Interest calculation method | `interest_methods.calculations` | `flat`, `reducing` |
| Minimum and maximum amounts | `amount_limits`: `minAmount`, `maxAmount` | |
| Minimum and maximum tenures | `tenures`: `minTenure`, `maxTenure`, `defaultTenure` | Months |
| Repayment frequency | `repayment_frequencies.frequencies` | Terms with another frequency are refused |
| Fees and charges | `fees`: `facilityFee`, `facilityFeeType`; `penalties` (recorded) | The LOS's product has one facility fee. A source with several fees needs a mapping that names the one the LOS charges ([ISSUES.md](ISSUES.md)) |
| Collateral requirements | `product_requirements`: `collateralRequirement`, `requiredFrom`, `mustCover`, `guarantorRequirement` | |
| Eligibility criteria | `eligibility_criteria.minIncome`, `affordability_rules.minimumDisposableIncome`, `debt_service_ratios.repaymentShare` | The LOS's own credit rules still apply ([POLICY-RULES.md](POLICY-RULES.md)) |
| Product terms and conditions | `terms_and_conditions`: `title`, `version`, `body` | Recorded, shown and kept in snapshots |
| Effective and expiry dates | `configuration_record_versions.effective_from`, `effective_to` | A version past its `effective_to` isn't used (`expired`) |
| Version history | `configuration_record_versions.number`, `changes`, `checksum` | `GET /integrations/products/{id}`, `GET /integrations/versions` |
| Synchronisation metadata | `configuration_records`: `sync_status`, `last_sync_at`, `confirmed_at`, `source_version`, `checksum`, `missing_count`, `sync_errors`; `integration_sync_states`: `last_success_at`, `last_full_at`; `run_id` on each version | |
| Approval status | `configuration_record_versions.status` (`pending`, `approved`, `rejected`, `replaced`), `decided_by_name`, `decided_at`, `decision_note` | |
| Creation and change times | `created_at`, `updated_at` on every table | |

## 3. What the tests show

All tests are in `tests/test_integrations_scenarios.py` unless named otherwise.

| The audit asked | Test |
|---|---|
| Several products from one provider | `test_products_are_records_of_their_own_here_and_are_used_without_asking_again`: three products, each across every pricing category |
| Products from different providers at once | `test_e_two_lmses_each_keep_their_own_records`, `test_d_products_from_core_banking_collateral_and_fees_from_an_lms_the_rest_ours` |
| Repeated synchronisation adds nothing | The same test: three more runs of every category count 3 `unchanged` each, and no record or version is added |
| Durable records, not a cache | The same test: with Redis emptied and the provider answering 503, `GET /products` gives the same products and nothing asks the provider |
| Used without a live connection, within the freshness policy | The same, and `test_integrations_resilience.py::test_applicants_are_served_from_what_is_kept_here_while_the_lms_is_down` |
| Expiry | `test_a_version_that_has_ended_isnt_used`; `test_integrations_flow.py::test_what_is_too_old_to_rely_on_isnt_used_unless_the_policy_says_to_use_ours` |
| Version history and provenance | The same test reads source, connection, external id and code, version, approver and confirmation time from `GET /integrations/products/{id}`; `test_integrations_flow.py::test_the_history_of_a_product_and_of_its_synchronisations` |
| No duplicates, at the database | `configuration_records_external_key`, `configuration_records_internal_key`, `configuration_record_versions_number_key`, `configuration_record_versions_pending_key`; `test_integrations_integrity.py::test_two_workers_given_one_run_carry_it_out_once` |

## 4. The existing endpoints

No new catalogue endpoint is needed. `GET /api/v1/products` and every existing origination endpoint give whichever products are in force.

| The audit asked | How | Test |
|---|---|---|
| Internal mode gives the LOS's own products | Nothing is laid over Settings | `test_a_the_los_on_its_own_needs_no_other_system`; the whole existing suite |
| External mode gives imported products | The approved versions are laid over Settings, and with `internalRecords: withdraw` the LOS's own products are withdrawn | `test_b_and_c_another_system_is_the_source_throughout_origination[lms]`, `[cbs]` |
| Hybrid gives products by ownership and selection | `internalRecords: keep` keeps the LOS's own products beside the imported ones. Each category takes its own source | `test_the_existing_endpoints_give_whichever_products_are_in_force`, `test_d_…` |
| Inactive products can't be chosen | Listed with `enabled: false`; submission refuses with 400 `product_unavailable` | `test_the_existing_endpoints_give_…` (closed by the LMS), `test_f_while_the_lms_is_down_…` |
| Expired products follow policy | `expired` or `stale`. The LOS's own figures stand in only where the approved policy says `whenUnavailable: use_internal` | `test_a_version_that_has_ended_isnt_used`; `test_integrations_flow.py::test_what_is_too_old_…` |
| Discontinued products stay for history | The record and its versions stay. Cases filed under it keep their snapshot and can be read | `test_the_existing_endpoints_give_…` (a case filed under a product that closes stays readable) |
| An unapproved source exposes nothing | A source counts only after its switch is approved, and a version only after it is approved | `test_the_existing_endpoints_give_…` (`school-fees` isn't offered until the switch is approved); `test_integrations_flow.py::test_products_come_from_the_lms_once_the_switch_is_approved` |
| Filtering, searching, ordering, pagination | `GET /products` takes no parameters, before and after. `GET /applications` keeps all 13 of its parameters | `GET /applications?product=school-fees&page=1&pageSize=10` finds the case filed under an imported product, with its name, in the same test. The parity suite covers the parameters for products of the LOS's own |
| Identifiers and relationships stay valid | `applications.product_id` is our id, never theirs. Matching keeps `personal` as `personal` | The same test, `row(case)["product_id"] == "school-fees"` |

## 5. Limits

- **Products from two external systems at once.** Each category has one source (the `configuration_sources` primary key is the category), and the LOS's own products can stay beside it. So two LMSes can each be the source of different categories, but not both of the same category. Decision B-10 in [DECISIONS.md](DECISIONS.md#2-decisions-for-the-institution) asks whether more is needed.
- **One facility fee for each product,** as the LOS's product model has always had (above).
- Nothing here has been run against a real provider's catalogue ([PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md)).
