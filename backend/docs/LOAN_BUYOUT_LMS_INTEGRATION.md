# Loan buyouts: the LMS contract

What the LOS needs from the LMS for loans that settle others, what it does when the LMS can't answer, and what the LMS owner has to confirm. It is for the LMS owner and for whoever connects the two systems.

**Nothing here has run against the real LMS.** The tests use a disposable stand-in ([tests/lms_simulator.py](../tests/lms_simulator.py)). The methods marked *proposed* are our request, not something the LMS is known to have.

## What is used

| Need | How | State |
|---|---|---|
| Book a loan | `methods.create` in Settings → LMS connection | Existing, as for every loan |
| Find a loan already booked | `methods.byEmail`, matched on `referenceField` | Existing |
| Know that a loan was paid out | `methods.byEmail`, `statusField` and `disbursedStatuses` | Existing |
| A loan's balance and settlement amount | `lms.balanceMethod` in the loan purpose rules | **Proposed.** Empty by default. |
| A borrower's loans that the LOS never took | `lms.loansMethod` in the loan purpose rules | **Proposed.** Empty by default. |

All calls use the saved connection: its address, its sign-in and its timeout. A method is a path on that address; another address is refused.

## Proposed methods

### Balance of one loan

`GET <balanceMethod>?loan=<LMS loan number>`

```json
{"message": {"data": {
  "outstanding_balance": 18400.51, "settlement_amount": 18900.00, "monthly_repayment": 1764.58,
  "id_number": "123456/10/1", "valid_until": "2026-12-31", "status": "Active"}}}
```

| Field | Needed | Rule |
|---|---|---|
| `outstanding_balance`, `settlement_amount`, `monthly_repayment` | Yes | Numbers in kwacha, not negative. If one is missing the answer counts as a failure, never as zero. |
| `id_number` | Asked for | The borrower. If it is somebody else's, the answer is refused. |
| `valid_until` | No | The last day the settlement amount is good for. It shortens how long the verified figures can be used. |
| `status` | No | Shown to staff |

### Loans of one borrower

`GET <loansMethod>?id_number=<ID>&email=<email address>`

```json
{"message": {"data": [{
  "name": "LN-0042", "id_number": "123456/10/1", "product": "Personal Loan", "loan_amount": 20000,
  "tenure": 12, "monthly_repayment": 1764.58, "closed": false}]}}
```

- An NRC is sent with its slashes, as the loan hand-off sends it. A passport number is sent in capitals.
- Each row must carry `id_number`. A row for another ID, or without one, is dropped.
- A loan the LOS booked itself is left out, because the LOS already lists it.

## Booking the new loan

1. **The creditors are paid first.** The LMS pays a loan out whole, so the loan stays out of the LMS until every creditor has confirmed full payment.
2. **The last confirmation queues the booking.** One worker claims it; the others find it taken.
3. **The top-up waits for the booking** (`lms.bookBeforeTopUp`): `when_connected` is the default, `always` and `never` are the alternatives.
4. With `lms.sendSplit` on, the loan is sent with `loan_purpose_type`, `additional_funds` and a list of `settlements`. Switch it on only once the LMS accepts those fields.

| Booking status | Meaning | What happens next |
|---|---|---|
| `waiting` | A creditor isn't paid yet | Nothing is sent |
| `pending`, `sending` | Queued, or being sent | |
| `synced` | The LMS gave a loan number | The top-up can go |
| `failed` | The LMS refused it, or it never left | Tried again, up to three times in all. Before each repeat the LMS is asked whether it already has the loan. |
| `uncertain` | The answer never came, so the loan may be there | **Never sent again by itself.** A person looks in the LMS first. |
| `not_configured` | No LMS is connected | Booked by hand |

For safe repeats, set `referenceField` in the LMS connection. Without it the LOS can't find a loan it already sent.

## When something goes wrong

| What happened | What to do | Why no loan or payment is doubled |
|---|---|---|
| Creditors paid, booking refused | Correct the cause and send again from the case | The payments stay confirmed. Only the booking is repeated. |
| Creditors paid, answer lost | Look for the LOS reference in the LMS. **Found:** record it as a booking by hand. **Not found:** record that, and the loan is sent again. | An unconfirmed hand-off is never repeated automatically |
| The LOS stopped while sending | After 15 minutes the hand-off counts as unconfirmed. Do as above. | The same |
| The LMS pays out too early | The case stays where it is and those who pay loans out are told once | The top-up and payout still need every confirmation |
| The balance can't be read | Verifying and closing are refused with "try again" | No figure is guessed |

## Booking by hand

For a workspace without a connected LMS, or a loan the LMS couldn't take. It can be switched off with `lms.manualBooking`.

1. Someone who pays loans out books the loan in the LMS, then records the loan number, the date, the amount and a file that shows it.
2. The amount must be the approved amount, and the number must not belong to another case.
3. While it is being checked, nothing is sent to the LMS automatically.
4. **A different person** looks the loan up in the LMS and confirms or rejects it. Only a confirmation releases the top-up.

This is a record of what people did. The LOS never reports a booking the LMS didn't give or a second person didn't confirm.

## Balances by hand

Without `balanceMethod`, an officer records what the LMS shows with its reference, and a verification officer checks the LMS again. The figures run out after `buyouts.verificationDays`. An applicant can't enter or change them.

## For the LMS owner to confirm

| # | Question | Until then |
|---|---|---|
| 1 | Can the two proposed methods be provided, with these field names? | Balances by hand; loans only the LMS knows aren't offered |
| 2 | Can `referenceField` hold our reference, and can loans be found by it? | Every lost answer needs a person |
| 3 | Can a repeated request with the same reference be refused by the LMS itself? | The LOS avoids repeats, but the LMS wouldn't stop one |
| 4 | Can the LMS take the split, or a loan partly paid to creditors? | The whole loan is booked after the creditors are paid |
| 5 | Who closes the old loan in the LMS, and how is it posted? | By hand. The LOS records the reference. |
| 6 | Is a settlement amount good for one day or longer? | `valid_until` if given, otherwise the rules' number of days |

## Trying it safely

```bash
cd backend
.venv/Scripts/python.exe tests/lms_simulator.py 57555
```

Point Settings → LMS connection of a **disposable** workspace at it. It can refuse, be down, answer nonsense, or book a loan and lose the answer (`POST /simulator/fail`). Its first comment lists the controls. The tests that use it are in [tests/test_buyout_lms.py](../tests/test_buyout_lms.py).
