# Loan buyouts and non-performing accounts

How an application can settle other loans, how an applicant with a non-performing account applies with a clearance letter, and how the money is paid and recorded.

- **It starts switched off.** While it is off, every application is taken exactly as before.
- **It is Django only.** Node has none of these endpoints, so it can be switched on only while Django answers *every* route and runs the background work ([Switching on](#switching-on-and-rollback)). The system checks this itself.
- **It moves no money.** It works out what is due, records each payment and holds the case until the payment is confirmed. The bank transfer itself is made outside this system, as payouts are today.
- **Its rules are starting points.** Nobody has approved them. See [LOAN_BUYOUT_OUTSTANDING_DECISIONS.md](LOAN_BUYOUT_OUTSTANDING_DECISIONS.md).

This is the technical guide. The others:

| For | Document |
|---|---|
| Applicants, and those who help them | [LOAN_BUYOUT_USER_GUIDE.md](LOAN_BUYOUT_USER_GUIDE.md) |
| Officers, verifiers, approvers and payers | [LOAN_BUYOUT_STAFF_GUIDE.md](LOAN_BUYOUT_STAFF_GUIDE.md) |
| Administrators | [LOAN_BUYOUT_ADMIN_CONFIGURATION.md](LOAN_BUYOUT_ADMIN_CONFIGURATION.md) |
| The LMS owner | [LOAN_BUYOUT_LMS_INTEGRATION.md](LOAN_BUYOUT_LMS_INTEGRATION.md) |
| Security reviewers | [LOAN_BUYOUT_SECURITY_VERIFICATION.md](LOAN_BUYOUT_SECURITY_VERIFICATION.md) |
| Acceptance testers | [LOAN_BUYOUT_UAT_SCENARIOS.md](LOAN_BUYOUT_UAT_SCENARIOS.md) |
| Whoever releases it | [LOAN_BUYOUT_RELEASE_CHECKLIST.md](LOAN_BUYOUT_RELEASE_CHECKLIST.md) |
| What is built, and where | [LOAN_BUYOUT_COMPLETION_MATRIX.md](LOAN_BUYOUT_COMPLETION_MATRIX.md) |

## Loan purposes

A loan purpose is stored in `application_purposes`. An application without a row there is a normal loan, so existing applications need no change.

| Purpose | What it is for | What the applicant must send |
|---|---|---|
| `NORMAL_LOAN` | A loan paid to the applicant | Nothing extra |
| `INTERNAL_LOAN_BUYOUT` | Settles one or more loans with us | Which of their own loans |
| `EXTERNAL_LOAN_BUYOUT` | Settles loans at other institutions | Each loan's details and a settlement quotation |
| `BUYOUT_WITH_TOPUP` | Settles either kind, and pays the rest to the applicant | As above, for each loan |
| `LOAN_CONSOLIDATION` | Combines at least two loans of either kind into one | As above, for each loan |
| `NON_PERFORMING_ACCOUNT_CLEARANCE` | The credit report still shows an account the applicant has settled | Each account's details. A clearance letter can come with it or later. |
| `NON_PERFORMING_ACCOUNT_BUYOUT` | Settles an account the credit report shows as non-performing | The account's details and a settlement quotation |

- The purpose is the optional `purpose` object in `POST /api/v1/applications`. Each purpose can be switched off, or limited to some loan products.
- Any purpose but a normal loan skips the pre-approval route and always gets the full review.
- An officer holding the case can change the purpose until it is recommended or decided. They give a reason, which is audited, and the applicant is told. Loans that don't fit the new purpose must be taken off first.

## The workflow

There is no separate workflow. A buyout is an ordinary application that is also held at four points:

| Point | What it waits for |
|---|---|
| Approval, and issuing a pre-approved offer | Every loan's settlement figures verified; every bureau account cleared, assessed or being settled; the amount fits; the loan is affordable |
| Booking in the LMS | Every creditor paid, because the LMS pays a loan out whole |
| Payout | Every creditor paid, the loan booked where the rules ask for it, then the top-up paid |
| Withdrawing, declining or sending back | No payment started or confirmed. Record it as failed or reversed first. |

`GET /api/v1/applications/{id}/obligations` gives everything the case still waits for, who has to act, and these stages:

`APPLICATION_SUBMITTED` → `BUYOUT_INFORMATION_VERIFIED` → `CLEARANCE_DOCUMENTS_VERIFIED` → `CREDIT_ASSESSMENT_COMPLETED` → `APPROVED` → `SETTLEMENT_INITIATED` → `SETTLEMENT_CONFIRMED` → `EXISTING_FACILITY_UPDATED` → `NEW_LOAN_BOOKED` → `TOP_UP_DISBURSED`

The stages are worked out from the records each time, so they can't disagree with them. Payments that failed, were reversed or fell short are listed under `needsReconciliation` until the whole amount has been paid.

### External buyout

1. The applicant states the loan: institution, its contact details, account number, original amount, balance, monthly repayment, months left and settlement amount. They upload the settlement quotation with its issue date and any expiry date.
2. A verification officer checks the quotation with the institution, enters the confirmed figures and records how, when and with whom they checked.
3. The case is assessed, recommended and approved as usual, using the confirmed figures only.
4. Once the offer is accepted, someone records the payment to the institution and uploads the proof of payment and the institution's confirmation.
5. A second person confirms the payment.
6. Someone who didn't start the payment records the accounting reference. Only then is the loan marked settled.

**Figures run out.** Verified figures are good until the quotation's last day or `verificationDays` after they were verified, whichever comes first. After that nothing is approved or paid on them, not even the rest of a part-paid loan, until new ones are verified. A quotation without an expiry date is good for 30 days (`quotationDays`). Every amount a loan ever had stays in its history, with who confirmed it and how.

### When a settlement amount changes after the approval

An approval is of one split: so much to each creditor, so much in charges, the rest to the applicant. If newly verified figures change it, nothing more is paid until the change has been dealt with. The approved amount never changes by itself, and a top-up is never quietly reduced.

| The change | What it takes |
|---|---|
| The loan still covers everything, and the applicant gets the same or more | Someone asks for the new split to be approved; a different person who may decide the case approves it |
| The applicant gets less | The same, and then the applicant accepts. Their answer is kept as a consent. If they refuse, nothing is paid. |
| The loan no longer covers the settlements, or breaks a limit | It can't be approved as it stands. Get other figures, or take the approval back and approve another amount. |
| A part payment was made, and the rest has grown beyond the loan | Agree another figure with the creditor, or record the payment as reversed once the money is back, then take the approval back |

**Taking an approval back** returns the case to the approval stage. The old offer no longer counts and stays on file as replaced. It is refused once a payment has been started or the loan may be in the LMS.

### Internal buyout

- **Finding the loans:** the applicant chooses from their own paid-out loans. We find them by the contact they confirmed *and* the ID number on the application (for a business, the same company too). Any other loan is refused, whoever it belongs to.
- **Figures:** this system doesn't hold loan balances; the LMS does. With `lms.balanceMethod` set, the figures are read from the LMS. Without it, an officer records what the LMS shows, and someone else checks the LMS again. The applicant can never enter or change them.
- **One buyout at a time:** the database refuses a second open application settling the same loan.
- **Closing the old loan:** this needs a confirmed payment, an accounting reference and, with `lms.balanceMethod` set, a zero balance in the LMS. The old application keeps its own status, `disbursed`, and gets a line in its history. The LMS stays the record of its balance.

### Non-performing accounts

When a credit report arrives, each account the rules want followed is copied to the case. Accounts are told apart as delinquent (in arrears), non-performing, written off and restructured. What each means is set for the workspace and, where it differs, for a product:

| Treatment | Effect |
|---|---|
| `ignore` | Not followed |
| `flag` | Shown to the officer. It holds nothing. |
| `clear` | Approval waits for a verified letter or an officer's assessment |
| `letter` | Approval waits for a verified letter. An assessment isn't enough. |
| `refuse` | Approval waits until a newer report shows the account settled |

No treatment rejects an application. The automatic decline by credit score leaves these cases to an officer, unless `automaticDecline` is `as_usual`.

| On the case, with the treatment `clear` | What happens |
|---|---|
| No such account | Nothing. The application continues as normal. |
| An account and no letter | Flagged, and the applicant is told. Approval waits for a verified letter or an officer's assessment. |
| A letter not yet verified | Approval waits for a verification officer. |
| A verified letter | The account no longer holds the case. Every other check and approval still applies. |
| The loan settles the account | Approval waits for a verified quotation, the creditor's acceptance and an officer's risk assessment. |

An account is cleared in one of three ways: a verified letter, an officer's written assessment that the risk is acceptable, or a later credit report showing it performing or settled. An account that is simply missing from a later report isn't cleared.

The stored credit report is never changed. The case keeps the account as first reported, and beside it how the latest report shows it.

**The bureau doesn't name the lender.** Its report gives a sector and a masked account number. The institution's name comes from the applicant or the officer. An account the applicant declared is matched to the bureau's by its masked number.

### Clearance letters

| Status | Meaning |
|---|---|
| `PENDING_VERIFICATION` | Uploaded, not yet checked |
| `VERIFIED` | Confirmed with the issuer |
| `REJECTED` | Not accepted. A new letter is needed. |
| `MORE_INFORMATION_REQUIRED` | Incomplete or unclear. A new letter is needed. |
| `EXPIRED` | Too old: more than 90 days after its date (`validityDays`). A verified letter expires by itself. |

- **Verifying** needs a comment and the way the issuer confirmed it: phone, email, visit, portal or in writing, plus the contact and date. A letterhead or a stamp is not enough.
- **Replacing** is possible until the letter is verified. Earlier letters stay on file with their decisions.
- **Files** can be PDF, JPEG or PNG, up to 4,608 KB. The policy can lower that limit or drop a type. They go through the existing upload checks and private storage, and only people who can open the case can open them.

## Calculations

All sums are in `applications/buyout_math.py`. They use decimals, rounded half up to the ngwee. Previews, approval and payments all call the same functions.

### What the applicant receives

> Additional funds = loan amount − verified settlements − charges

For a loan of K100,000 that settles K65,000 and has K1,500 in charges, the top-up is K33,500.

- **Charges** are those in the case's saved terms: fees, insurance and anything else agreed there. Until terms are saved nothing is deducted. The case then shows the product's usual charges beside the split (`usualCharges`), and approval of a loan that fits only with them is refused with `terms_needed`. Terms are saved at the appraisal stage.
- **Too little:** a loan that doesn't cover the settlements and charges can't be approved.
- **Too much:** a buyout without a top-up can leave at most K100 (`surplusAllowance`). Above that, the officer lends less or changes the purpose.
- **Top-up limit:** `maximumTopUp`, unset by default. The product's own minimum and maximum always apply to the whole loan.

### Affordability

The product's existing rule is unchanged: the monthly repayment must fit within its share of income, less other commitments. Only the commitments differ.

1. Start with the commitments the applicant stated. With `commitmentsFrom` set to `higher_of_stated_and_bureau`, use the bureau's total if it is higher.
2. If that is less than the repayments on the loans being settled, use those instead, so a loan the applicant left out is never subtracted without first being added.
3. Take off each loan's repayment once, and only when its settlement is confirmed. With `provisionalTreatment` set to `after_verification`, it comes off once its figures are verified.

| Loan being settled | Treatment | Still counted as a commitment? |
|---|---|---|
| Not paid yet | `counted` | Yes |
| Verified, and the policy allows it | `provisional` | No |
| Payment confirmed | `settled` | No |

**The default is strict.** Until the credit department allows the provisional treatment, the applicant must be able to afford the new loan and the old ones together, which most buyout applicants can't.

With the provisional treatment on, the check at submission uses the figures as stated, because nothing is verified yet. Approval works it out again with verified figures only.

**Five views of the same sum** are shown to staff, so nobody takes a hoped-for figure for a real one:

| View | Commitments it takes off |
|---|---|
| The rules' own answer | As the rules say. This one decides. |
| `current` | None |
| `projected` | Every loan being settled, if all goes well |
| `verified` | Those with verified figures |
| `actual` | Those really paid and confirmed |

If the rules' answer passes and `actual` doesn't yet, the result is marked `conditional`: the loan is affordable only once the creditors are paid, and the payment order below enforces that.

The assessments made at submission, approval and reapproval are kept in `affordability_assessments` with their inputs, the treatment of each loan, the reasons and the policy used, so each can be reproduced. Approval is refused if the result fails.

## Payments

| Status | Meaning |
|---|---|
| `initiated` | Recorded by one person, waiting for another |
| `confirmed` | The beneficiary received the whole amount |
| `partial` | The creditor received part. A new payment covers the rest. |
| `failed` | It didn't go through |
| `reversed` | It came back after it was confirmed |

A payment is also shown by its stage: pending, initiated, awaiting confirmation, confirmed in part or in full, failed, reversed or reconciled. `initiated` says only that somebody was told to pay: money counts as moved once a second person has confirmed it.

- **The server sets the amount and the beneficiary.** The request says only which loan, or that it is the top-up.
- **No duplicates:** each request carries an `idempotencyKey`, and sending it again returns the same payment. The database also allows one payment in progress for each creditor, and one live top-up for each case.
- **Confirming** needs a different person, the bank or LMS reference, the date and the proof of payment. An external creditor must also have confirmed in writing.
- **Evidence used twice:** the same file or payment reference on another payment is refused until someone gives a reason, which is kept.
- **Order:** the top-up can't start until every creditor is paid in full, the figures and split are as approved and, where the rules ask for it, the new loan is booked in the LMS. The buyout part is never paid to the applicant.

### When a payment goes wrong

| What happened | What to do | What the system does |
|---|---|---|
| It never left | Record it as failed, with the reason | Keeps the record and lets a new payment start |
| The creditor got less | Confirm the amount received | Marks it `partial`. The next payment is for the rest. |
| It came back | Record it as reversed, with the reason | Reopens the old loan if it was marked settled. The top-up and payout wait again. |
| It came back after payout | Record it as reversed, then pay again | Accepts a new payment on the paid-out case |
| The top-up arrived short | Record it as failed and start it again | Refuses a partial top-up |
| The LMS reports a payout we haven't confirmed | Check it with the LMS | Leaves the case where it is and alerts the people who pay loans out |

Failed, reversed and short payments are never deleted. They stay in the report of failed payments until the amount is paid.

## Who can do what

| Action | Permission | Never by |
|---|---|---|
| Change the purpose, add or remove a loan, record LMS figures, assess an account's risk | `cases.work`, holding the case | |
| Upload a quotation, record LMS figures at payout | `cases.disburse`, holding the case | |
| Verify a settlement or a clearance letter | `obligations.verify` (new) | Whoever entered or uploaded it, brought the case in or recommended it |
| Approve | `cases.decide`, as before | Also whoever verified or assessed anything on the case |
| Start a payment, add evidence | `cases.disburse` | |
| Confirm a payment, close the old loan | `cases.disburse` | Whoever started the payment, brought the case in or recommended it |
| Ask for a changed split to be approved | `cases.work` or `cases.disburse` | |
| Approve a changed split | `cases.decide`, within the person's limits | Whoever asked, verified the figures, brought the case in or recommended it |
| Take an approval back, move a case to the current rules | `cases.decide` | |
| Record an LMS booking | `cases.disburse` | |
| Check an LMS booking | `cases.disburse` | Whoever recorded it |
| Write these rules, switch the feature on or off | `settings.manage` | |
| Approve the rules | `settings.manage` | Whoever wrote them |

- **Nobody but administrators holds `obligations.verify` at first.** Approvers don't get it with their role. Give it to a role on the Roles page.
- Verification officers can open every case with a loan being settled or a bureau account, at any stage and within their branch rules.
- Administrators are held to the "never by" column too.
- People who only pay loans out see the loans and payments, but no bureau data, affordability or reviews.
- Applicants see their own applications only. They see no officer's name or comment, no bureau status and no payment evidence.

## Configuration

The setting is `loanPurposes`. [LOAN_BUYOUT_ADMIN_CONFIGURATION.md](LOAN_BUYOUT_ADMIN_CONFIGURATION.md) explains it for administrators; this is the reference.

**How rules change.** `PUT /settings/loanPurposes` saves a draft. A different person approves or rejects it. Approving makes it the version in force and keeps every earlier one.

**Which cases a change applies to.** A case keeps the version it was filed under, so new credit rules don't touch cases in progress. Someone who may decide cases can move one to the current rules, with a reason, until it is recommended. The sections `lms`, `notices` and `reminders` are about running the system, and always follow the rules in force.

| Key | Default | What it does |
|---|---|---|
| `purposes.<PURPOSE>.enabled`, `.products` | `true`, `[]` | Offers the purpose, for these products. Empty means all. |
| `purposes.<PURPOSE>.approverRoles` | `[]` | Who may approve it. Empty means anyone who may approve loans. |
| `purposes.<PURPOSE>.documents` | `[]` | Up to five documents to send with each loan or account |
| `buyouts.maximumLoans`, `maximumInternalLoans`, `maximumExternalLoans` | `5`, none, none | The most loans one application settles |
| `buyouts.quotationDays` | `30` | How long a quotation without an expiry date is good for |
| `buyouts.verificationDays` | `30` | How long verified figures are good for. Null means as long as the quotation. |
| `buyouts.surplusAllowance` | `100` | What a buyout without a top-up may leave over, in kwacha |
| `buyouts.maximumTopUp`, `maximumTopUpShare` | none | The largest top-up, in kwacha and as a percentage of the loan |
| `buyouts.requireCreditorConfirmation` | `true` | Asks for the creditor's own confirmation of the figures and of the payment |
| `consolidation.minimumLoans`, `allowTopUp` | `2`, `false` | What counts as a consolidation, and whether it can include a top-up |
| `affordability.provisionalTreatment` | `none` | `after_verification` takes a commitment off before it is paid |
| `affordability.commitmentsFrom` | `stated` | `higher_of_stated_and_bureau` uses the bureau's total if it is higher |
| `nonPerforming.treatment.<CATEGORY>` | `ignore` for delinquent, else `clear` | What a reported account means ([above](#non-performing-accounts)) |
| `nonPerforming.products.<PRODUCT>` | none | Other treatments for one product |
| `nonPerforming.minimumBalance`, `delinquentAfterDays` | `0`, `30` | Which accounts count |
| `nonPerforming.assessBuyouts` | `true` | Asks for a risk assessment when the loan settles such an account |
| `nonPerforming.automaticDecline` | `manual_review` | `as_usual` lets the credit rules decline these cases by themselves |
| `clearanceLetters.validityDays`, `requireIssuerConfirmation`, `maximumFileKb`, `fileTypes` | `90`, `true`, `4608`, PDF, JPEG and PNG | What letter is accepted |
| `settlements.startWithinDays`, `confirmWithinDays` | `10`, `5` | When a payment counts as overdue |
| `settlements.separateReconciler` | `false` | Whoever confirmed a payment can't reconcile it either |
| `settlements.reapprovalRoles` | `[]` | Who may approve a changed split |
| `lms.loansMethod`, `balanceMethod`, `sendSplit`, `bookBeforeTopUp`, `manualBooking` | empty, empty, `false`, `when_connected`, `true` | [LOAN_BUYOUT_LMS_INTEGRATION.md](LOAN_BUYOUT_LMS_INTEGRATION.md) |
| `notices.<NOTICE>` | on | The messages to the applicant |
| `reminders.applicantEveryDays`, `applicantMost` | none, `3` | Reminders of what the applicant still has to send |
| `reminders.staffAfterDays`, `escalateAfterDays`, `escalateToRoles` | none | Reminders to staff, and who is told when something stays open |

`enabled` and `suspended` aren't part of the rules: see [Switching on](#switching-on-and-rollback).

## API

Requests, answers, permissions and errors are in `contract/openapi.django.yaml` and in Swagger. That file has 38 operations that only Django has; all but one (`GET /applications/{id}/crb`) are for this feature. (The 45 for configuration from other systems are in `contract/openapi.integrations.yaml`: [integrations/README.md](integrations/README.md).) Paths start with `/api/v1`.

| Endpoint | Purpose |
|---|---|
| `GET /loan-purposes` | The purposes on offer for each product, with their limits and documents |
| `POST /loan-purposes/estimate` | The sums while an application is filled in. It stores and promises nothing. |
| `GET /own-loans` | The applicant's own loans that can be settled |
| `POST /applications` | Existing. Takes an optional `purpose`. |
| `GET /me/applications/{id}/obligations` | The applicant's view: where things stand and what is needed |
| `POST /me/applications/{id}/buyouts/{buyoutId}/quotation` | The applicant sends a new quotation |
| `POST /me/applications/{id}/non-performing-accounts/{accountId}/letters` | The applicant sends a clearance letter |
| `POST /me/applications/{id}/reapprovals/{reapprovalId}/answer` | The applicant accepts or refuses a smaller top-up |
| `GET /applications/{id}/obligations` | The staff view: loans, accounts, letters, payments, sums, conditions and history |
| `GET /applications/{id}/own-loans` | The applicant's own loans an officer can add |
| `PUT /applications/{id}/purpose` | Changes the purpose |
| `POST /applications/{id}/policy` | Moves the case to the current rules |
| `POST /applications/{id}/buyouts` and `…/{buyoutId}/quotation`, `figures` (PUT), `decision`, `release`, `close` | Adds a loan, adds its quotation, records LMS figures, verifies, takes it off, closes it |
| `POST /applications/{id}/non-performing-accounts` and `…/{accountId}/letters`, `assessment` | Adds an account or reads the stored report again, adds a letter, assesses the risk |
| `POST /applications/{id}/clearance-letters/{letterId}/decision` | Verifies or refuses a letter |
| `GET /applications/{id}/affordability` | Previews the sums for an amount and tenure |
| `POST /applications/{id}/settlements` and `…/{settlementId}/documents`, `confirm`, `fail`, `reconcile` | Starts a payment, adds evidence, confirms it, records a failure or reversal, reconciles a top-up |
| `POST /applications/{id}/reapprovals` and `…/{reapprovalId}/decision` | Asks for a changed split to be approved, decides it |
| `POST /applications/{id}/reopen-approval` | Takes an approval back |
| `POST /applications/{id}/lms/bookings` and `…/{bookingId}/decision` | Records a booking made by hand, checks it |
| `GET`, `PUT /settings/loanPurposes` | The rules in force, the draft and the history; saves a draft |
| `POST /settings/loanPurposes/versions/{version}/decision` | Approves or rejects the draft |
| `GET /settings/loanPurposes/readiness`, `POST …/activation` | Checks whether it can be switched on; switches it on or off |
| `GET /reports/obligations` | The report |

A request to submit an external buyout carries this, with the quotation uploaded to the draft under the slot `buyout.0.quotation`. Clearance letters use `npa.0.letter`, and extra documents `buyout.0.support0` or `npa.0.support0`.

```json
{"purpose": {"type": "EXTERNAL_LOAN_BUYOUT", "loans": [{
  "kind": "external", "institution": "Example Bank", "accountReference": "0012345678",
  "contact": {"phone": "+260211000000"}, "originalAmount": 40000, "outstandingBalance": 26000,
  "settlementAmount": 25500, "monthlyRepayment": 2100, "remainingTenure": 14,
  "quotationIssuedOn": "2026-12-01", "quotationExpiresOn": "2026-12-31"}]}}
```

## Database

Two migrations, `db/0002_loan_buyouts` and `db/0003_buyout_controls`, add eleven tables. No column of an existing table changes. `applications` gets one trigger, which looks only at cases that settle loans or have a reported account. Both can be reversed, which drops these tables and everything in them; 0003 refuses while a case uses something only it knows.

| Table | Holds |
|---|---|
| `application_purposes` | The purpose, the income and commitments as stated, and the version of the rules |
| `non_performing_accounts` | Each account as first reported, how the latest report shows it, and the risk assessment |
| `clearance_letters` | Each letter, its document, status and decision |
| `loan_buyouts` | Each loan being settled: as stated, as recorded from the LMS and as verified |
| `loan_settlements` | Each payment to a creditor or the applicant |
| `obligation_reviews` | Every decision, with its comments and how it was confirmed |
| `affordability_assessments` | The sums behind each submission, approval and reapproval |
| `loan_policy_versions` | Every version of the rules, who wrote it and who approved it |
| `loan_reapprovals` | Each changed split, who asked, who decided and what the applicant answered |
| `lms_manual_bookings` | Bookings made by hand, and who checked them |
| `obligation_reminders` | What is waiting, and when somebody was last reminded |

**What the database itself refuses**, whoever asks:

- two active buyouts of one loan, two payments in progress to one creditor, two live top-ups, a repeated payment key, an LMS number on two bookings;
- a negative amount, more confirmed than was due, a verified loan without a verifier or an amount;
- approving, paying out or booking such a case in a transaction that hasn't made the checks, and closing one with a payment on it;
- changing or removing a review, an assessment or a saved version, or turning a payment into another one.

Every change locks the application's row first.

**Privacy:** a customer's data export includes these records under `loanBuyouts`. Erasing an application deletes them with it.

## Audit, notices and report

- **Audit log:** every change is written in the same transaction as the change, with who, when and what it was before and after. Account numbers and contact details are left out, because the log outlives an erased application. The actions are `application.purpose_changed`, `buyout_added`, `buyout_released`, `quotation_uploaded`, `settlement_figures_recorded`, `settlement_verification`, `bureau_account_added`, `bureau_accounts_checked`, `bureau_account_assessed`, `clearance_letter_uploaded`, `clearance_letter_replaced`, `clearance_letter_verification`, `settlement_started`, `settlement_evidence_added`, `settlement_confirmed`, `settlement_failed`, `settlement_reversed`, `facility_settled`, `top_up_paid`, `top_up_reconciled`, `policy_changed`, `split_reapproval_asked`, `split_reapproval_decided`, `split_reapproval_answered`, `approval_reopened`, `lms_booking_recorded`, `lms_booking_confirmed` and `lms_booking_rejected`. Changes of the rules are `settings.loan_policy_drafted`, `loan_policy_approved`, `loan_policy_rejected`, `loan_purposes_on`, `loan_purposes_off` and `loan_purposes_suspended`.
- **Applicants** are told when a letter or quotation is needed, verified or refused, when the buyout is approved, and when a payment is started, confirmed or delayed, including the top-up.
- **Staff** are told when something waits for verification, when it is decided, when a payment needs confirming, and when one is confirmed or goes wrong.
- **Schedule:** the task `los.maintenance.obligations` runs every half hour (`LOS_OBLIGATIONS_SECONDS`). It sends the reminders the rules ask for, reports late payments, and checks every hour that no other backend has started answering.
- **Report:** `GET /reports/obligations` counts and lists cases by what they settle, what they wait for and what went wrong, with totals approved, settled and topped up. It can be filtered by purpose, status and branch, and paged. Each person sees only the cases they could open.

## Switching on and rollback

**Switching on** is done in Settings → Buyouts and clearance, after the steps in [LOAN_BUYOUT_RELEASE_CHECKLIST.md](LOAN_BUYOUT_RELEASE_CHECKLIST.md). The system refuses until all of this is true:

| Check | Why |
|---|---|
| The rules were approved by a second person | The starting values were never approved by anybody |
| At least one purpose is offered | |
| There are people to verify and to approve, and two to pay | The steps can't be done by one person |
| The LMS is connected, if the rules rely on it | |
| The database's own checks are in place | They hold even if something else goes wrong |
| A worker and the schedule run here, and Node ran no daily work in the last two days | |
| This backend answers every kind of route | Node would treat a buyout as a normal loan |

The last check asks the workspace's own public address, route by route, a question only this deployment can answer. Anything unconfirmed counts as a failure. If the server can't reach its own public address, set `LOS_PROBE_URL` to the proxy that splits the traffic (the Docker layout sets it).

**While it is on,** the check is repeated every hour. If another backend answers, the feature is suspended and the administrators are told. New applications then can't use it, cases in progress stay guarded, and a person has to switch it on again.

**Switching off** is always possible and takes effect at once. Cases in progress keep their checks.

**Going back to Node** once the feature has been used: switch it off, then finish or close every open case this lists. Node can't approve, book or pay out any of them: the database refuses, and Node shows an error.

```sql
SELECT reference, status FROM applications
WHERE los_has_obligations(id) AND status NOT IN ('declined', 'withdrawn', 'expired', 'disbursed');
```

Don't reverse the migrations to go back: that deletes the records. Node ignores the tables.

## Tests

The server's tests are the eleven `tests/test_buyout_*.py` files, with shared helpers in `tests/buyout_case.py` and an LMS simulator in `tests/lms_simulator.py`. The browser tests are in `tests/e2e/buyouts/` at the top of the repository. The security file includes real concurrent requests against the database.

Results on 17 December 2026, on disposable databases:

| Check | Result |
|---|---|
| Browser tests | 32 passed: all 20 scenarios, staff changes to a case, and a credit report beside what was declared. |
| Complete backend suite | 1,404 passed, 0 failed, 7 skipped (the live virus-scanner tests). |
| Parity with Node, feature off | 965 passed, 0 failed. The 20 demo and 64 ZRA tests passed separately in test mode. No row reached the new tables. |
| Node snapshots | 14 recorded again from Node. The only difference is the new permission in the role list. |
| JavaScript tests | 660 passed |
| Schema | Valid, and matches the contract. No migration missing. |
| Takeover and production-copy rehearsals | Passed. Only the eleven tables, their trigger and Django's bookkeeping are added, and no existing row changes. |
| Migration | Reversed and applied again |
| `sanitize.sql` | Removed all 65 personal values seeded in the copy |
| Celery rehearsal | Passed, with a real worker and beat, two workers at once, and Redis stopped |
| Docker cut-over rehearsal | Passed: Node, both side by side, all on Django, one group back, and all back to Node |

One comparison with Node now ignores the order of a list: the head-counts on the overview (`userCounts`). Neither system sorts them, so PostgreSQL returns the same rows in an order that depends on its own estimate of the table’s size. Every entry is still compared.

Not tested: a real LMS balance method, a real bureau report with a non-performing account, and a real payment.
