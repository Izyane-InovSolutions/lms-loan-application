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
