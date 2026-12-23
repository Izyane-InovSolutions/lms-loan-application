# Who reads the configuration in force

The acceptance audit (§3) asked whether every part of the backend that reads products, prices, limits or collateral rules reads them through the configuration layer, and whether two parts can ever reach different values for one application. This is the inventory, made on 18 December 2026 by searching for every reader of `products` and `collateral`. That covers `build_products`, `build_collateral_catalog`, `get_setting("products")`, `get_setting("collateral")`, raw `SELECT … FROM settings` statements and the layer's own functions. An AST scan of every call that values collateral without a catalogue backed up the search.

## 1. The rule

There are three ways in. All of them are in `integrations/effective.py`.

| Function | Gives | Use it for |
|---|---|---|
| `configuration_for(application)` | The snapshot the application keeps, if it keeps one. Otherwise today's configuration | Anything about one application: its case, offer, valuation, obligations, documents or hand-off |
| `today()` | Today's configuration, read **once per request** (`one_reading()`, put around every request by `integrations.middleware.OneReading`) | Anything about what is on offer now: the product list, a draft, matching, a new submission |
| `products_in_force(application=None)`, `collateral_in_force(application=None)` | The products or the collateral catalogue of either of the above | The same, when only one of the two is needed |

**One application, one set of values.** Within a request, every module asking about the same application gets the same `Kept` snapshot or the same `Configuration` object. A version approved, or a source switched, while the request is under way is not seen by it. Tests:
- `test_integrations_hardening.py::test_one_request_reads_the_configuration_once_however_many_modules_ask`: two or more readers, one build;
- `…::test_a_version_approved_meanwhile_isnt_seen_by_an_operation_under_way`.

Integration administration (`/api/v1/integrations/…`) and Settings (`/api/v1/settings…`) are left out of the single reading on purpose: they change the configuration and must see their own changes.

## 2. Every consumer

| Area | Where | Reads through | Notes |
|---|---|---|---|
| Product list (`GET /products`) | `applications/public.py` `list_products` | `today()` | A product whose configuration can't be used is `enabled: false` |
| Product rules (`GET /products/{id}/configuration`) | `integrations/selectors.py` `public_rules` | `Configuration()` | Approved values only, and no provenance |
| Matching a draft, and pre-checks | `applications/matching.py` `match_draft`, `eligibility_facts` | `today()` | Collateral on a draft is valued with `valuing_drafts()` (§4) |
| Submission, and the snapshot it keeps | `applications/submission.py` | `today()`, then `snapshots.keep` in the same transaction | The configuration checked is exactly the one kept |
| Collateral stamped at submission | `applications/submission.py` → `stamp_collateral` | the same `Configuration` | Each pledge carries its haircut and LTV from then on |
| Case view, case list | `workflow/case_view.py`, `applications/cases.py` | `configuration_for(application)`, `products_in_force()` | |
| Workflow actions (approval, terms, conditions) | `workflow/actions.py` `load_settings` | `configuration_for(application)` | The workflow context carries `products` and `collateralCatalog` from it |
| Case routes, collateral work, documents | `workflow/case_routes.py`, `case_work_routes.py`, `document_routes.py` | `products_in_force(application)`, `collateral_in_force(application)` | |
| Appraisal and the document slots | `applications/appraisal.py`, `applications/documents.py` | the product handed in by the callers above | `as_product` falls back to the built-in definitions only for a bare product id, and no caller passes one |
| Offer letters and their merge values | `applications/offer_documents.py` | `configuration_for(application)` | |
| Pre-approval | `applications/preapproval.py` | `products_in_force(application)` | |
| Obligations, buyouts, settlements | `applications/obligations.py`, `obligation_routes.py`, `buyout_estimate.py`, `non_performing.py` | `products_in_force(application)` or `products_in_force()` | The estimate is for a product on offer today |
| Own loans, loan purposes, loan policy, rule pages | `applications/own_loans.py`, `loan_purposes.py`, `loan_policy.py`, `rule_routes.py` | `products_in_force()` | Names and ids only |
| Customer's cases | `applications/customer.py` `names_in_force` | `products_in_force()` | `product_names(stored)` is a pure projection, used only by `tests/test_application_helpers.py` |
| Hand-off of approved applications to the LMS | `applications/lms_sync.py` | `collateral_in_force(application)` | The existing Frappe hand-off, unchanged otherwise |
| Activation checks | `applications/activation.py` | `products_in_force()` | |
| AI document checks | `ai/routes.py` | `products_in_force()` | |
| AI review of collateral | `ai/review.py` `lending_value(item)` | the values stamped on the item | Runs only for stamped items, so it uses the snapshot's values |
| AI review metrics | `ai/review.py` `compute_metrics` | the monthly instalment stored on the case | The built-in personal pricing only works out a fallback instalment when none is stored. Submission always stores one, priced from the configuration it keeps (`test_integrations_scenarios.py` checks the stored figures against that configuration) |

