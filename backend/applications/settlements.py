"""Paying out a loan that settles others: each creditor first, then whatever is left to the applicant
(docs/loan-buyouts.md).

This system moves no money: no payment provider is connected, and a payment started here is an instruction somebody
carries out at the bank. It works out what is to be paid and to whom, records each payment as one person starts it
and another confirms it against evidence, and holds everything after it until then. Amounts are always worked out
here, never sent in. A payment that fails, comes back or falls short stays on file, and the next one is a new row."""
from django.db import IntegrityError, transaction

from core.http import fail
from core.json import camelize
from core.security._js import js_string
from staff.db import fetch_one, is_uuid, now
from staff.inputs import text
from workflow.runtime import case_workflow
from .buyouts import LIVE, PAID, amount_field, buyout_of, day_field, insert, lock_case, mark_reconciled, name_of, paid_in_full, paid_to, reconcilers_barred, record_review, require_another_person, short, today, update, verification_of, why
from .conditions import open_conditions
from .eligibility import kwacha
from .evidence import accept_concerns, file_uses, payment_uses
from .obligations import case_problem, drift_of, load_obligations, needs_booking, settles_loans, split_of, unpaid_buyouts
from .records import add_event, find_application

EXECUTION = "external"  # who moves the money: the bank, on somebody's instruction outside this system
EVIDENCE = {"payment_proof": ("proof_document_id", "proof_hash", "Proof of payment"), "settlement_confirmation": ("confirmation_document_id", "confirmation_hash", "Creditor’s settlement confirmation")}


def settlement_of(application_id, settlement_id):
    row = camelize(fetch_one("SELECT * FROM loan_settlements WHERE id=%s AND application_id=%s", [settlement_id, application_id])) if is_uuid(settlement_id) else None
    if not row:
        fail(404, "That payment isn’t on this application.", "not_found")
    return row


def label_of(settlement, buyout):
    return f"settlement of {name_of(buyout)}" if buyout else "top-up"


def require_payout_stage(application):
    if application["status"] == "disbursed":
        return  # paid out, and then a payment came back: it has to be made again
    state = case_workflow(application)["state"]
    if not any(action["kind"] == "pay_out" for action in state.get("actions") or []):
        fail(409, "Payments start once the loan is approved, the offer is accepted and the case is ready to be paid out.", "invalid_state")
    waiting = open_conditions(application)
    if waiting:
        fail(409, "Tick off the offer’s conditions first: " + "; ".join(condition["text"] for condition in waiting) + ".", "conditions_open")


def require_split(application, case):
    """Figures verified again after the approval can change what the loan covers, or what is left for the applicant.
    Then nothing is paid until that has been approved as well."""
    split = split_of(application, case)
    problem = case_problem(application, case, split) if split["complete"] else ("not_verified", "Not every loan’s settlement figures are verified.")
    if problem:
        fail(409, f"This doesn’t match what was approved, so it can’t be paid. {problem[1]}", problem[0])
    if drift_of(application, case, split):
        fail(409, "A settlement amount changed after the approval. Ask for the new split to be approved before anything is paid.", "reapproval_needed")
    return split


def creditor_payment(application, case, buyout_id):
    """What is still to be paid to one creditor, from the figures a verification officer confirmed."""
    buyout = buyout_of(application["id"], buyout_id)
    if buyout["status"] != "active":
        fail(409, "This loan is no longer waiting to be settled.", "invalid_state")
    paid = paid_to(buyout, case["settlements"])
    if buyout["verifiedSettlement"] is not None and paid >= buyout["verifiedSettlement"]:
        fail(409, "This loan’s settlement is already paid and confirmed.", "already_paid")
    if any(row["buyoutId"] == buyout["id"] and row["status"] == "initiated" for row in case["settlements"]):
        fail(409, "A payment to this creditor is already waiting to be confirmed.", "in_progress")
    status = verification_of(buyout)
    if status != "VERIFIED":  # also for the rest of a part-paid loan: what a creditor asks for changes by the day
        expired = "The settlement quotation has expired. Get a new one verified before paying." if buyout["kind"] != "internal" else "These LMS figures are out of date. Get them verified again before paying."
        fail(409, expired if status == "EXPIRED" else "The settlement figures aren’t verified.", "quotation_expired" if status == "EXPIRED" else "not_verified")
    require_split(application, case)
    return buyout, buyout["verifiedSettlement"] - paid, buyout["institution"], buyout["accountReference"]


