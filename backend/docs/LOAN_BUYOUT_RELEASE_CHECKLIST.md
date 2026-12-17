# Loan buyouts: release checklist

What has to be true, in order, before applicants can use loan buyouts in production. Passing tests alone isn't enough: steps 1, 3, 5 and 6 need people.

Write a name and a date beside each step as it is done.

## 1. Decisions

- [ ] The credit department answered its questions in [LOAN_BUYOUT_OUTSTANDING_DECISIONS.md](LOAN_BUYOUT_OUTSTANDING_DECISIONS.md), in writing.
- [ ] The LMS owner answered the six questions in [LOAN_BUYOUT_LMS_INTEGRATION.md](LOAN_BUYOUT_LMS_INTEGRATION.md#for-the-lms-owner-to-confirm), or agreed to work by hand for now.
- [ ] Finance named who pays creditors, from which account, and who confirms.
- [ ] Legal agreed the wording applicants see.

## 2. Code

- [ ] The changes are reviewed and committed, with the owner's approval.
- [x] `tests/golden/fixtures/test_workflow_definition.json` was recorded again from Node after `src/config/roles.js` was committed. (17 December 2026, from `bd55b83`)
- [ ] CI is green, and the checks in [loan-buyouts.md](loan-buyouts.md#tests) pass on the commit being released.

**A merge to `main` deploys the Node version to production on Vercel.** It needs its own approval.

## 3. Move to Django

- [ ] The owner approved the cut-over, and [DEPLOY-CUTOVER.md](DEPLOY-CUTOVER.md) was followed to the end.
- [ ] The production-copy rehearsal passed on a sanitized copy of the real database.
- [ ] A backup was taken, and somebody restored it once as a test.
- [ ] Every route group, the worker and the schedule are on Django, and have run well for as long as the owner asked.
- [ ] Node's scheduler or cron job has been stopped for two days.

## 4. Set up, with the feature still off

- [ ] Roles: give `obligations.verify` to the people who check figures and letters. At least one person can verify, one other can approve, and two can pay out.
- [ ] Settings → Buyouts and clearance: enter the approved rules and save them.
- [ ] A second person, from the credit department, compares them with the written decisions and approves them.
- [ ] If the LMS is used: its methods are entered, and the connection was tried against the LMS **test** system with the cases in the integration document.
- [ ] The readiness page shows no blocking failure. If only the route check fails, set `LOS_PROBE_URL` to the proxy that splits the traffic. Never point it straight at Django, which would hide the fault it looks for.

## 5. Acceptance testing

- [ ] Every scenario in [LOAN_BUYOUT_UAT_SCENARIOS.md](LOAN_BUYOUT_UAT_SCENARIOS.md) was done on a staging copy by the people who will do the work, and signed.
- [ ] Staff have read [LOAN_BUYOUT_STAFF_GUIDE.md](LOAN_BUYOUT_STAFF_GUIDE.md).
- [ ] One full case was compared by hand: the split, the affordability and the LMS entries.

## 6. Switch on

- [ ] The owner approved the date, in writing.
- [ ] Start small: offer one purpose, for one product. Leave the others off.
- [ ] Settings → Buyouts and clearance → switch on, naming who authorised it. The system runs every check again and refuses if one fails.
- [ ] Follow the first case all the way to a settled loan before offering more.

## 7. The first weeks

| Look at | How often | What to look for |
|---|---|---|
| Settlements, in the menu | Daily | Overdue, failed or reversed payments; payments waiting for a second person; loans paid out but not booked |
| Administrators' notifications | Daily | "Loan buyouts are suspended" |
| Payments against the bank statement | Daily | Each confirmed payment is on the statement, once |
| LMS balances of settled own loans | Weekly | Closed, for the amount recorded |

## If something goes wrong

1. **Switch it off** in Settings → Buyouts and clearance. It takes effect at once: no new applications, and cases in progress keep every check.
2. **Finish or close open cases** in the normal way. Payments already confirmed stay recorded; one that came back is recorded as reversed.
3. **Going back to Node** is in [loan-buyouts.md](loan-buyouts.md#switching-on-and-rollback). Don't reverse the migrations: that deletes the records.