## 3. What still reads Settings directly, and why that is right

| Where | What | Why it stays |
|---|---|---|
| `configuration/settings_views.py` `PUT /settings/{key}`, `DELETE /settings/products/{id}` | What administrators saved | That is Settings itself. A save that would change an externally owned figure is refused with 400 `externally_owned` (owner-approved). Deleting a product is only ever more restrictive. Its guard that one product must stay enabled reads Settings, as Node's does |
| `configuration/catalogue_validators.py` | The validation of a Settings save | It validates what is being saved, which is Settings |
| `applications/rulesets.py` `prepare_rulesets` | A one-off migration of old rule formats | Not on any request path |
| `integrations/effective.py`, `records.py`, `selectors.py`, `sources.py` | The layer itself, matching and impact assessment | They compare Settings with the external values on purpose |
| Offers (`offers`), workflow (`workflow`), customer options (`customerOptions`) | Policy that no category covers | Internal by design ([DECISIONS.md](DECISIONS.md)) |

## 4. One inconsistency found and corrected, one left for a decision

**Corrected: draft valuation in hybrid and external modes.** `applications/facts.py` valued a draft's collateral with the built-in haircuts (`collateral_lending_value(appraised)` without a catalogue), while submission stamped the catalogue in force. Once haircuts came from another system, matching and submission could disagree about one draft. Now `match_draft` and `submission` pass `configuration.valuing_drafts()`, which is the catalogue in force as soon as any collateral category is external. Test: `test_integrations_hardening.py::test_a_draft_is_valued_with_the_haircuts_in_force_once_one_comes_from_another_system`.

