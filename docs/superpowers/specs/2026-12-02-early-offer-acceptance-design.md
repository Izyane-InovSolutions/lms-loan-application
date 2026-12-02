# Early offer acceptance — design (short)

## Intent

Some lenders send the customer a **Loan Offer** (a document of their own, from Settings →
Documents) at Pre-screening, and the customer signs it there. Today the case still reaches
Offer Issuance and the customer must accept again with the Offer letter. The owner chose
(option B): a signed Loan Offer counts as accepting the offer, when the approved terms are
the ones it was signed on.

## Behaviour

- Settings → Documents: a document type that needs signing can be marked **"Signing it
  accepts the offer"**. At most one type has it; built-in types (Offer letter, Facility
  letter) can't.
- When such a document is made (at whatever stage sends it), the terms it shows are kept
  with it: amount, tenure, total repayable.
- When the case is at Offer Issuance (an offer state) and that document is **done** (signed
  online, or marked received by staff) the system checks the terms against the approved
  ones (approved amount, approved tenure, total repayable):
  - **Same:** the offer is accepted automatically: the case moves to where acceptance
    leads, the timeline says "Offer accepted: the customer signed the Loan Offer on these
    terms", a consent record of type `offer` with method `early_offer_signed` is kept,
    staff are notified, the next stage's documents go out and the LMS hand-off runs as on
    any acceptance. The Offer letter is not emailed.
  - **Different:** a timeline note says what changed; the Offer letter goes out and is
    accepted as today.
- The check runs when the case enters Offer Issuance (right after approval), and when the
  document becomes done while the case is already at Offer Issuance.
- An expired offer is never accepted this way.

## Approaches

- Mark the document type in Settings → Documents (chosen): one switch, no workflow
  editing, applies to every workflow version.
- A field on the offer state in the workflow editor: versioned with the workflow, but more
  UI and validation for a single-offer setup; rejected for now.

## Not doing

No change to how the Loan Offer itself is sent or signed; no partial matches (any change in
amount, tenure or total means the Offer letter goes out).
