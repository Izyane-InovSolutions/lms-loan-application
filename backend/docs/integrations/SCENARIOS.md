# End-to-end scenarios

The acceptance audit's §6 asked for scenarios A to G to be run from start to finish with simulated providers. Each is a test in `tests/test_integrations_scenarios.py`, except where another file is named. The provider is `tests/integration_case.py`'s `Provider`: an HTTP server of our own making on this machine, speaking REST/JSON (and SOAP/XML in `test_integrations_resilience.py::test_rates_from_a_soap_operation`). The applicant, the officers and the approvers are the existing test people of `tests/buyout_case.py` (`Office`, `submit`), working through the existing endpoints.

**These scenarios prove the LOS's side only.** The "core banking system" of scenario C is the same simulated provider registered with `systemType: core_banking`. Nothing here is a FLEXCUBE certification, or a verification against any real LMS or core banking system ([PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md)).

All runs use PostgreSQL 18 and Redis 8 in an isolated Docker stack. Result on 18 December 2026: **18 passed**.

## A. The LOS on its own

`test_a_the_los_on_its_own_needs_no_other_system`

- A case is filed, priced and approved through the existing endpoints.
- Its snapshot names only internal sources, and it follows Settings (`followsToday`), as cases always have.
- `GET /products` is exactly what Settings builds. The mode is `internal`, and health is `ok`.
- No request reaches any provider. No connection, source or record exists.

## B and C. An LMS, or a core banking system, as the source

`test_b_and_c_another_system_is_the_source_throughout_origination[lms]` and `[core_banking]`

- Products, rates, amounts, tenures, fees, collateral types, haircuts and LTVs come from the other system. Each is synchronised, stored, approved by a second person and switched in by a second person.
- `GET /products` offers the imported values: rate 2.5 % a month, at most 50,000, facility fee 3 %, vehicle haircut 30 %, LTV 60 %.
- The case is filed under them, and keeps them (`followsToday` false, each category naming its connection and system type).
- The stored instalment and total equal `price_loan` on the kept product.
- The case page, the approval and the offer letter's interest and fee all give the same figures from the same copy.

## D. Two systems and the LOS together

`test_d_products_from_core_banking_collateral_and_fees_from_an_lms_the_rest_ours`

| What | From |
|---|---|
| Loan products, rates, amounts, tenures (`CORE`) | A simulated core banking system |
| Fees, collateral types, haircuts, LTVs | A simulated LMS (fee 4 %, vehicle haircut 25 %) |
| Terms and conditions | The LOS, as a record of its own with its own approval (`PUT /integrations/internal-records/terms_and_conditions/personal`) |
| Credit policy (rulesets) and approval workflows | The LOS: no category exists for them, so nothing external can supply them |

- The mode is `hybrid`.
- The case's snapshot names the right source for every category, carries the LOS's terms, and values collateral with the LMS's haircut.
- The stored instalment, the letter's interest and the letter's fee all equal one `price_loan` on that snapshot. **No calculation mixes values from different sets.**

## E. Two external providers

`test_e_two_lmses_each_keep_their_own_records`

- Two LMSes have records for the same external id. Each is a record of its own (different ids, own versions).
- A change at the second one adds a version only to its own record. What is offered doesn't move, because the first is the source.
- Switching the category to the second, and taking fees from the first: each category asks its own system, and the first one's record and history stay.
- See also `test_integrations_hardening.py::test_two_changes_to_one_category_cant_wait_at_once`.

## F. The other system is down

`test_f_while_the_lms_is_down_nothing_is_used_beyond_what_policy_allows`

| Step | What happens |
|---|---|
| The LMS answers 503 | The run is `retrying` or `failed`. Nothing it had changes |
| Still within `maxAgeMinutes` | Still offered, and applications go on |
| Past it | Not offered, and submission refuses with 400 `product_unavailable`. The LOS's own figures are **not** used, because the policy is `suspend` |
| The tick | Approvers and managers get "Interest rates are too old to rely on", once each `repeatHours` |
| A case filed earlier | Carries on with its own copy |
| The LMS answers again | The run's next attempt succeeds. The same version is confirmed, nothing is added, and the product is offered again |

The fallback to the LOS's own figures, where an approved policy allows it, is `test_integrations_flow.py::test_what_is_too_old_to_rely_on_isnt_used_unless_the_policy_says_to_use_ours`. Down, slow, refused and the circuit breaker are in `test_integrations_resilience.py`.

## G. A change at the source

`test_g_a_change_at_the_source_leaves_agreed_terms_alone`, once for each of the five things the audit named:

| Changes | Before | After |
|---|---|---|
| `interest_rates` | 18 % of the loan | 22 % |
| `fees` | facility fee 3 % | 5 % |
| `tenures` | 1 to 24 months | 3 to 36 months |
| `product_requirements` | collateral not needed | collateral required |
| `terms_and_conditions` | version 2026-1 | version 2026-2 |

For each one:

1. A case is filed and approved under the first version.
2. The source changes, and a synchronisation files version 2 as **pending**. What is offered doesn't move until it is approved.
3. Once approved, new offers and new applications use version 2. Where collateral becomes required, an application without it is refused.
4. The approved case still reads version 1's values. It says that today's differs (`differsFromToday`), its history is unchanged, and it is priced exactly as filed.
5. Its audit trail and events are not added to by the change, and version 1 can still be read, with who approved it.

## Also run here

| Test | Shows |
|---|---|
| `test_products_are_records_of_their_own_here_and_are_used_without_asking_again` | Three products from one provider, re-synchronised three times with no duplicate, and served with Redis emptied and the provider down ([PRODUCTS.md](PRODUCTS.md)) |
| `test_a_version_that_has_ended_isnt_used` | An expired version isn't used |
| `test_the_existing_endpoints_give_whichever_products_are_in_force` | The existing endpoints in hybrid mode, a product only the LMS has, filtering and paging, closing and history ([PRODUCTS.md §4](PRODUCTS.md#4-the-existing-endpoints)) |
| `test_from_an_lms_to_a_core_banking_system_and_back`, `test_a_switch_that_cant_go_through_leaves_the_source_in_force`, `test_a_switch_is_all_or_nothing`, `test_what_the_arrangement_amounts_to` | Source switching ([SNAPSHOTS.md §4](SNAPSHOTS.md#4-switching-sources)) |
