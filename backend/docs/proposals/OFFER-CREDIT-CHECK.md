# Offers: only a usable credit report completes the credit check (proposed)

**Status: PROPOSED on 15 December 2026. Not approved, not applied, not deployed.** This is
documentation only: no application code, test, API, migration or workflow behaviour has changed.

How to read it:

- **Sections 1 and 2** describe the system as it is today, and the risks found in it.
- **Sections 3 to 7** describe a proposed change. None of it is an approved requirement.
- **Section 8** lists six decisions the owner must make before any of it is built. Where a proposed
  point depends on one of them, it names the decision.

## 1. Existing behaviour

### How a case reaches an offer

| Route | What it checks about the credit bureau today |
|---|---|
| **Pre-approved partner case**: the `issue_offer` action | `issue_blocker` (`backend/workflow/case_view.py`) asks whether the case has *any* row in `crb_reports`. If not, it answers "The credit report isn't in yet: run the credit check first." |
| **Ordinary case**: an `approve` action in the case's workflow | Nothing. The checklist item "Credit bureau reviewed" (`src/config/stages.js`) is optional by default and ticked by hand. A workflow can make it required. |

No other route reaches an offer. The workflow rules only allow an offer after an approval
(`backend/workflow/definition.py`), and accepting a signed early offer also comes after the approval.

### When the pre-approved check applies

It applies only when a bureau is connected, the applicant holds an NRC, and the applicant consented to
the check. Otherwise it is skipped, and the offer can be issued with no credit report.

### What is stored after a credit check

| The bureau's answer | Stored? | `outcome` (`backend/applications/crb_outcome.py`) |
|---|---|---|
| A report about the applicant | Yes | `report` |
| A report about a different NRC | Yes | `identity_mismatch` |
| A report that names no NRC | Yes | `incomplete` |
| No report, with response code 109 or another code the bureau hasn't explained | Yes | `unconfirmed` |
| No report and no response code | Yes | `empty` |
| No report, with a code the bureau has confirmed to mean "no record" | Yes | `no_record`. No code is confirmed yet, so this can't occur today. |
| A failed request: refused, a fault, a time-out, an unreadable or completely empty answer | No. It is recorded as an event, an audit entry and an error report. | none |
| A report from sample data (the `demo` provider) | Yes | `report` |
| A report about the bureau's own test person (`testIdentity`) | Yes, outside production. Production refuses that setting. | `report` |

`outcome` is worked out when a report is read, and `GET /api/v1/applications/{id}/crb` returns it.
Nothing in the offer or approval rules reads it.

### Other checks

- **Pre-screening** uses only the bureau score. A missing score leaves that rule "not evaluated", which
  doesn't change the outcome, and the rule on the score is switched off by default.
- **Age of a report:** there is no limit. The case page asks for a new report after 24 hours, but only
  when credit staff open the case and the applicant consented.
- **Sample data:** nothing refuses the `demo` provider on a production deployment.
- **Node** has the same rule (`issueBlocker`, `api/_lib/workflow.js:625`). Today's rule, "the credit
  report is in", is also described in
  [the pre-approved loans design](../../../docs/superpowers/specs/2026-11-20-pre-approved-loans-design.md)
  and in `docs/SYSTEM-WALKTHROUGH.md` (check N11).

## 2. Identified risks

1. **An unusable answer counts as a completed check** on the pre-approved route. Code 109, an answer
   with no code and no report, a report about another NRC and a report that names no NRC are all
   stored, so each one lets the offer go out.
2. **Ordinary approvals never consult the bureau.** Whether anyone looked at the report depends on an
   optional tick.
3. **Without consent, the pre-approved route skips the check** and can issue the offer with no report.
4. **Sample data counts as a credit check**, and a deployment can be left on sample data in production.
5. **A report of any age counts.**
6. **Node keeps the same gaps** for as long as it serves the case actions.

## 3. Proposed rule

> The credit check is complete only when the latest stored answer is a usable report about the applicant.

The latest answer decides, read through `outcome_of`.

| Latest answer | `outcome` | Completes the check today (pre-approved route) | Proposed |
|---|---|---|---|
| Report about the applicant | `report` | Yes | **Yes** |
| Response code 109, or any code the bureau hasn't explained | `unconfirmed` | Yes | No: inconclusive |
| No code and no report | `empty` | Yes | No: inconclusive |
| Report for a different NRC | `identity_mismatch` | Yes | No: inconclusive |
| Report that names no NRC | `incomplete` | Yes | No: inconclusive |
| Bureau confirms it has no record | `no_record` | Yes | Depends on **decision 1** |
| Request failed | nothing stored | No, unless an older row exists | Pending. An older answer doesn't count unless it is the latest. |
| Not requested yet | nothing stored | No | Pending, as today |
| Report about the bureau's test person | `report` | Yes | No |
| Sample data | `report` | Yes | Depends on **decision 4** |
| No consent | nothing stored | The check is skipped | Depends on **decision 3** |

As today, the check doesn't apply when no bureau is connected or the applicant holds a passport.

A missing score alone doesn't make a report unusable. How scores are used doesn't change.

## 4. Proposed handling of cases

No new workflow state is needed, and no database migration.

### Pre-approved route (case in the start state, status `submitted`, stage `issue`)