def top_up_payment(application, case):
    """What is left for the applicant, and only once every creditor has been paid and the loan is booked where the rules want that."""
    unpaid = [name_of(buyout) for buyout in unpaid_buyouts(case)]
    if unpaid or not case["buyouts"]:
        fail(409, "The top-up waits until these are settled and confirmed: " + ", ".join(unpaid) + ".", "settlement_incomplete")
    if any(row["component"] == "top_up" and row["status"] in LIVE for row in case["settlements"]):
        fail(409, "The top-up is already paid or waiting to be confirmed.", "already_paid")
    if needs_booking(case) and application.get("lmsSyncStatus") != "synced":
        fail(409, "The top-up waits until the new loan is booked in the LMS.", "not_booked")
    amount = require_split(application, case)["additionalFunds"]
    if amount <= 0:
        fail(409, "Nothing is left of this loan after the settlements and charges.", "nothing_to_pay")
    return None, amount, application.get("companyName") or application["applicantName"], None


def start_payment(viewer, application, value):
    """Starts one payment. The caller's key makes it safe to send twice: the second time gives the first payment back."""
    key, component = text(value.get("idempotencyKey"), 100), value.get("component")
    if len(key) < 8:
        fail(400, "Missing payment key.", "invalid_input")
    if component not in ("settlement", "top_up"):
        fail(400, "Choose a settlement or the top-up.", "invalid_input")
    buyout_id = js_string(value.get("buyoutId") or "")
    with transaction.atomic():
        lock_case(application["id"])
        before = camelize(fetch_one("SELECT * FROM loan_settlements WHERE idempotency_key=%s", [key]))
        if before:
            if before["applicationId"] != application["id"] or before["component"] != component or component == "settlement" and before["buyoutId"] != buyout_id:
                fail(409, "That payment key was used for another payment.", "key_used")
            return before, None, False
        application, case = find_application(application["id"]), load_obligations(application["id"])
        if not settles_loans(case):
            fail(409, "This loan settles no others: it is paid out as usual.", "invalid_state")
        require_payout_stage(application)
        buyout, amount, beneficiary, account = creditor_payment(application, case, buyout_id) if component == "settlement" else top_up_payment(application, case)
        try:
            with transaction.atomic():
                row = insert("loan_settlements", {"application_id": application["id"], "buyout_id": buyout["id"] if buyout else None, "component": component, "idempotency_key": key, "amount": amount,
                    "beneficiary": beneficiary, "beneficiary_account": text(value.get("beneficiaryAccount"), 120) or account, "initiated_by": viewer["id"], "initiated_by_name": viewer["name"]})
        except IntegrityError:
            fail(409, "That payment has already been started.", "in_progress")
        add_event(application_id=application["id"], actor=viewer, type="settlement", message=f"Payment started: {label_of(row, buyout)}, {kwacha(float(amount))} to {beneficiary}", detail={"settlementId": row["id"]})
    return row, buyout, True


def attach_evidence(viewer, application, settlement_id, kind, document_id, file_hash=None):
    column, hash_column, label = EVIDENCE[kind]
    with transaction.atomic():
        lock_case(application["id"])
        row = settlement_of(application["id"], settlement_id)
        if row["status"] != "initiated":
            fail(409, "Evidence can only be added before the payment is confirmed.", "invalid_state")
        updated = update("loan_settlements", row["id"], {column: document_id, hash_column: file_hash})
        add_event(application_id=application["id"], actor=viewer, type="settlement", message=f"{label} added", detail={"settlementId": row["id"]})
    return updated


def confirm_payment(viewer, application, settlement_id, value, policy):
    """A second person confirms the payment reached its beneficiary, against the evidence on file."""
    reference = text(value.get("paymentReference"), 120)
    if short(reference):
        fail(400, "Give the bank or LMS reference of the payment.", "reference_required")
    paid_on = day_field(value, "paymentDate", "the date it was paid", latest=today(), message="It can’t be paid in the future.")
    with transaction.atomic():
        lock_case(application["id"])
        row = settlement_of(application["id"], settlement_id)
        buyout = buyout_of(application["id"], row["buyoutId"]) if row["buyoutId"] else None
        amount = amount_field(value, "confirmedAmount", "The amount received", zero=False, optional=True) or row["amount"]
        if row["status"] in PAID and row["paymentReference"] == reference and row["confirmedAmount"] == amount and row["paymentDate"] == paid_on:
            return row, buyout, False  # the same confirmation, sent again
        if row["status"] != "initiated":
            fail(409, "This payment has already been dealt with.", "invalid_state")
        require_another_person(viewer, application, [row["initiatedBy"]], "confirm this payment")
        if amount > row["amount"]:
            fail(400, f"More than the {kwacha(float(row['amount']))} that was due can’t be confirmed.", "invalid_amount")
        if amount < row["amount"] and not buyout:
            fail(409, "The top-up is paid in one amount. Record this payment as failed and start it again.", "partial_top_up")
        if not row["proofDocumentId"]:
            fail(409, "Add the proof of payment first.", "proof_missing")
        confirmation = text(value.get("confirmationReference"), 120) or None
        if buyout and buyout["kind"] != "internal" and policy["buyouts"]["requireCreditorConfirmation"] and not (row["confirmationDocumentId"] and confirmation):
            fail(409, f"Add {buyout['institution']}’s confirmation that the loan is settled, and its reference.", "confirmation_missing")
        concerns = accept_concerns([*payment_uses(viewer, application["id"], reference, but=row["id"]), *file_uses(viewer, application["id"], row["proofHash"], but=row["id"], kind="proof"),
            *file_uses(viewer, application["id"], row["confirmationHash"], but=row["id"], kind="confirmation")], value)
        status = "confirmed" if amount == row["amount"] else "partial"
        updated = update("loan_settlements", row["id"], {"status": status, "confirmed_amount": amount, "payment_reference": reference, "payment_date": paid_on, "confirmation_reference": confirmation,
            "confirmed_by": viewer["id"], "confirmed_by_name": viewer["name"], "confirmed_at": now()})
        record_review(application["id"], "payment", row["id"], before=row["status"], after=status, comments=text(value.get("note"), 2000) or f"Received, reference {reference}", officer=viewer,
            detail={"due": row["amount"], "received": amount, "paidOn": paid_on, "reference": reference, "execution": EXECUTION, **({"concerns": concerns} if concerns else {})})
        short_by = f", {kwacha(float(row['amount'] - amount))} still owing" if status == "partial" else ""
        add_event(application_id=application["id"], actor=viewer, type="settlement", message=f"Payment confirmed: {label_of(row, buyout)}, {kwacha(float(amount))}{short_by} ({reference})", detail={"settlementId": row["id"]}, visible_to_customer=True)
    return updated, buyout, True


