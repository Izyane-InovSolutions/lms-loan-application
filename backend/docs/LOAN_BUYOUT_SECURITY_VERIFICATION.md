# Loan buyouts: security verification

What could go wrong with loans that settle others, what stops it, and the test that proves it. It is for security reviewers.

All checks are made by the server, and the most important ones again by the database. A hidden button protects nothing here.

## Threats and controls

Test files are in `backend/tests`. Names are shortened to the part that identifies the test.

| Threat | What stops it | Test |
|---|---|---|
| Opening somebody else's application, quotation or letter | Every read and change goes through the existing case visibility; an id from another case is "not found" | `test_buyout_security`: an applicant reaches only their own…, something from another case is never found… |
| Naming somebody else's loan to settle | Loans are found by confirmed contact *and* ID. Any other id gets the same refusal, whoever it belongs to. | `test_buyout_submission`: a loan that isn't the applicant's own…; `test_buyout_lms`: somebody else's LMS loan… |
| An agent looking up a person's loans by ID number | The list needs a confirmed contact, or an officer with the case open | `test_buyout_submission`: own loans need a confirmed contact… |
| A role doing more than it should | Each route names its permission; a test walks all of them with every permission | `test_buyout_security`: the lists above are every route, each route opens only to… |
| One person doing two steps | Starting and confirming a payment, entering and verifying a figure, asking and approving a change, recording and checking a booking, writing and approving rules all need two people, administrators included | `test_buyout_security`: whoever brought the case in…; `test_buyout_changes`: whoever asked, verified…; `test_buyout_rules`: rules change only when… |
| Sending a chosen amount or payee | Requests don't carry them. The server works both out from verified figures. | `test_buyout_payments`: the amounts are worked out here… |
| Paying twice | A key for each request, one payment in progress per creditor and one live top-up in the database, the case locked first | `test_buyout_security`: one payment is started however many ask, one confirmation counts… |
| Two applications settling one loan | A unique key on the loan | `test_buyout_security`: two applications for one loan… |
| Paying on old or changed figures | Figures run out; a changed split needs a new approval, and the applicant's agreement if they would get less | `test_buyout_changes` |
| Going around the checks with another backend, a script or the database prompt | A trigger refuses an approval, payout or booking of such a case unless the checks ran in the same transaction | `test_buyout_guard`: no statement moves such a case…, having checked one case… |
| Node approving a buyout as an ordinary loan | The same trigger, and the feature won't switch on while any route is answered by something else. It suspends itself if that changes. | `test_buyout_rules`: one route answered by another backend…, another backend answering later… |
| Forged evidence | A document never verifies itself: an officer records whom they spoke to, when and how. The same file, payment reference or account number used twice is stopped until somebody explains it. | `test_buyout_changes`: the same quotation…, an account number under another name…, one proof of payment… |
| Evidence replaced by a later file | Every upload has a name of its own in the store | `test_buyout_payments`: evidence with the same file name… |
| Harmful uploads | The type is read from the content; size limits; the existing virus scan; private storage | `test_buyout_verification`: only the allowed files…, a refused upload leaves neither… |
| Rewriting history | Reviews, assessments, payments and saved rules can't be changed or removed, by a trigger. An audit entry commits with its change or not at all. | `test_buyout_guard`: history, payments and saved rules…; `test_buyout_security`: the audit entry and the change… |
| Changing credit rules unnoticed | Drafts, a second approver, a version on every case, an audit entry with each changed field | `test_buyout_rules` |
| Leaking staff notes or bureau data | Applicants see no names, comments or failure reasons. People who only pay see no bureau data. Another branch's case isn't named. | `test_buyout_security`: the applicant sees their progress…, whoever only pays…; `test_buyout_changes`: another branch's case… |
| A credit score declining somebody whose accounts are still being looked at | The case is kept for an officer unless the rules say otherwise | `test_buyout_rules`: the automatic decline… |
| Personal data left behind | Exports include all of it, erasure removes it, the audit log holds no account numbers | `test_buyout_reports`: an export has what is held… |

## At the same moment

`test_buyout_security` and `test_buyout_guard` send simultaneous requests over separate database connections and check the stored rows afterwards: submissions, approvals, payments, confirmations, withdrawals, letter decisions, reapprovals, reopened approvals, bookings, LMS workers and decisions on the rules.

## Found and fixed while testing

| Found | Effect | Fix |
|---|---|---|
| Uploads were stored under their own file name | Two proofs both called `receipt.pdf` on one case replaced each other, and a refused upload removed the earlier one | A unique name for each upload |
| Two first submissions at once both tried to record the first version of the rules | One of them failed with a server error | One at a time |
| The LMS was asked for an ID without its slashes | Loans that only the LMS has would never have been found | Sent as the LMS holds it |
| An approver of a changed split couldn't open the case at the payout stage | A change could wait for ever where the rules name that role | The case opens to them while a change is waiting |
| A reopened approval's audit entry left out the terms it replaced | Harder to reconstruct | The terms are in the entry |

## What this doesn't cover

- **No outside penetration test** has been made.
- **The LOS can't tell a real letter from a good forgery.** It makes an officer check with the issuer and records that they say they did.
- **The LOS can't see the bank.** "Confirmed" means a second person checked the evidence.
- **An administrator of the database** can switch its triggers off. The readiness check and an hourly check notice it and keep the feature off.
- **Two people acting together** can defeat any two-person rule.
- **The live virus-scanner tests** need a scanner and are skipped without one.
