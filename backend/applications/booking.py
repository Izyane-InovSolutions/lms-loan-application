"""Booking a loan in the LMS by hand, where the LMS can't be reached or doesn't take this kind of loan
(docs/LOAN_BUYOUT_LMS_INTEGRATION.md).

Nothing here talks to the LMS or claims that it answered. One person records the loan number the LMS gave and the
evidence of it; another looks it up there and confirms it. Until then the case counts as unconfirmed, which keeps the
automatic hand-off from sending the same loan a second time."""
from django.db import IntegrityError, transaction

from core.http import fail
from core.json import camelize
from staff.db import execute, fetch_one, is_uuid, now
from staff.inputs import text
from .buyout_math import money
from .buyouts import amount_field, day_field, insert, lock_case, record_review, require_another_person, rows, short, today, update, why
from .eligibility import kwacha
from .evidence import accept_concerns, file_uses
from .lms import get_lms
from .obligations import lms_hold, load_obligations, settles_loans
from .records import add_event, find_application

PENDING = "A booking made by hand is waiting to be checked in the LMS."


def bookings_of(application_id):
    return rows("lms_manual_bookings", application_id)


def open_booking(application_id):
    return next((row for row in bookings_of(application_id) if row["status"] == "pending"), None)


def booking_of(application_id, id):
    row = camelize(fetch_one("SELECT * FROM lms_manual_bookings WHERE id=%s AND application_id=%s", [id, application_id])) if is_uuid(id) else None
    if not row:
        fail(404, "That booking isn’t on this application.", "not_found")
    return row


def may_book(application, case):
    """Why this loan can't be recorded as booked by hand now, or None."""
    if not settles_loans(case) or application["status"] not in ("accepted", "disbursed"):
        return "Only an accepted loan that settles others is booked here."
    if not case["policy"]["lms"]["manualBooking"]:
        return "The rules don’t allow booking by hand: the loan is sent to the LMS."
    if application["lmsSyncStatus"] == "synced":
        return f"This loan is already in the LMS as {application.get('lmsReference') or 'a loan without a reference'}."
    if application["lmsSyncStatus"] == "sending":
        return "The loan is being sent to the LMS. Wait until that has finished."
    return lms_hold(application)


def read_booking(value):
    reference = text(value.get("lmsReference"), 120)
    if short(reference):
        fail(400, "Give the loan number the LMS gave this loan.", "reference_required")
    return {"lms_reference": reference, "booked_on": day_field(value, "bookedOn", "the day it was booked", latest=today(), message="It can’t be booked in the future."), "amount": amount_field(value, "amount", "The booked amount", zero=False), "note": text(value.get("note"), 1000) or None}


def record(viewer, application, document_id, value, file_hash):
    given = read_booking(value)
    with transaction.atomic():
        lock_case(application["id"])
        application = find_application(application["id"])
        refusal = may_book(application, load_obligations(application["id"]))
        if refusal:
            fail(409, refusal if refusal.endswith(".") else refusal + ".", "settlement_incomplete" if lms_hold(application) else "invalid_state")
        if given["amount"] != money(application["approvedAmount"]):
            fail(409, f"The LMS shows {kwacha(float(given['amount']))}, but {kwacha(float(application['approvedAmount']))} was approved. Correct the booking in the LMS first.", "amount_differs")
        if fetch_one("SELECT 1 AS found FROM applications WHERE lms_reference=%s AND id<>%s LIMIT 1", [given["lms_reference"], application["id"]]):
            fail(409, "That LMS loan number belongs to another application.", "reference_used")
        try:
            with transaction.atomic():
                row = insert("lms_manual_bookings", {**given, "application_id": application["id"], "document_id": document_id, "file_hash": file_hash, "recorded_by": viewer["id"], "recorded_by_name": viewer["name"]})
        except IntegrityError as error:
            if "lms_manual_bookings_reference_key" in str(error):
                fail(409, "That LMS loan number belongs to another application.", "reference_used")
            fail(409, "A booking of this loan is already waiting to be checked.", "in_progress")
        record_review(application["id"], "booking", row["id"], before=None, after="pending", comments=given["note"] or "Booked in the LMS by hand", officer=viewer, detail={"lmsReference": given["lms_reference"], "syncBefore": application["lmsSyncStatus"], "errorBefore": application.get("lmsError")})
        execute("UPDATE applications SET lms_sync_status='uncertain', lms_error=%s, updated_at=%s WHERE id=%s", [PENDING, now(), application["id"]])
        add_event(application_id=application["id"], actor=viewer, type="lms", message=f"Recorded as booked in the LMS by hand: {given['lms_reference']}. Waiting for someone else to check it")
    return row


def decide(viewer, application, id, value):
    """A second person looked the loan up in the LMS. Confirming it is what lets the rest of the money go out."""
    decision, note = value.get("decision"), why(value.get("note"), "Write down what you saw in the LMS.")
    if decision not in ("confirm", "reject"):
        fail(400, "Choose confirm or reject.", "invalid_input")
    with transaction.atomic():
        lock_case(application["id"])
        application, row = find_application(application["id"]), booking_of(application["id"], id)
        if row["status"] != "pending":
            fail(409, "This booking has already been dealt with.", "invalid_state")
        require_another_person(viewer, application, [row["recordedBy"]], "check this booking")
        concerns, hold = None, lms_hold(application)
        if decision == "confirm":
            if hold:
                fail(409, hold + ".", "settlement_incomplete")
            if not row["documentId"]:
                fail(409, "The evidence of this booking is no longer on the case.", "document_missing")
            concerns = accept_concerns(file_uses(viewer, application["id"], row["fileHash"], but=row["id"]), value)
            execute("UPDATE applications SET lms_sync_status='synced', lms_reference=%s, lms_synced_at=%s, lms_error=NULL, updated_at=%s WHERE id=%s", [row["lmsReference"], now(), now(), application["id"]])
        else:
            earlier = fetch_one("SELECT detail FROM obligation_reviews WHERE subject='booking' AND subject_id=%s AND to_status='pending'", [row["id"]])["detail"]
            # A send that was unconfirmed before stays so: it still has to be looked up. Otherwise it can be sent, or recorded again.
            back = earlier["syncBefore"] if earlier["syncBefore"] in ("uncertain", "not_configured", "waiting") else "failed" if get_lms() else "not_configured"
            execute("UPDATE applications SET lms_sync_status=%s, lms_error=%s, updated_at=%s WHERE id=%s", [back, earlier.get("errorBefore") if back == "uncertain" else None, now(), application["id"]])
        status = "confirmed" if decision == "confirm" else "rejected"
        updated = update("lms_manual_bookings", row["id"], {"status": status, "decided_by": viewer["id"], "decided_by_name": viewer["name"], "decided_at": now(), "decision_note": note})
        record_review(application["id"], "booking", row["id"], before="pending", after=status, comments=note, officer=viewer, detail={"lmsReference": row["lmsReference"], **({"concerns": concerns} if concerns else {})})
        add_event(application_id=application["id"], actor=viewer, type="lms", message=f"Booking {row['lmsReference']} {'checked in the LMS' if status == 'confirmed' else 'not found as recorded'}: {note}")
    return row, updated
