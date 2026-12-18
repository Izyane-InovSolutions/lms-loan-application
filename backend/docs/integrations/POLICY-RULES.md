# External products and the LOS's own credit policy

The acceptance audit's §9 asked how products from another system interact with the credit policy the LOS defines. The rule it set was not to assume that an imported product overrides internal risk and governance policy. This says what each side decides, which one wins where they meet, and what still needs the institution's decision.

## 1. The two sides

**The LOS's credit policy** is the existing rules engine, unchanged by this work:
- Rulesets are stored in the `rulesets` table, numbered, drafted and published (`applications/rulesets.py`).
- Each rule tests a **fact** worked out from the application (`applications/facts.py`). Examples: applicant age, age at maturity, net monthly pay, debt to income, CRB score, business age, average monthly credits, identity mismatches, document authenticity, location.
- A rule can apply to every product or only to named ones (`rule.products`). It is evaluated at matching (`applications/product_eligibility.py`) and at prescreen (`applications/prescreen.py`).
- **No category supplies any of this**, so no other system can change it.

**What a product brings** is a handful of figures on the product itself. Another system can supply these, category by category:

| Product figure | Category | What it does |
|---|---|---|
| `eligibility.minIncome` | `eligibility_criteria` | The least monthly income for the product |
| `eligibility.minimumDisposableIncome` | `affordability_rules` | What must be left after every repayment |
| `eligibility.repaymentShare` | `debt_service_ratios` | The share of income repayments may take |
| `collateral.requirement`, `requiredFrom`, `mustCover`, `guarantors.requirement` | `product_requirements` | Whether collateral or guarantors are needed, and from what amount |
| Haircuts, LTVs, collateral types | `haircuts`, `ltv_ratios`, `collateral_types` | How pledges are valued |
| Buyout and consolidation limits | `loan_buyout_rules`, `consolidation_rules` | Become a **draft** of the LOS's loan policy, with its own approval (`applications/loan_policy.py`). Never in force directly |

## 2. Precedence, as built

1. **The LOS's rules always apply.** Whatever a product's source says, every published rule for that product and form is evaluated, at matching and at prescreen. An external product that sets no income floor still meets the LOS's net-pay rule, and an external DSR still meets the LOS's debt-to-income rule.
2. **A product's own figures come from its category's approved source.** A product figure from another system replaces the product figure in Settings, as any product change would. It doesn't replace or relax a ruleset rule, because the two are separate checks and **both must pass**.
3. **Where both speak about one thing, the stricter one decides.** That follows from the two checks being separate. A product's `repaymentShare` of 60 % with a ruleset debt-to-income limit of 40 % is effectively 40 %.
4. **Governance stays internal.** Approval workflows, offer rules, delegated authority, maker-checker and exceptions have no category. Buyout and consolidation rules from another system only ever become a draft for the LOS's own approvers.
5. **The figures a case was judged by are kept.** The snapshot keeps every product figure and its source and version ([SNAPSHOTS.md](SNAPSHOTS.md)). The prescreen keeps the facts, every rule's result and the ruleset version (`prescreens.ruleset_version`, `rule_results`, `facts`, and an `application_events` entry with `rulesetVersion`). An application's purpose row keeps the loan policy version its buyout or consolidation is judged by (`application_purposes.policy_version`).

## 3. The audit's list

| Asked for | Where it is decided | Can another system change it? |
|---|---|---|
| Product-specific policies | Ruleset rules scoped to products; the product's own figures | Only the product's figures, through their categories |
| Global credit policies | Rulesets | No |
| Eligibility rules | Rulesets, and `eligibility_criteria` on the product | The product's minimum income only |
| Affordability rules | The monthly budget (`applications/eligibility.py`), and `affordability_rules` on the product | The minimum disposable income only. It can only make the budget smaller ([DECISIONS.md D-15](DECISIONS.md#d-15-two-rules-on-the-product)) |
| Minimum and maximum age | Rulesets (`applicant_age`, `age_at_maturity`) | No |
| Employment requirements | Rulesets and the application forms | No |
| Income requirements | Rulesets (`net_monthly_pay`, `average_monthly_credits`), and `minIncome` | The product's figure only |
| Debt service ratios | Rulesets (`debt_to_income`, `instalment_to_credits`), and `repaymentShare` | The product's figure only |
| Collateral requirements | The product's `collateral` settings, and the catalogue | Through `product_requirements`, `collateral_types`, `haircuts`, `ltv_ratios` |
| Credit score and CRB rules | Rulesets (`crb_score`), the CRB integration | No. The CRB work is a separate integration this doesn't touch |
| Buyout and consolidation policy | `loan_policy_versions`, approved by the LOS's own approvers | It can propose a draft only |
| Approval and exception rules | The workflow and offer settings | No |

## 4. What the institution still has to decide

| # | Question | Built behaviour until it is decided |
|---|---|---|
| B-11 | Should the LOS's own **product** figures (in Settings) cap figures from another system? For example, never a higher `repaymentShare`, a lower `minIncome`, a longer tenure or a higher LTV than the LOS's own, even if the source says so | **Not capped.** The source's figure is the product's, and the rulesets still apply. A cap would be a business rule, so none was invented. Caps can already be written as ruleset rules today, scoped to the product |
| B-6 | Should penalties, grace periods, insurance or restructuring rules from another system change any calculation? | Recorded, shown and kept in snapshots, but not calculated with |
| B-12 | Should a draft be valued with Settings' haircuts while everything is internal (Node uses the built-in ones)? | As Node does ([CONSUMERS.md §4](CONSUMERS.md#4-one-inconsistency-found-and-corrected-one-left-for-a-decision)) |

The full register is [DECISIONS.md §2](DECISIONS.md#2-decisions-for-the-institution).

## 5. Evidence

- `tests/test_integrations_scenarios.py::test_d_…` checks that no category exists for credit policy, rulesets or approval workflows, so none can be imported. In that scenario the case still goes through the LOS's rules and its approval.
- `tests/test_integrations_units.py::test_the_monthly_budget_leaves_what_the_affordability_rule_says`, `…::test_a_product_without_a_list_of_its_own_allows_what_it_always_did`.
- `tests/test_integrations_flow.py::test_buyout_rules_from_the_lms_are_a_draft_with_its_own_approval`.
- The existing rules-engine tests (`tests/test_policy_rules.py`, `test_submission_rules.py`, `test_appraisal_rules.py`, `test_buyout_rules.py` and the parity suite) are unchanged and pass.
