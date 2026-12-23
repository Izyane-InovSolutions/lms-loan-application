# Coverage of the 24 categories

Phase 2 (§2) asked for every category to be tested end to end, from each kind of source, and read where the LOS uses it. This page shows what is tested, where, and what is not.

`Provider` (`tests/integration_case.py`) is our own stand-in for another system. A passing test here shows the LOS does its part. It doesn't show that any real LMS or core banking system sends what the stand-in sends (I-1).

## 1. One test per category

`tests/test_integrations_categories.py::test_each_category_from_the_los_then_an_lms_then_a_core_banking_system_and_back[<category>]` takes each category through the same 11 steps. At every step, the test reads the category where the LOS uses it (§2), not from the integration tables.

| Step | What happens | What is checked |
|---|---|---|
| 1 | The LOS is its own source | The source is `internal`. A case filed now keeps what it was checked against |
| 2 | An LMS is connected, mapped, matched and approved | Nothing changes until the category is switched |
| 3 | Switched to the LMS, with a second person's approval | The source is the LMS and its value is read. The earlier case is unchanged. A loan officer gets 403 on a switch |
| 4 | The LMS sends a value that doesn't validate | It is counted `invalid`. No version is filed and nothing in force changes |
| 5 | The LMS sends a new value | It waits as version 2 (`pending`) until a second person approves it, and is then read. Version 1 keeps who approved it |
| 6 | The LMS fails (503) | The run is `retrying`, and no second run can start (409). The approved value stays in force and nothing is added |
| 7 | Its values grow older than the policy allows (`maxAgeMinutes`) | Products stop being offered (`problem: stale`) and collateral types are retired. Recorded rules show `stale` to administrators with no values. Proposed rules stay a draft, and the loan policy in force is untouched |
| 8 | The LMS recovers and the retry runs | The run `succeeded`, the value is read again, and there is nothing new to approve |
| 9 | Ownership becomes `local_override`, and a value of ours is approved, then withdrawn | Ours is read, then theirs again |
| 10 | A core banking system is connected and switched to | Theirs is read only after the switch |
| 11 | Back to the LOS's own | The LOS's own value is read again (for proposed rules, the last draft is left for the loan policy's approvers). The earlier case is unchanged. No record or version was removed. The audit trail has `change_proposed`, `change_applied` and `version_approved`. The loan policy in force is the one approved before the test |

**Result on 21 December 2026: 24 of 24 passed**, with the rest of the file (26 of 26), in the full suite on the final Phase 2 code (slot 8: PostgreSQL 18 and Redis 8 in Docker).

## 2. The matrix

| # | Category | Scope | Effect | Where the LOS uses it | Read in the test through | Result |
|---|---|---|---|---|---|---|
| 1 | `loan_products` | product | applied | Product list, matching, submission, case, offer letters ([CONSUMERS.md](CONSUMERS.md) §2) | `GET /products` name | Pass |
| 2 | `interest_rates` | product | applied | Pricing, affordability, the instalment stored at submission, offer letters | `GET /products` `interestRate` | Pass |
| 3 | `interest_methods` | product | applied | The product's calculation methods | `GET /products/{id}/configuration` `calculations` | Pass |
| 4 | `amount_limits` | product | applied | Eligibility, the largest affordable amount, submission checks | `GET /products` `maxAmount` | Pass |
| 5 | `tenures` | product | applied | Eligibility, pricing, submission checks | `GET /products` `minTenure`, `maxTenure` | Pass |
| 6 | `repayment_frequencies` | product | applied | The product's repayment frequencies | `GET /products/{id}/configuration` `frequencies` | Pass |
| 7 | `fees` | product | applied | Pricing, the largest affordable amount, offer letters | `GET /products` `facilityFee` | Pass |
| 8 | `penalties` | product | recorded | Shown to applicants and kept in each snapshot. Not calculated with (D-9, B-6) | `GET /products/{id}/configuration` `penalties` | Pass |
| 9 | `grace_periods` | product | recorded | As penalties | `…/configuration` `gracePeriod` | Pass |
| 10 | `eligibility_criteria` | product | applied | Eligibility (`applications/eligibility.py`) | `GET /products` `eligibility.minIncome` | Pass |
| 11 | `affordability_rules` | product | applied | The monthly budget (`eligibility.monthly_budget`): least income left after repayments. The LOS has no such rule of its own, so none is read while it is the source | `GET /products` `eligibility.minimumDisposableIncome` | Pass |
| 12 | `debt_service_ratios` | product | applied | The monthly budget's repayment share | `GET /products` `eligibility.repaymentShare` | Pass |
| 13 | `repayment_methods` | product | recorded | As penalties | `…/configuration` `repaymentMethods` | Pass |
| 14 | `insurance_requirements` | product | recorded | As penalties | `…/configuration` `insurance` | Pass |
| 15 | `currencies` | product | applied | A product in another currency than `LOS_CURRENCY` isn't offered (D-9) | Whether `GET /products` offers it, and `…/configuration` `currency` | Pass |
| 16 | `product_requirements` | product | applied | Whether collateral is required, guarantors | `GET /products` `collateral.requirement` | Pass |
| 17 | `terms_and_conditions` | product | recorded | As penalties | `…/configuration` `terms` | Pass |
| 18 | `collateral_types` | collateral | applied | The collateral catalogue applicants pledge from, and the values stamped at submission | `GET /products` `collateralCatalog.types[].label` | Pass |
| 19 | `collateral_valuation_rules` | collateral | recorded | Administrators' record. A problem retires the type (D-9) | `GET /integrations/records/{id}` `inForce.values` | Pass |
| 20 | `haircuts` | collateral | applied | Lending value, stamped on each pledge at submission | `collateralCatalog.types[].haircut` | Pass |
| 21 | `ltv_ratios` | collateral | applied | As haircuts | `collateralCatalog.types[].ltv` | Pass |
| 22 | `loan_buyout_rules` | institution | proposed | A draft of the loan policy, which keeps its own approval | The newest draft in `loan_policy_versions` | Pass |
| 23 | `consolidation_rules` | institution | proposed | As buyout rules | As buyout rules | Pass |
| 24 | `restructuring_rules` | institution | recorded | Administrators' record only (D-9) | `GET /integrations/records/{id}` `inForce.values` | Pass |

## 3. Each requirement and where it is tested

| §2 asked for | Where |
|---|---|
| Internal source | Step 1 and step 11 for each category; `test_integrations_scenarios.py::test_a_the_los_on_its_own_needs_no_other_system` |
| External LMS | Steps 2 to 9 |
| External core banking system | Step 10; `test_integrations_scenarios.py::test_b_and_c_another_system_is_the_source_throughout_origination` (both kinds, through submission, appraisal and offer) |
| Hybrid | `test_integrations_scenarios.py::test_d_products_from_core_banking_collateral_and_fees_from_an_lms_the_rest_ours`; `test_integrations_flow.py` (`mode: hybrid`) |
| More than one external system | `test_integrations_scenarios.py::test_e_two_lmses_each_keep_their_own_records`; step 10 (an LMS and a core banking system connected at once) |
| Retrieval and mapping | Step 2; mappings and transforms in `test_integrations_units.py` |
| Persistence | Steps 5 and 11 (versions and records kept) |
| Validation | Step 4 |
| Approval and activation | Steps 3, 5 and 9 (a second person each time) |
| Effective resolution | Every step reads through `effective.py`, where the LOS reads |
| Versioning | Steps 4, 5 and 11; `test_integrations_scenarios.py::test_a_version_that_has_ended_isnt_used` |
| Local overrides | Step 9; for buyout and consolidation rules, `test_a_value_of_ours_for_buyout_rules_stays_in_the_draft_through_a_new_version_and_leaves_it_when_it_expires` |
| Source switching | Steps 3, 10 and 11; `test_integrations_scenarios.py::test_a_switch_is_all_or_nothing` and `…_cant_go_through_leaves_the_source_in_force` |
| External failure | Step 6; `test_integrations_resilience.py` |
| Expired configuration | Step 7 (too old); an ended version (above); an expired override (the buyout test above) |
| Recovery | Step 8 |
| History preservation | Steps 5 and 11; the database triggers in `test_integrations_integrity.py` |
| Authorisation | Step 3 (403 for a loan officer); every operation in `test_integrations_security.py` and `test_integrations_hardening.py` |
| Audit logging | Step 11 |
| Applications keep what they were checked against | Steps 1, 3, 5 and 11; `test_integrations_scenarios.py::test_g_a_change_at_the_source_leaves_agreed_terms_alone` |

## 4. What the matrix found

The first run, before any fix, passed 19 of 24. Five of the failures were mistakes in the new test: wrong paths into a reply, and a bad value left in the stand-in for the next step. The sixth was a fault in the LOS:

**Buyout and consolidation rules ignored our overrides.** An approved override on either category reached no draft of the loan policy, so it changed nothing. A new version of the source's rules, approved while an override was in use, filed the source's value and dropped ours. Now every draft carries what is in force, read as `effective.Overlay.find` reads it: the source's approved rules plus our unexpired overrides, while the policy allows overrides. A draft is filed when a version is approved, when the category is switched, and when an override starts, ends or expires (`integrations/versions.py` `ours`, `refile_rules`). It is still only a draft, which the loan policy's approvers decide on as before.

The regression test is `test_a_value_of_ours_for_buyout_rules_stays_in_the_draft_through_a_new_version_and_leaves_it_when_it_expires`. It fails when `ours()` returns nothing.

## 5. What isn't covered, and why

| Not covered | Why | Needs |
|---|---|---|
| A real LMS or core banking system for any category | Not available to us | The provider's specification and test environment (I-1) |
| The seven recorded categories in any calculation | The LOS has no calculation for them, and the rules for one are an institutional decision | B-6 |
| A draft left behind when the source's rules come to equal the policy in force | Withdrawing a draft waiting for the loan policy's approvers is their decision, not the integration's | I-23 |