| Check | What staff would see | What they could do |
|---|---|---|
| Complete | "Issue offer" is available, if nothing else blocks it. | Issue the offer. |
| Pending | "The credit report isn't in yet: run the credit check first." (today's message) | Run the check. |
| Inconclusive | "The credit bureau returned no usable report, so the credit check isn't complete. Run it again, or send the case to full review." | Run the check again, or use the existing "leave pre-approval" action, which moves the case from stage `issue` to `review`. |

Staff would move the case; the system wouldn't. A second request may return a report, and each
request is billable, so a person should choose.

### Ordinary route (subject to decision 2)

If the owner decides that approvals are held too, full review asks the same question. Otherwise
sending a 109 case to full review would remove the check.

| Check | `approve` | `recommend`, `reject` and every other action |
|---|---|---|
| Complete, or doesn't apply | Available, as today | No change |
| Pending or inconclusive | Held: "Approval waits for a usable credit report, or a recorded credit review." | No change |

**A recorded credit review** would be the manual path, and it is new. A credit officer records why the
case can go ahead without a usable report. It stores the person, the time, the reason and the bureau
answer it refers to. As proposed:

- It applies to that answer only. If the bureau is asked again, the new answer decides.
- Who may record it is **decision 5**. As recommended there, the person who records it can't approve the case.
- It shows in the case history and the audit log.
- It never makes the pre-approved route available. A case that needs it is a full-review case.

Ticking "Credit bureau reviewed" wouldn't count as this review. The tick needs no reason, and each
workflow can remove it.

### Transitions affected

| From | Action | To | Proposed change |
|---|---|---|---|
| Start state, stage `issue` | `issue_offer` | Offer | Refused (409) unless the check is complete |
| Start state, stage `issue` | `leave_pre_approval` | Same state, stage `review` | None; it becomes the path for inconclusive cases |
| Any state with `approve` | `approve` | Offer, or the next state | Refused (409 `approval_held`) while the hold applies (decision 2) |
| Same | new `record_credit_review` | Same state | New; removes the hold for that answer (decisions 2 and 5) |
| Offer and later | all | all | None. Offers already made are not reopened. |

## 5. Proposed implementation

1. One function decides `complete`, `pending`, `inconclusive` or `not_applicable` from the latest
   stored answer, using `outcome_of`. The credit report endpoint and the offer rules then can't disagree.
2. `issue_blocker` uses it instead of looking for any row.
3. If decision 2 is approved, the approval hold (`appraisal_for` and `decision` in `backend/workflow`)
   includes it. The case page already shows that hold.
4. `record_credit_review` is added to the case actions, with its record in the case's existing
   `checks` field.
5. The case page gets a form for the review, and shows who recorded it.
6. It is listed as an approved difference from Node in `docs/coverage/README.md`, and the contract is
   updated. So are the pre-approved loans design and the walkthrough's check N11.

Because the outcome is worked out when it is read, reports stored before the change are covered too.
If the bureau later confirms what 109 means, adding the code to `NO_RECORD_CODES` reclassifies them.

## 6. Proposed tests

Each rule test would also be run once with its rule removed, to prove it fails.

| Area | Test |
|---|---|
| Rule | Every row of the table in section 3, one case each. |
| Rule | A report followed by a 109 is inconclusive; a 109 followed by a report is complete. |
| Pre-approved | `issue_offer` is refused for 109, no-code, mismatch and no-NRC answers. No offer, email or appraisal is created. |
| Pre-approved | A failed request leaves the case pending, with today's message. |
| Pre-approved | A usable report still allows the offer. An inconclusive case can leave for full review. |
| Pre-approved | Administrators are refused too. |
| Ordinary | `approve` is held for each unusable answer and for no answer. `recommend` and `reject` still work. |
| Ordinary | Single-step approval, and the older `decide` and `recommend` requests, are held in the same way. |
| Review | It needs a reason and the right permission, and the same person can't also approve. |
| Review | It removes the hold. A newer bureau answer brings the hold back. It doesn't enable `issue_offer`. |
| Review | It appears in the case history and the audit log. |
| Doesn't apply | Passport holder, and no bureau connected: no hold, as today. |
| Old data | A row written by Node is classified in the same way. |
| Compatibility | `parity/tests/test_case_pre_approval.py`, `test_workflow_refusals.py`, `test_case_work.py` and `tests/preApproval.test.js` still pass, apart from listed differences. |
| Case page | The messages, the blocked buttons and the review form, for each state. |

No test needs a live bureau request. Answers come from the local bureau the existing tests use.

## 7. Before it could go live

- **Count the open cases it would hold.** The count is read-only and grouped by latest outcome. Until
  the bureau explains 109, every applicant who gets that answer would need a recorded review.
- **Node.** While Node serves the case actions, its gaps stay open. Either move those routes to Django
  first, or approve the matching Node change. Node doesn't have the `outcome` field, so it would need it.
- **Going back.** Remove the change. The stored reviews stay in `checks`, and nothing else reads them.

## 8. Decisions requiring the owner's approval

None of these is decided. Each recommendation is only a suggestion, and nothing in sections 3 to 7 is
built until the owner has decided all six.

1. **Confirmed no-record.** When the bureau confirms it has no record of a person, should that complete
   the check? *Recommended:* no; full review with a recorded credit review, as for an inconclusive
   answer. A person new to credit isn't a bad risk by that fact alone, but nobody has checked their
   debts either.
2. **The ordinary route.** Should `approve` be held as well? *Recommended:* yes. Without it, the rule
   covers only pre-approved cases.
3. **No consent.** If the applicant refused the credit check, should the pre-approved route still skip
   it? *Recommended:* no; treat the check as pending, so the case goes to full review.
4. **Sample data.** Should sample reports stop counting on a production deployment? *Recommended:* yes.
5. **Who records a credit review.** *Recommended:* anyone with `cases.recommend`, never the person who
   approves the case.
6. **Age of a report.** Should a report expire for this check? *Recommended:* yes, as a separate change,
   once credit policy has chosen the number of days.
