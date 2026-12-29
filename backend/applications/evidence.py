"""Evidence that turns up twice (docs/loan-buyouts.md).

A quotation, a letter or a proof of payment is kept with its file's hash. The same file or payment reference used
for something else, or the same account number under another name, is no proof of anything wrong: one letter can
cover two loans. It does stop whoever relies on it until they have said why it is right."""
import hashlib
import re

from core.http import fail
from core.security._js import js_string
from staff.db import fetch_all
from staff.inputs import text
from .visibility import scope_for

FILES = (("loan_buyouts", "quotation_hash", "a settlement quotation"), ("clearance_letters", "file_hash", "a clearance letter"), ("loan_settlements", "proof_hash", "proof of payment"),
    ("loan_settlements", "confirmation_hash", "a creditor’s confirmation"), ("lms_manual_bookings", "file_hash", "evidence of an LMS booking"))


def hash_of(data):
    return hashlib.sha256(data).hexdigest()


def plain(value):
    """An account number or a name without its spacing and punctuation."""
    return re.sub(r"[^a-z0-9]", "", js_string(value or "").lower())


def where(viewer, application_id, row):
    """The other case by its reference, if this person could open it."""
    if row["application_id"] == application_id:
        return "on this application"
    return f"on {row['reference']}" if row["visible"] else "on another application"


def found(viewer, application_id, sql, params, say):
    condition, values = scope_for(viewer)
    rows = fetch_all(f"SELECT x.*, applications.reference, ({condition}) AS visible FROM ({sql}) x JOIN applications ON applications.id=x.application_id ORDER BY x.id LIMIT 5", [*values, *params])
    return [say(row, where(viewer, str(application_id), {**row, "application_id": str(row["application_id"])})) for row in rows]


def file_uses(viewer, application_id, file_hash, *, but, kind="file"):
    """Where else this exact file was given as evidence. `but` is the row it is being used for."""
    if not file_hash:
        return []
    sql = " UNION ALL ".join(f"SELECT id, application_id, '{what}' AS what FROM {table} WHERE {column}=%s AND id<>%s" for table, column, what in FILES)
    return found(viewer, application_id, sql, [value for _ in FILES for value in (file_hash, but)], lambda row, place: f"the same {kind} was used as {row['what']} {place}")


def payment_uses(viewer, application_id, reference, *, but):
    """Other confirmed payments with this bank or LMS reference."""
    return found(viewer, application_id, "SELECT id, application_id FROM loan_settlements WHERE lower(btrim(payment_reference))=lower(btrim(%s)) AND id<>%s", [reference, but],
        lambda _, place: f"the payment reference was already used {place}")


def similar_loans(viewer, buyout):
    """Other loans still to be settled with the same account number: perhaps one loan under two spellings of its lender."""
    number = plain(buyout["accountReference"])
    if buyout["kind"] == "internal" or not number:
        return []
    return found(viewer, buyout["applicationId"], """SELECT id, application_id, institution FROM loan_buyouts WHERE status='active' AND kind<>'internal' AND id<>%s AND facility_key<>%s
        AND regexp_replace(lower(account_reference),'[^a-z0-9]','','g')=%s""", [buyout["id"], buyout["facilityKey"], number], lambda row, place: f"a loan with the same account number at {row['institution']} is being settled {place}")


def accept_concerns(concerns, value):
    """Goes on only with a written reason, which is kept with the decision."""
    if not concerns:
        return None
    reason = text(value.get("reuseReason"), 1000)
    if len(reason) < 3:
        fail(409, "Check this first: " + "; ".join(concerns) + ". If it is right, say why.", "evidence_reused", {"concerns": concerns})
    return {"concerns": concerns, "reason": reason}
