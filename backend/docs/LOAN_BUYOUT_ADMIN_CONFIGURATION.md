# Loan buyouts: a guide for administrators

How to set the rules for loans that settle other loans and for accounts reported on the credit report, how to switch them on, and how to switch them off. It is for people who hold **Change settings**.

Everything is in **Settings → Buyouts and clearance**. It works only on the Django backend.

> **The starting values are not approved policy.** They let the system run in a test. The credit department decides the real ones: the open questions are in [LOAN_BUYOUT_OUTSTANDING_DECISIONS.md](LOAN_BUYOUT_OUTSTANDING_DECISIONS.md).

## Before you start

**Two people who may change settings.** One writes the rules, another approves them. Nobody can approve their own.

**People for each step.** Set this under Team and Roles:

| Permission | At least | Note |
|---|---|---|
| Verify settlements and clearance letters | 1 | Only administrators hold it at first. Make a role for it, and don't give it to the people who bring cases in. |
| Approve or decline | 1 | |
| Send to the LMS and record payouts | 2 | One starts a payment, another confirms it |

## Set the rules

1. Open the sections you need, change the values, then fill in **What changes, and who asked for it**.
2. Press **Save as draft**. The rules in force don't change.
3. A second person opens the same page. It lists every rule that changes, with the old and new value.
4. They **Approve**, naming who authorised the rules (for example the credit committee and the date), or **Reject** with a reason.

There is one draft at a time, and saving again replaces it. Every version stays under **Versions**, with who wrote it and who approved it.

## What a change does to open cases

| Sections | Apply to |
|---|---|
| Loan purposes, Limits and quotations, Consolidation, Affordability, Reported accounts, Clearance letters, Payments to creditors | **New applications.** A case keeps the version it was filed under. |
| LMS, Messages to applicants, Reminders and escalation | **Every case**, at once |

The case's **Settlements** tab shows which version it follows. Someone who approves loans can move it to the rules in force with **Use the current rules**, with a reason, until it is recommended.

## The rules

### Loan purposes

For each purpose: whether it is offered, on which loan products (none chosen means every product), who may approve it (none chosen means anyone who may approve loans), and up to five supporting documents to ask for.

### Limits and quotations

| Rule | Starts as |
|---|---|
| Most loans one application can settle | 5 |
| Most of our own loans; most loans at other institutions | No separate limit |
| Days a quotation is good for, where it gives no expiry date | 30 |
| Days verified figures are good for | 30, and never past the quotation's own last day |
| Most a buyout without a top-up may leave over | K100 |
| Largest top-up, in kwacha and as a share of the loan | No limit |
| Settlement amounts must be confirmed with the creditor | Yes |

### Consolidation

| Rule | Starts as |
|---|---|
| Fewest loans a consolidation settles | 2 |
| A consolidation may include a top-up | No |

### Affordability

| Rule | Starts as | Know this |
|---|---|---|
| When a loan being settled stops counting as a commitment | Only once its creditor has been paid | With this, the applicant must afford the old and the new loans together, so **most buyouts will be refused**. The other choice, *Once its settlement figures are verified*, lets a loan be approved while the old ones are still owed. The creditors are then always paid first. This is the credit department's decision. |
| Which commitments count | What the applicant stated | The other choice uses the credit report's total when it is higher |

### Reported accounts

For each kind of account (in arrears, non-performing, written off, restructured), choose what it does. A product can have its own rules.

| Choice | Effect |
|---|---|
| Not looked at | None |
| Shown to the officer; doesn't hold approval | Information only |
| Holds approval until a letter is verified or an officer accepts the risk | The start value, except for *In arrears*, which isn't looked at |
| Holds approval until a clearance letter is verified | An officer's assessment isn't enough |
| Refuses approval while it is reported | Until a newer report shows it settled |

Also here: the smallest balance that counts (K0), the days before an account counts as in arrears (30), whether an account this loan settles needs a risk assessment as well (yes), and what happens when a reported account would lead to an automatic decline (an officer reviews the case first). None of these choices declines anybody by itself.

### Clearance letters

| Rule | Starts as |
|---|---|
| Days a letter is good for | 90 |
| Letters must be confirmed with the issuer | Yes |
| Largest file | 4,608 KB, which is also the most it can be |
| File types accepted | PDF, JPG, PNG |

### Payments to creditors

| Rule | Starts as |
|---|---|
| Days to start paying a creditor, from the accepted offer | 10 |
| Days to confirm a payment | 5 |
| Whoever confirmed a payment can't reconcile it | No. Whoever started it never can. |
| Who approves a split that changed after the approval | The same roles as for the loan purpose |

### LMS

| Rule | Starts as | Know this |
|---|---|---|
| LMS path that lists a borrower's loans; path that gives a loan's balance | Not used | Leave empty until the LMS owner confirms them ([the LMS contract](LOAN_BUYOUT_LMS_INTEGRATION.md)). Without them an officer records the figures and someone else verifies them. |
| Send the settlements with the booking | No | Only if the LMS accepts these fields |
| Book the new loan before the top-up is paid | When the LMS is connected | |
| Staff may record a booking they made in the LMS by hand | Yes | A second person checks it |

The connection itself is in Settings, under the LMS connection.

### Messages to applicants

Each message can be reworded or switched off. Words in curly brackets, such as `{institution}` and `{amount}`, are filled in for you; the form lists the ones each message may use. The starting texts are drafts for you to review.

### Reminders and escalation

Reminders to applicants and staff, and escalation, are off until you enter a number of days. Roles chosen for escalation are told about cases that stay open too long.

## Switch it on

Do this only after the steps in [LOAN_BUYOUT_RELEASE_CHECKLIST.md](LOAN_BUYOUT_RELEASE_CHECKLIST.md).

1. Press **Check if it can be switched on**. A cross stops it. An exclamation mark is only for you to know.
2. Fix what is marked and check again.
3. Press **Switch on** and say who authorised it.

| The check says | Do this |
|---|---|
| The rules are approved: failed | Save them and have a second person approve them |
| Enough people for the separate steps: failed | Give the named permission to more people |
| Every route is served by this backend: failed | Part of the traffic still goes to the old Node backend. It would treat a buyout as an ordinary loan. Whoever runs the servers has to finish the move first. **There is no way around this check, on purpose.** |
| The database keeps its own checks: failed | The database updates aren't complete |
| Background work runs, or Scheduled checks run: failed | The worker or the scheduler isn't running |
| The other backend runs no background work: failed | Stop the old backend's daily job |
| The LMS is connected: failed | Connect it, or change the LMS rules |

## If it says Suspended

The system checks itself every hour. If the old backend starts answering again, it stops taking new applications of this kind and tells the administrators. Cases in progress stay protected. Fix the cause named on the page, check again and switch it on again.

## Switch it off

Press **Switch off** and say why. New applicants see the ordinary form straight away. Cases already filed go on, with the same checks and the same rules.

## What is recorded

Saving, approving and rejecting rules, and switching on and off, are in the audit log with the person, the time and the reason. An approved version can't be edited or deleted, even in the database.
