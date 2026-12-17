# Loan buyouts: completion matrix

Every requirement, where it is built, what proves it, and what is left. It is for the owner and for reviewers.

**State on 17 December 2026.** Nothing is committed, and the feature is switched off.

| Status | Meaning |
|---|---|
| **Done** | Built, and its tests pass |
| **Waiting** | Built as far as it can be. It needs somebody outside this work. |

Paths: server code is in `backend/`, tests in `backend/tests/` (the `test_buyout_` prefix is left out), pages in `src/`. Endpoints are listed in [loan-buyouts.md](loan-buyouts.md#api).

## Applicant

| Requirement | Server | Page | Tests | Status |
|---|---|---|---|---|
| Choose a purpose, by product | `applications/loan_purposes.py` | `components/application/LoanPurpose.jsx` | `submission` | Done |
| Settle our own loans | `own_loans.py` | same | `submission`, `lms` | Done |
| Settle loans elsewhere, several, or consolidate | `purpose_submission.py`, `buyouts.py` | same | `submission`, `rules` | Done |
| Report a non-performing account and send its letter | `non_performing.py`, `evidence.py` | same | `submission`, `verification` | Done |
| See the estimate, charges, split and affordability | `buyout_estimate.py`, `buyout_math.py` | `components/application/LoanEstimate.jsx` | `rules`, `math` | Done |
| Follow progress, answer requests, replace documents | `obligation_views.py`, `obligation_routes.py` | `components/application/MyObligations.jsx` | `security`, `verification` | Done |
| Accept or refuse a smaller top-up | `reapprovals.py` | same | `changes` | Done |
| Be told what happened | `obligation_notices.py` | existing notifications | `reports`, `payments` | Done |
| Amounts are never worked out only in the page | every amount comes from `buyout_math.py` | the pages show the server's figures | `payments` | Done |

## Staff

| Requirement | Server | Page | Tests | Status |
|---|---|---|---|---|
| See loans, accounts, letters, payments and history in the case | `obligation_views.py` | `admin/case/ObligationsPanel.jsx`, `ObligationLoans.jsx`, `ObligationMoney.jsx`, `ObligationParts.jsx` | `verification`, `payments` | Done |
| Verify quotations, balances and letters | `buyouts.py`, `non_performing.py` | `admin/case/obligationActions.js`, `ObligationDialog.jsx` | `verification` | Done |
| Compare with the bureau, keep its report unchanged | `non_performing.py` | same | `verification`, browser `10` | Done |
| Assess the risk of an account | `non_performing.py` | same | `rules`, `verification` | Done |
| Approve, with conditions | `obligations.py` | existing approval page | `payments` | Done |
| Ask for and decide a changed split; take an approval back | `reapprovals.py` | same | `changes` | Done |
| Pay, confirm, fail, reverse and reconcile | `settlements.py` | same | `payments`, `security` | Done |
| Book in the LMS, by machine or by hand | `lms_sync.py`, `booking.py` | same | `lms` | Done |
| Every action checked by the server | `core/roles.py`, each route | buttons follow the same permissions | `security` | Done |

## Settings

| Requirement | Server | Page | Tests | Status |
|---|---|---|---|---|
| Purposes, products, limits, documents, approvers | `loan_policy.py` | `admin/pages/LoanPoliciesTab.jsx`, `LoanPolicyForm.jsx` | `rules` | Done |
| Validity, treatment of accounts, affordability, messages, reminders, LMS | `loan_policy.py` | same | `rules`, `schedule`, `lms` | Done |
| A second person approves; every version kept and audited | `loan_policy.py`, migration `0003` | same | `rules`, `guard` | Done |
| A case keeps the rules it was filed under | `loan_policy.py` | shown in the case | `rules` | Done |
| Switching on only when it is safe | `activation.py` | same | `rules` | Done |
| The rules themselves | | | | **Waiting** for the credit department |

## Money, risk and control

| Requirement | Where | Tests | Status |
|---|---|---|---|
| Commitments taken off once, and only when the rules allow | `buyout_math.py` | `math`, `payments` | Done |
| Figures run out and are verified again | `buyouts.py`, `obligations.py` | `changes`, `verification` | Done |
| A top-up is never reduced silently | `reapprovals.py` | `changes` | Done |
| Creditors before the top-up; no payment twice | `settlements.py`, migration `0002` | `payments`, `security` | Done |
| Failed, partial and reversed payments | `settlements.py` | `payments` | Done |
| A payment instruction is never shown as money moved | `settlements.py`: "started" until a second person confirms with proof | `payments` | Done |
| Sending money through a payment provider | | | **Waiting**: none is connected |
| An account's classification alone never rejects anybody | `prescreen.py`, `non_performing.py` | `rules` | Done |
| Reading balances and loans from the LMS | `lms_sync.py`, `own_loans.py` | `lms`, against a simulator | **Waiting** for the LMS owner's answers and a test system |
| A lost or repeated LMS booking makes one loan | `lms_sync.py`, `booking.py` | `lms`, `guard` | Done against the simulator |
| No simulated bookings in production | the simulator is a test file, and no setting turns it on | | Done |
| Node can't approve, book or pay such a case | trigger in migration `0003` | `guard` | Done |
| Threats and simultaneous requests | [LOAN_BUYOUT_SECURITY_VERIFICATION.md](LOAN_BUYOUT_SECURITY_VERIFICATION.md) | `security`, `guard` | Done. No outside penetration test. |

## Reports, reminders and records

| Requirement | Server | Page | Tests | Status |
|---|---|---|---|---|
| Report with filters, paging and permissions | `reports/obligations.py` | `admin/pages/SettlementsPage.jsx`, with CSV export | `reports` | Done |
| Reminders, late payments and escalation | `obligation_schedule.py` | existing notifications | `schedule` | Done |
| Audit, privacy export and erasure | `core/audit.py`, `privacy/views.py` | existing pages | `security`, `reports` | Done |
| API documentation | `contract/openapi.django.yaml` | Swagger | `test_schema_contract.py`, `test_api_docs.py` | Done |

## The twenty scenarios

The server column is proven by tests that send real requests to a real database. The browser column is a whole loan through the real pages, server and database; it names the file in `tests/e2e/buyouts/`.

| # | Scenario | Server | Browser |
|---|---|---|---|
| 1 | Our own loan, no top-up | `submission`, `payments` | Passed (`02`) |
| 2 | Our own loan, with a top-up | `submission`, `lms` | Passed (`02`) |
| 3 | A loan elsewhere, no top-up | `submission`, `payments` | Passed (`02`) |
| 4 | A loan elsewhere, with a top-up | `payments`, `lms` | Passed (`02`) |
| 5 | Several loans | `submission` | Passed (`03`) |
| 6 | Consolidation | `rules` | Passed (`03`) |
| 7 | Clearing a non-performing account | `submission`, `verification` | Passed (`04`) |
| 8 | A rejected letter | `verification` | Passed (`04`) |
| 9 | An expired quotation | `payments`, `verification` | Passed (`04`) |
| 10 | A changed settlement amount | `changes` | Passed (`05`) |
| 11 | A failed payment | `payments` | Passed (`05`) |
| 12 | A partial payment | `payments` | Passed (`05`) |
| 13 | A reversed payment | `payments` | Passed (`05`) |
| 14 | The same confirmation twice | `payments`, `security` | Passed (`05`) |
| 15 | Two applications for one loan | `security` | Passed (`07`) |
| 16 | LMS booking fails after the settlements | `lms` | Passed (`06`) |
| 17 | The final top-up | `payments` | Passed (`02, 06`) |
| 18 | Staff without permission | `security` | Passed (`07`) |
| 19 | Going around the workflow | `guard`, `payments` | Passed (`07`) |
| 20 | Switching on while Node still answers | `rules` | Passed (`01`) |

## Waiting for others

- **Credit department, LMS owner, finance, legal and the owner:** [LOAN_BUYOUT_OUTSTANDING_DECISIONS.md](LOAN_BUYOUT_OUTSTANDING_DECISIONS.md).
- **Production:** [LOAN_BUYOUT_RELEASE_CHECKLIST.md](LOAN_BUYOUT_RELEASE_CHECKLIST.md). Passing tests doesn't make this ready for production.