**Left as it is, for a decision: draft valuation in internal mode.** While every collateral category is the LOS's own, `valuing_drafts()` gives `None`, so a draft is still valued with the built-in haircuts. Node does exactly the same, and the parity suite records that answer. Changing it would change an existing answer (the match result for a draft whose administrators edited haircuts in Settings), which needs the owner's approval. It is decision B-12 in [DECISIONS.md](DECISIONS.md#2-decisions-for-the-institution). Submission and everything after it already use the haircuts in Settings.

## 5. How this stays true

- A new reader that calls `build_products(get_setting(...))` by itself would pass the tests while nothing is external. The scenario tests (`test_integrations_scenarios.py`) and the flow tests work every stage of origination with products, prices and collateral from another system. They would catch a reader that gives the old values, wherever it is.
- Search again before a release: `grep -rn "build_products(\|build_collateral_catalog(\|get_setting(\"products\")\|get_setting(\"collateral\")" --include=*.py`. Every hit should be in §3.

## 6. Phase 2: how the configuration in force is resolved

Phase 2 §6 asked for the resolution of the configuration in force to be reviewed for consistency, with PostgreSQL authoritative and a cache only where provably safe. Each point, what makes it so, and the test that shows it:

| Point | How it is resolved | Test |
|---|---|---|
| Source selection | One row of `configuration_sources` per category, changed only by an approved switch. A category without one is the LOS's own | `test_integrations_flow.py::test_a_new_deployment_is_its_own_source_and_offers_what_settings_say`, `::test_products_come_from_the_lms_once_the_switch_is_approved`; `test_integrations_categories.py::test_each_category_from_the_los_then_an_lms_then_a_core_banking_system_and_back` (all 24) |
| Precedence | An approved override of a named field, while it lasts; else the latest approved version, within its dates; else, only when the version is too old and the policy says `use_internal`, Settings' value. Nothing else stands in (D-5) | `test_integrations_hardening.py::test_an_override_replaces_only_the_fields_the_policy_names`; `test_integrations_flow.py::test_what_is_too_old_to_rely_on_isnt_used_unless_the_policy_says_to_use_ours`; `test_integrations_scenarios.py::test_f_while_the_lms_is_down_nothing_is_used_beyond_what_policy_allows` |
| Product-specific resolution | Each record is matched to one product or collateral type, and each of that product's categories is read from its own record | `test_integrations_scenarios.py::test_d_products_from_core_banking_collateral_and_fees_from_an_lms_the_rest_ours`, `::test_e_two_lmses_each_keep_their_own_records` |
| Version consistency | Only `approved` versions are laid over Settings, and a version that has ended isn't used | `test_integrations_scenarios.py::test_a_version_that_has_ended_isnt_used`; `test_integrations_hardening.py::test_only_the_version_that_was_reviewed_can_be_approved` |
| Overrides | Applied over the version, limited to `overridableFields`, ended at their expiry by the tick | `test_integrations_resilience.py::test_an_override_ends_when_it_expires`; `test_integrations_categories.py::test_a_value_of_ours_for_buyout_rules_stays_in_the_draft_through_a_new_version_and_leaves_it_when_it_expires` |
| Freshness | A record not confirmed within `maxAgeMinutes` is stale, and its product isn't offered (or Settings' is, with `use_internal`) | `test_integrations_resilience.py::test_what_is_too_old_stops_people_are_told_once_and_it_comes_back_when_confirmed`; the drill's `prolonged_outage` ([RECOVERY.md](RECOVERY.md)) |
| Fallback | Only `use_internal`, only for stale or ended values, and only by an approved policy | As for freshness, and `test_f_…` |
| No mixed versions in one calculation | One reading per request (`OneReading`) **and, since Phase 2, per background task**. Submission keeps exactly the reading it checked | `test_integrations_hardening.py::test_one_request_reads_the_configuration_once_however_many_modules_ask`, `::test_a_version_approved_meanwhile_isnt_seen_by_an_operation_under_way`; *race* `test_integrations_integrity.py::test_a_case_filed_while_a_synchronisation_activates_a_new_rate_keeps_the_rate_it_was_checked_against` |
| API and Celery the same | A Celery task reads the configuration once, as a request does (`middleware.one_reading_for_each_task`). The integrations' own tasks, which change the configuration, read it afresh, as the endpoints that change it do | `test_integrations_resolver.py::test_a_background_task_reads_the_configuration_once_as_a_request_does` |
| Cache invalidation | There is no cache across operations, so nothing can be served after it stops being true. The one reading lives for one request or task and is discarded at its end | The tests above: a version approved meanwhile is seen by the next operation |
| PostgreSQL authoritative | Every reading is built from PostgreSQL. Redis holds only limits, circuits, tokens and locks for talking to other systems; what applicants are offered never reads it | `test_integrations_hardening.py::test_redis_going_away_stops_a_run_and_nothing_else`; the drill's `redis_down` (products readable with Redis stopped) |

**Found and fixed in Phase 2.** A background task read the configuration afresh each time a module asked. A worker that prescreened, pre-approved or wrote an offer letter could have worked from one version for one step and from a newer one for the next, if a second person approved a version meanwhile. Requests didn't have this problem. Now each task has one reading (`integrations/middleware.py`, connected in `IntegrationsConfig.ready`). The test fails without the change: the task saw 0.025, then 0.03.

**A cache across requests was not added.** The configuration costs 0.65 to 0.85 ms a product to build at 1,000 and 10,000 products, in five queries at any size ([PERFORMANCE.md §6.4](PERFORMANCE.md#64-reading-the-configuration-in-force-and-the-product-list)). A cache would have to be dropped on every approval, switch, override, policy change, Settings save and expiry, and when a category grows too old; missing one would offer figures that are no longer approved. PostgreSQL stays the only source, as Phase 2 asked.