def fail_payment(viewer, application, settlement_id, value):
    """Records that a payment didn't go through, or came back after it was confirmed. What depended on it waits again."""
    outcome, reason = value.get("outcome"), why(value.get("reason"), "Say what happened to the payment.")
    if outcome not in ("failed", "reversed"):
        fail(400, "Choose failed or reversed.", "invalid_input")
    with transaction.atomic():
        lock_case(application["id"])
        row = settlement_of(application["id"], settlement_id)
        buyout = buyout_of(application["id"], row["buyoutId"]) if row["buyoutId"] else None
        if row["status"] == outcome:
            return row, buyout, False
        if row["status"] != "initiated" if outcome == "failed" else row["status"] not in PAID:
            fail(409, "Only a payment still waiting can fail, and only a confirmed one can be reversed.", "invalid_state")
        updated = update("loan_settlements", row["id"], {"status": outcome, "failure_reason": reason, "failed_by_name": viewer["name"], "failed_at": now()})
        record_review(application["id"], "payment", row["id"], before=row["status"], after=outcome, comments=reason, officer=viewer, detail={"due": row["amount"], "received": row["confirmedAmount"], "execution": EXECUTION})
        if buyout and buyout["status"] == "settled":
            try:
                with transaction.atomic():
                    update("loan_buyouts", buyout["id"], {"status": "active", "closed_by": None, "closed_by_name": None, "closed_at": None, "closing_reference": None, "updated_at": now()})
            except IntegrityError:
                fail(409, "Another open application now settles this loan. Resolve that one first.", "loan_in_use")
            if buyout["facilityApplicationId"]:
                add_event(application_id=buyout["facilityApplicationId"], actor=viewer, type="buyout", message=f"The settlement by {application['reference']} was reversed: this loan is open again")
        add_event(application_id=application["id"], actor=viewer, type="settlement", message=f"Payment {outcome}: {label_of(row, buyout)}, {kwacha(float(row['amount']))}. {reason}", detail={"settlementId": row["id"]})
    return updated, buyout, True


def reconcile_top_up(viewer, application, settlement_id, value, policy):
    """Marks a paid top-up as agreed with the books. A creditor's payments are reconciled when the loan they settled is closed."""
    reference, note = text(value.get("reference"), 120), why(value.get("note"), "Say how the payment was reconciled.")
    if short(reference):
        fail(400, "Give the accounting or LMS reference of the reconciled payment.", "reference_required")
    with transaction.atomic():
        lock_case(application["id"])
        row = settlement_of(application["id"], settlement_id)
        if row["component"] != "top_up" or row["status"] != "confirmed" or row["reconciledAt"]:
            fail(409, "Only a confirmed top-up that isn’t reconciled yet can be. A creditor’s payment is reconciled when its loan is closed.", "invalid_state")
        require_another_person(viewer, application, reconcilers_barred([row], policy), "reconcile this payment")
        updated = mark_reconciled(viewer, row, reference)
        record_review(application["id"], "payment", row["id"], before="confirmed", after="reconciled", comments=note, officer=viewer, detail={"reference": reference})
        add_event(application_id=application["id"], actor=viewer, type="settlement", message=f"Top-up of {kwacha(float(row['amount']))} reconciled ({reference})", detail={"settlementId": row["id"]})
    return row, updated


def all_creditors_paid(application_id):
    case = load_obligations(application_id)
    return settles_loans(case) and bool(case["buyouts"]) and not unpaid_buyouts(case)
