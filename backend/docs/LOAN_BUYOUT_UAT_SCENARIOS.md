# Loan buyouts: acceptance test scenarios

Twenty scenarios for the people who will do this work to try on a **staging copy** before applicants can use it. Each says what to do, what you should see, and what must be on record afterwards.

The same scenarios also run by machine ([the last section](#the-same-scenarios-by-machine)). That shows the system does what it was built to do. Only you can show that it fits how your department works.

## Before you start

- Use a staging copy with **made-up applicants and loans**, and never production. Email must go to a test inbox.
- The LMS must be its test system, or not connected. Scenario 16 needs a connected one.
- Sign in as **different people**. One person can't do two steps that need two.

| Tester | Permission | Does |
|---|---|---|
| A | Change settings | Writes the rules |
| B | Change settings | Approves the rules |
| C | Review cases, Send to the LMS and record payouts | Holds the case, starts payments |
| D | Verify settlements and clearance letters | Verifies |
| E | Approve or decline | Approves |
| F | Send to the LMS and record payouts | Confirms payments |
| G | None of these, for example an agent | Tries what isn't allowed |

Also prepare two applicants, each with their own email address, ID and phone number. For scenarios with our own loans, one of them needs two paid-out loans with us. Have a few different PDF files ready as quotations, letters and payment proofs: the same file twice is noticed.

**First,** A enters the rules and B approves them in Settings → Buyouts and clearance, and B switches them on. For testers' loans to be affordable, give applicants enough income for the old and new loans together, or have the credit department allow commitments to come off once verified.

Use these figures unless a scenario says otherwise: settlement **K5,000**, repayment **K700** a month, income **K12,000**. The product's charges come on top.

The staff steps are described in [LOAN_BUYOUT_STAFF_GUIDE.md](LOAN_BUYOUT_STAFF_GUIDE.md). "Up to accepted" below means: verified, recommended, approved, and the applicant accepted the offer.

## The scenarios

### Settling loans

**1. Our own loan, no top-up.** The applicant chooses *Settle a loan you have with us*, ticks one loan, and uses the offered amount. C records the LMS figures, D verifies, up to accepted. C starts the payment, F confirms it and closes the old loan.
- *See:* the old loan says it was settled; the case can be marked as paid out.
- *On record:* one confirmed payment for the verified amount; nothing more than rounding paid to the applicant.

**2. Our own loan, with a top-up.** As 1, with *Settle loans and borrow more* and K10,000.
- *See:* the top-up can't be started before the old loan is paid.
- *On record:* settlement + charges + top-up = K10,000 exactly.

**3. A loan elsewhere, no top-up.** The applicant chooses *Settle a loan you have elsewhere*, enters the loan and uploads the quotation.
- *See:* D is asked how the amount was confirmed and with whom. F can't confirm the payment without the creditor's confirmation.
- *On record:* who verified, how and when.

**4. A loan elsewhere, with a top-up.** As 3, with K10,000. Follow it on the applicant's page as well.
- *See:* the page says *Payment started, not confirmed yet* until F confirms, and only then *Paid*.

**5. Several of our own loans combined.** The applicant chooses *Combine several loans into one*.
- *See:* with one loan ticked, the form asks for at least two. After one of two is paid, the case can't be marked as paid out. A few kwacha left over must be paid to the applicant first.

**6. One of ours and one elsewhere combined.** As 5.
- *See:* monthly commitments fall as each loan is paid, not before (unless your rules say otherwise).

### Reported accounts

**7. A non-performing account.** The applicant chooses *Apply with a clearance letter* and uploads one.
- *See:* E can't approve until D has verified the letter or the risk is accepted, as your rules say. Verifying the letter doesn't move the case by itself.
- *On record:* the credit report is unchanged.

**8. A letter that is rejected.** D rejects the letter with a comment. The applicant sends another one.
- *See:* the applicant is told it wasn't accepted and doesn't see D's comment.
- *On record:* both letters, the first as rejected.

**9. An expired quotation.** Enter a quotation that expires today. Continue tomorrow.
- *See:* it says *Expired*. It can't be approved or paid. The applicant can send a new one, which D verifies from the start.

### When something changes or fails

**10. The settlement amount changes after the approval.** Take a top-up case up to accepted. D verifies again with K5,400.
- *See:* payments stop. C asks for the new split to be approved; C can't decide it. E approves. The applicant is asked to accept K400 less.
- *On record:* both splits, who decided, and the applicant's answer. Nothing was paid before it.

**11. A payment that fails.** C starts a payment and records *It failed*.
- *See:* the old loan isn't settled. A new payment can be started.
- *On record:* both payments, the first with its reason.

**12. A payment that arrives in part.** F confirms K3,000 of K5,000.
- *See:* K2,000 is still owing and the loan can't be closed. The next payment is for K2,000.

**13. A payment that comes back.** After a confirmed payment, F records *It came back*.
- *See:* the old loan is open again and the top-up is on hold until it is paid again.

**14. The same payment sent twice.** Press *Record as started* twice quickly, or go back and send it again.
- *See:* one payment.
- *On record:* one payment, one confirmation, one message to the applicant.

**15. Two applications for the same loan.** Two applicants enter the same institution and account number and submit at the same time.
- *See:* one is filed. The other is told that another open application already settles this loan.

### LMS and payout

**16. The LMS refuses the booking.** Ask the LMS owner to make the test LMS refuse. Confirm the last creditor's payment.
- *See:* *Not booked: the LMS refused it*. The creditor's payment stays confirmed. The top-up can't be started. Once the cause is fixed, *Try again* on the Workflow tab books it.
- *On record:* the loan is in the LMS once.

**17. The last top-up.** Continue 16: C starts the top-up, F confirms and reconciles it, then mark the case as paid out.
- *See:* every condition is ticked; the applicant is told the amount was paid.

### Control

**18. Somebody without the right.** G opens Settlements, and G or C tries to verify. Sign in as the other applicant and look for the first one's application.
- *See:* no buttons, no page, no other person's case.

**19. Skipping a step.** Try to approve before anything is verified, to pay before the offer is accepted, to start the top-up first, to mark the case as paid out early, and to confirm a payment you started.
- *See:* each is refused or not offered, with the reason.

**20. Switching on while the old backend still answers.** Done by whoever runs the servers: send one route to Node, then press *Check if it can be switched on*.
- *See:* it names the route and can't be switched on.

## Also look at

- **Settlements** in the menu: the counts agree with your test cases, and the exported file opens in your spreadsheet.
- The messages applicants received: would your own customers understand them?
- The whole form on a phone.
- Switching the feature off: the form is the ordinary one again, and your open cases still work.

## Sign-off

| # | Tester | Date | Passed? | What was wrong or unclear |
|---|---|---|---|---|
| 1 | | | | |
| 2 | | | | |
| 3 | | | | |
| 4 | | | | |
| 5 | | | | |
| 6 | | | | |
| 7 | | | | |
| 8 | | | | |
| 9 | | | | |
| 10 | | | | |
| 11 | | | | |
| 12 | | | | |
| 13 | | | | |
| 14 | | | | |
| 15 | | | | |
| 16 | | | | |
| 17 | | | | |
| 18 | | | | |
| 19 | | | | |
| 20 | | | | |

| Accepted for | Name | Date |
|---|---|---|
| Credit department | | |
| Finance | | |
| Operations | | |

## The same scenarios by machine

They are in [tests/e2e/buyouts](../../tests/e2e/buyouts) and use a real browser, the built pages, Django, PostgreSQL and Redis on a disposable stack, with a made-up LMS. Results are in [LOAN_BUYOUT_COMPLETION_MATRIX.md](LOAN_BUYOUT_COMPLETION_MATRIX.md#the-twenty-scenarios).

| File | Scenarios |
|---|---|
| `01-settings.spec.js` | 20, and the two-person approval of the rules |
| `02-buyouts.spec.js` | 1 to 4, and a limit on the top-up |
| `03-consolidation.spec.js` | 5, 6 |
| `04-evidence.spec.js` | 7 to 9, and a letter used twice |
| `05-payments.spec.js` | 10 to 14 |
| `06-lms.spec.js` | 16, 17, a booking whose answer was lost, and balances read from the LMS |
| `07-access.spec.js` | 15, 18, 19 |
| `08-report.spec.js` | The Settlements page and its file, a form left half-way, and the form with the feature off |
| `09-staff-changes.spec.js` | Staff changing the purpose, loans, letters and rules of a case, and taking an approval back |
| `10-bureau.spec.js` | A credit report beside what the applicant declared, and a newer report |

```bash
bash backend/parity/stack.sh up 9
LOS_PROBE_URL=http://127.0.0.1:57191 bash backend/parity/stack.sh up-django 9
npx playwright test --config tests/e2e/buyouts/playwright.config.mjs
```

They need Docker and Google Chrome, and the last command builds the pages itself. `LOS_PROBE_URL` lets scenario 20 see which backend answers. Allow about an hour, and run nothing else heavy meanwhile. Remove the stack afterwards with `bash backend/parity/stack.sh down 9`.
