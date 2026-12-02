# Offer Issuance as an ordinary stage: Approve or Reject — design (short)

## Intent

The owner sends their own Loan Offer at Pre-screening, where the customer signs it. At Offer
Issuance they don't want a second offer letter to sign or the special "Record acceptance"
flow: they want **Approve** (on to loan booking) or **Reject**. Which documents go out at
which stage should be chosen from Settings → Documents, and a stage with nothing left to
sign is just approve or reject.

## Behaviour

1. **Signed earlier counts.** A document type a stage needs that the customer already signed
   (or staff marked received) at an earlier stage counts as done there, and isn't made or
   sent again — **as long as it was made on the terms that hold now** (approved amount,
   tenure and total repayable; for one made before terms were kept, the requested amount
   and tenure). Otherwise (option A) a fresh copy on the current terms is made and sent to
   sign at this stage.
2. **Approve and Reject at the offer stage.** The holder sees **Approve** and **Reject**.
   Approve moves the case to where acceptance leads (loan booking) once every document the
   stage requires is done; it records the acceptance (consent method `staff_approved`,
   naming the documents), notifies staff, sends the next stage's documents and runs the LMS
   hand-off, as any acceptance does. Reject is the customer turning the offer down (the
   existing withdraw, reason required). **Record acceptance** (in-person signing) shows
   only while the stage still has a document for the customer to sign.
3. **The Offer letter is an ordinary document.** An offer stage sends only what is chosen
   for it; with the Offer letter not chosen, nothing is generated for it there, and the
   customer's page doesn't ask them to accept online.
4. **Choosing in Settings → Documents.** Each document type gets "Sent at" (the workflow's
   stages) and, per stage, "Must be signed before moving on". Saving updates and publishes
   the workflow (a new version: new cases follow it; open cases stay on the version they
   started with, as with any workflow change).

## Approaches

- Make the offer stage ordinary, with Approve gated on its documents (chosen).
- Keep the offer stage special and only add more "accept from" shortcuts: rejected, it keeps
  two parallel ways of accepting and doesn't let a stage be "just approve or reject".

## Kept

The early-offer auto-acceptance (a type marked "Signing it accepts the offer") stays; the
customer's own online acceptance stays wherever the Offer letter is sent.
