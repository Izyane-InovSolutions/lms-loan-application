# Loan buyouts: decisions still needed

Every rule below works today with the value shown, and **none of these values has been approved by anybody**. The system won't switch the feature on until one person has saved the rules and another has approved them.

Unless a row says otherwise, the answer goes into Settings → Buyouts and clearance. No code changes.

## Credit department

| # | Question | Now | Why it matters |
|---|---|---|---|
| 1 | May a commitment come off before its creditor is paid? | No | Most buyout applicants can't afford the old and the new loan together, so most will fail until this is decided. If yes, the loan is still checked again on verified figures, and nothing but the creditors is paid first. |
| 2 | Use the bureau's total commitments when it is higher than what was stated? | No | Yes is stricter, and only works with a credit report on the case |
| 3 | What does each kind of reported account mean: ignore, show, clear, letter only, or refuse? | Delinquent: ignore. Non-performing, written off, restructured: clear | "Refuse" stops an approval until a newer report shows the account settled. No setting declines anybody by itself. |
| 4 | Should any product treat accounts differently? | No | |
| 5 | After how many days in arrears is an account delinquent, and from what balance does an account count? | 30 days; any balance, zero included | |
| 6 | Does automatic decline apply to these cases? | No, an officer decides | With "as usual", a low bureau score can decline somebody before their letter is read |
| 7 | How long are letters, quotations without an end date, and verified figures good for? | 90, 30 and 30 days | Out-of-date figures can't be approved or paid on |
| 8 | Must the creditor or issuer always confirm? | Yes | |
| 9 | How many loans may one application settle, in all and of each kind? | 5; no limit by kind | |
| 10 | How much may a buyout leave over, and how large may a top-up be? | K100; no limit | |
| 11 | How many loans make a consolidation, and may it include a top-up? | 2; no | |
| 12 | Who may approve each purpose, and a changed split? | Anyone who may approve loans, within their limits | |
| 13 | Must the person who reconciles also differ from the one who confirmed? | No, only from the one who started the payment | |
| 14 | How soon must creditors be paid and payments confirmed? | 10 and 5 days | Later ones are shown as overdue |
| 15 | Are reminders and escalations wanted, when and to whom? | Only one notice for each overdue payment | |
| 16 | Which extra documents does each purpose need? | None | |
| 17 | Are the messages to applicants right? | Drafts | Each can be reworded or switched off |
| 18 | Which charges come off before the top-up? | Those in the case's saved terms, and none until they are saved | The estimate shows the applicant the product's usual fee. An officer has to save the terms during the appraisal, or an exact-fit loan is refused at approval. **Needs a code change** to be anything else. |
| 19 | May an officer's written assessment stand in for a letter? | Yes under "clear", no under "letter only" | |

## LMS owner

The six questions in [LOAN_BUYOUT_LMS_INTEGRATION.md](LOAN_BUYOUT_LMS_INTEGRATION.md#for-the-lms-owner-to-confirm). The balance and loan list methods, and `referenceField`, matter most.

## Finance

| # | Question | Now |
|---|---|---|
| 1 | Who pays the creditors, and from which account? | Staff, at the bank, outside this system. It records each payment as external. |
| 2 | Will a payment provider be connected? | None is. Connecting one is separate work. |
| 3 | What counts as proof of payment and as the creditor's confirmation? | A file and a reference for each |
| 4 | How is a payment that came back posted? | Recorded as reversed, then paid again |

## Legal and data protection

| # | Question | Now |
|---|---|---|
| 1 | Is the applicant's consent to a smaller top-up worded well enough? | The figure and the time are kept as a consent |
| 2 | Do creditors' and issuers' contacts need their own notice or retention period? | Kept with the application and erased with it |

## Owner

| # | Decision | Now |
|---|---|---|
| 1 | Review and merge this work | Committed to `feat/django-backend` on 17 December 2026. Not reviewed or merged. A merge to `main` deploys production. |
| 2 | Move production to Django | Required first: the feature can't run while Node answers any route |
| 3 | Who holds `obligations.verify` | Administrators only |
| 4 | Date and people for acceptance testing | Not set |

Each answer should be written down with a name and a date. The approval note in Settings → Buyouts and clearance is the place for the credit department's.
