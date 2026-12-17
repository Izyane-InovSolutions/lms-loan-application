"""The loans an application settles: what was stated, what an officer recorded, and what a verification officer
confirmed (docs/loan-buyouts.md). Only confirmed figures are ever lent against or paid.

Every change locks the application's row first, so two people can't change its loans, decide it and pay from it
at the same time. The database itself allows one active buyout of a loan (loan_buyouts_active_facility_key)."""
import datetime as dt
import re

from django.db import IntegrityError, transaction

from core.http import fail
from core.json import camelize, dumps
from core.security._js import iso_string, js_string
from staff.db import execute, fetch_all, fetch_one, is_uuid, now
from staff.inputs import email as parse_email, text
from .buyout_math import ZERO, money, total
from .eligibility import amount_of, kwacha
from .lms import LmsError
from .lms_payload import lusaka_date
from .evidence import accept_concerns, file_uses, similar_loans
from .identity import applicant_id
from .loan_policy import credit_rules, current_version, get_policy, switched_on
from .loan_purposes import NORMAL, PURPOSES, SETTLES, purpose_of, purpose_row, purposes_for, save_purpose
from .own_loans import LMS_ONLY, lms_figures, loans_of_application
from .partners import on_pre_approval_route
from .products import obj
from .records import add_event

CHANGEABLE = ("submitted", "in_review", "info_requested")  # before anyone recommends or decides
LIVE = ("initiated", "confirmed", "partial")  # payments that count
PAID = ("confirmed", "partial")
DECISIONS = ("VERIFIED", "REJECTED", "MORE_INFORMATION_REQUIRED", "EXPIRED")
METHODS = ("phone", "email", "visit", "portal", "written")
LARGEST = 1_000_000_000


def today():
    return dt.date.fromisoformat(lusaka_date())


def short(value):
    return len(text(value).encode("utf-16-le")) // 2 < 3


def why(value, message):
    """A written reason, which every decision and change keeps."""
    if short(value):
        fail(400, message, "reason_required")
    return text(value, 2000)


def amount_field(source, key, label, *, zero=True, optional=False):
    raw = source.get(key)
    if optional and raw in (None, ""):
        return None
    amount = money(amount_of(raw)) if not isinstance(raw, (bool, list, dict)) and re.search(r"\d", js_string(raw)) else None
    if amount is None or amount > LARGEST or not zero and amount <= 0:
        fail(400, f"{label} must be an amount in kwacha" + ("." if zero else " above zero."), "invalid_amount", {"field": key})
    return amount


def day_field(source, key, label, *, optional=False, earliest=None, latest=None, message=None):
    raw = source.get(key)
    if optional and raw in (None, ""):
        return None
    try:
        day = dt.date.fromisoformat(raw) if isinstance(raw, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw) else None
    except ValueError:
        day = None
    if day is None or day.year < 1970:
        fail(400, f"Enter {label}.", "invalid_date", {"field": key})
    if earliest and day < earliest or latest and day > latest:
        fail(400, message or f"Check {label}.", "invalid_date", {"field": key})
    return day


def lock_case(application_id):
    """Holds the application until the transaction ends. Everything that changes its loans, letters or payments, and
    the approval itself, takes this first."""
    return fetch_one("SELECT id, status, state FROM applications WHERE id=%s FOR NO KEY UPDATE", [application_id])


def rows(table, application_id, order="created_at, id"):
    return [camelize(row) for row in fetch_all(f"SELECT * FROM {table} WHERE application_id=%s ORDER BY {order}", [application_id])]


def buyouts_of(application_id, *, active=False):
    return [row for row in rows("loan_buyouts", application_id) if not active or row["status"] != "released"]


def settlements_of(application_id):
    return rows("loan_settlements", application_id, "initiated_at, id")


def buyout_of(application_id, buyout_id):
    row = camelize(fetch_one("SELECT * FROM loan_buyouts WHERE id=%s AND application_id=%s", [buyout_id, application_id])) if is_uuid(buyout_id) else None
    if not row:
        fail(404, "That loan isn’t on this application.", "not_found")
    return row


def paid_to(buyout, settlements):
    """What its creditor has confirmed receiving."""
    return total(row["confirmedAmount"] for row in settlements if row["buyoutId"] == buyout["id"] and row["status"] in PAID)


def paid_in_full(buyout, settlements):
    return buyout["verifiedSettlement"] is not None and paid_to(buyout, settlements) >= buyout["verifiedSettlement"]


def quotation_expired(buyout):
    return buyout["kind"] != "internal" and buyout["quotationExpiresOn"] is not None and buyout["quotationExpiresOn"] < today()


def verification_of(buyout):
    """Its verification as it stands today. Verified figures are good until the quotation runs out or the policy's days
    are over, whichever is first; then they are EXPIRED, and nothing more is approved or paid on them."""
    over = quotation_expired(buyout) or buyout["verifiedUntil"] is not None and buyout["verifiedUntil"] < today()
    return "EXPIRED" if buyout["verificationStatus"] == "VERIFIED" and buyout["status"] == "active" and over else buyout["verificationStatus"]


def good_until(buyout, policy, figures=None):
    """The last day figures verified today can be used, or None when nothing limits them."""
    days, given = policy["buyouts"]["verificationDays"], obj(figures).get("validUntil")
    limits = [today() + dt.timedelta(days=days)] if days else []
    limits += [buyout["quotationExpiresOn"]] if buyout["kind"] != "internal" and buyout["quotationExpiresOn"] else []
    return min([*limits, *([dt.date.fromisoformat(given)] if given else [])], default=None)


def name_of(buyout):
    reference = buyout["accountReference"]
    return buyout["institution"] + (f" ({reference})" if reference else "")


def update(table, id, values):
    encoded = [dumps(value) if isinstance(value, (dict, list)) else value for value in values.values()]
    return camelize(fetch_one(f"UPDATE {table} SET {','.join(column + '=%s' + ('::jsonb' if isinstance(value, (dict, list)) else '') for column, value in values.items())} WHERE id=%s RETURNING *", [*encoded, id]))


def insert(table, values):
    """Stamped with the time of this row, not of its transaction: what is stored together keeps the order it was given in."""
    encoded = [dumps(value) if isinstance(value, (dict, list)) else value for value in values.values()]
    slots = ",".join("%s::jsonb" if isinstance(value, (dict, list)) else "%s" for value in values.values())
    stamp = "initiated_at" if table == "loan_settlements" else "created_at"
    return camelize(fetch_one(f"INSERT INTO {table} ({','.join(values)},{stamp}) VALUES ({slots},clock_timestamp()) RETURNING *", encoded))


def record_review(application_id, subject, subject_id, *, before, after, comments, officer, detail=None):
    insert("obligation_reviews", {"application_id": application_id, "subject": subject, "subject_id": subject_id, "from_status": before, "to_status": after,
        "comments": comments, "detail": detail or {}, "officer_id": officer["id"], "officer_name": officer["name"]})


def require_changeable(application):
    """What a loan is for, and which loans it settles, can change only until someone recommends or decides it."""
    if application["status"] not in CHANGEABLE:
        fail(409, "This can’t be changed once the case has been recommended or decided. Send the case back first.", "invalid_state")


def require_another_person(viewer, application, ids, what):
    """Whoever entered, uploaded or brought something in never confirms it, administrators included."""
    from workflow.action_helpers import latest_recommendation  # it imports the case view, which shows these
    recommended = obj(latest_recommendation(application["id"])).get("officerId")
    if viewer["id"] in [id for id in ids if id] or viewer["id"] in (application.get("sourcedBy"), recommended):
        fail(403, f"A different person must {what}: you entered it, or you brought in or recommended this case.", "four_eyes")


def confirmation_of(value, required, who):
    """How it was confirmed with the institution itself. A letterhead or a stamp proves nothing."""
    given = obj(value.get("confirmation"))
    if not given and not required:
        return None
    contact = text(given.get("contact"), 200)
    if given.get("method") not in METHODS or short(contact):
        fail(400, f"Say how you confirmed this with {who}, and who you spoke or wrote to there: a document can’t confirm itself.", "confirmation_required", {"methods": list(METHODS)})
    return {"method": given["method"], "contact": contact, "reference": text(given.get("reference"), 120) or None,
        "confirmedOn": day_field(given, "confirmedOn", "the day it was confirmed", latest=today(), message="It can’t be confirmed in the future.").isoformat()}


# ---------------------------------------------------------------------------
# Adding loans
# ---------------------------------------------------------------------------


def facility_key(kind, *, application_id=None, lms_reference=None, institution=None, account=None):
    """Names one loan wherever it is entered, so two applications can't settle it. It doesn't name the borrower: a
    joint account is still one loan."""
    plain = lambda value: re.sub(r"[^a-z0-9]", "", js_string(value or "").lower())  # noqa: E731
    return f"internal:{application_id or lms_reference}" if kind == "internal" else f"external:{plain(institution)}:{plain(account)}"


def read_quotation(source, policy, *, required=True):
    issued = day_field(source, "quotationIssuedOn", "the date on the settlement quotation", optional=not required, latest=today(), message="The quotation can’t be dated in the future.")
    expires = day_field(source, "quotationExpiresOn", "the day the quotation expires", optional=True, earliest=issued, message="The quotation can’t expire before it was issued.")
    if issued and not expires:
        expires = issued + dt.timedelta(days=policy["buyouts"]["quotationDays"])
    if expires and expires < today():
        fail(400, "This settlement quotation has expired. Ask the institution for a new one.", "quotation_expired")
    return {"quotation_issued_on": issued, "quotation_expires_on": expires}


def read_creditor_loan(source, kind, policy):
    """A loan at another institution, as the applicant or an officer states it. None of it is relied on."""
    source = obj(source)
    institution, account = text(source.get("institution"), 160), text(source.get("accountReference"), 80)
    if short(institution):
        fail(400, "Name the institution the loan is with.", "invalid_loan", {"field": "institution"})
    if len(re.sub(r"[^A-Za-z0-9]", "", account)) < 4:
        fail(400, f"Enter the account or loan number at {institution}.", "invalid_loan", {"field": "accountReference"})
    contact = obj(source.get("contact"))
    given = {"name": text(contact.get("name"), 120) or None, "phone": text(contact.get("phone"), 40) or None, "email": parse_email(contact.get("email"))}
    if not given["phone"] and not given["email"]:
        fail(400, f"Give a phone number or email address for {institution}, so we can check the amount with them.", "invalid_loan", {"field": "contact"})
    months = money(source.get("remainingTenure")) if not isinstance(source.get("remainingTenure"), (dict, list)) else None
    if months is None or months != int(months) or not 0 <= months <= 600:
        fail(400, "Enter the months left on the loan.", "invalid_loan", {"field": "remainingTenure"})
    return {"kind": kind, "institution": institution, "account_reference": account, "institution_contact": given, "facility_key": facility_key(kind, institution=institution, account=account),
        "original_amount": amount_field(source, "originalAmount", "The original loan amount", zero=False), "stated_balance": amount_field(source, "outstandingBalance", "The outstanding balance"),
        "stated_settlement": amount_field(source, "settlementAmount", "The settlement amount", zero=False), "stated_repayment": amount_field(source, "monthlyRepayment", "The monthly repayment"),
        "remaining_tenure": int(months), **read_quotation(source, policy)}


def own_loan_values(loan, figures):
    """One of our own loans. Its terms come from our record and its balance only from the LMS. One that only the LMS
    knows (taken before this system) has no application of ours behind it."""
    ours = None if loan["id"].startswith(LMS_ONLY) else loan["id"]
    return {"kind": "internal", "institution": "Our own loan", "account_reference": loan["reference"], "facility_key": facility_key("internal", application_id=ours, lms_reference=loan["lmsReference"]),
        "facility_application_id": ours, "lms_reference": loan["lmsReference"], "original_amount": loan["originalAmount"], "stated_repayment": loan["monthlyRepayment"], "recorded": figures}


def require_room(kinds, policy):
    """Refuses more loans than the rules allow. `kinds` is the kind of every loan there would be."""
    rules, own = policy["buyouts"], sum(kind == "internal" for kind in kinds)
    for count, limit, what in ((len(kinds), rules["maximumLoans"], "loans"), (own, rules["maximumInternalLoans"], "of our own loans"), (len(kinds) - own, rules["maximumExternalLoans"], "loans at other institutions")):
        if limit is not None and count > limit:
            fail(400, f"One application can settle up to {limit} {what}.", "too_many_loans")


def read_loans(entries, purpose, policy, find_own_loans):
    """The loans asked for, as `loan_buyouts` values. `find_own_loans` gives this borrower's own paid-out loans; an
    id that isn't among them is refused, whoever's it is."""
    allowed = SETTLES.get(purpose, ())
    if not isinstance(entries, list) or not entries:
        fail(400, "Add the loans this application settles.", "loans_required")
    require_room([obj(entry).get("kind") or allowed[0] for entry in entries], policy)
    read, own = [], None
    for entry in map(obj, entries):
        kind = entry.get("kind") or (allowed[0] if len(allowed) == 1 else None)
        if kind not in allowed:
            fail(400, "That kind of loan doesn’t go with this loan purpose.", "invalid_loan", {"field": "kind"})
        if kind != "internal":
            read.append(read_creditor_loan(entry, kind, policy))
            continue
        own = find_own_loans() if own is None else own
        loan = next((loan for loan in own if loan["id"] == entry.get("loanId")), None)
        if not loan:
            fail(400, "Choose one of your own loans that is still being repaid.", "loan_not_found", {"field": "loanId"})
        if not loan["available"]:
            fail(409, loan["unavailableReason"], "loan_in_use")
        try:
            figures = lms_figures(loan["lmsReference"], policy, loan["borrower"])
        except (LmsError, OSError):
            figures = None  # recorded by an officer, or read again when it is verified
        read.append(own_loan_values(loan, figures))
    if len({loan["facility_key"] for loan in read}) < len(read):
        fail(400, "The same loan is listed twice.", "duplicate_loan")
    return read


def add_buyout(application_id, values, *, actor=None):
    """Inserts one loan, inside the caller's transaction. A loan another open application settles is refused; one
    held by a case that closed elsewhere (Node closes cases too) is let go first."""
    values = {**values, "application_id": application_id, "created_by": obj(actor).get("id"), "created_by_name": obj(actor).get("name")}
    for last in (False, True):
        try:
            with transaction.atomic():
                return insert("loan_buyouts", values)
        except IntegrityError as error:
            if "loan_buyouts_active_facility_key" not in str(error):
                raise
        if last or not release_if_closed(values["facility_key"]):
            fail(409, "Another open application already settles this loan.", "loan_in_use")


def release_if_closed(key):
    """Frees a loan whose application has closed without paying it out."""
    return execute("""UPDATE loan_buyouts b SET status='released', closing_reference='The application closed', updated_at=%s FROM applications a WHERE b.facility_key=%s AND b.status='active' AND a.id=b.application_id
        AND a.status IN ('declined','withdrawn','expired') AND NOT EXISTS (SELECT 1 FROM loan_settlements s WHERE s.buyout_id=b.id AND s.status=ANY(%s))""", [now(), key, list(LIVE)])


def release_for_closed_case(application_id):
    """A case that closes without paying out lets its loans go, so another application can settle them."""
    execute("""UPDATE loan_buyouts b SET status='released', closing_reference='The application closed', updated_at=%s WHERE application_id=%s AND status='active'
        AND NOT EXISTS (SELECT 1 FROM loan_settlements s WHERE s.buyout_id=b.id AND s.status=ANY(%s))""", [now(), application_id, list(LIVE)])


def live_payment(buyout, settlements):
    return next((row for row in settlements if row["buyoutId"] == buyout["id"] and row["status"] in LIVE), None)


def require_unpaid(buyout):
    if buyout["status"] != "active":
        fail(409, "This loan is no longer part of the application.", "invalid_state")
    if live_payment(buyout, settlements_of(buyout["applicationId"])):
        fail(409, "A payment has been started on this loan, so it can’t be taken off.", "settlement_started")


def require_figures_open(buyout):
    """Figures can change until the loan is paid, but not while a payment of them is on its way. After a part payment
    the rest is still to be agreed with the creditor, so they can be checked again. Returns what is already paid."""
    if buyout["status"] != "active":
        fail(409, "This loan is no longer part of the application.", "invalid_state")
    settlements = settlements_of(buyout["applicationId"])
    if paid_in_full(buyout, settlements) or any(row["buyoutId"] == buyout["id"] and row["status"] == "initiated" for row in settlements):
        fail(409, "A payment has been started on this loan, so its figures can’t change.", "settlement_started")
    return paid_to(buyout, settlements)


def release_buyout(viewer, application, buyout_id, reason):
    with transaction.atomic():
        require_changeable(lock_case(application["id"]))
        buyout, reason = buyout_of(application["id"], buyout_id), why(reason, "Say why this loan is being taken off.")
        require_unpaid(buyout)
        updated = update("loan_buyouts", buyout["id"], {"status": "released", "closed_by": viewer["id"], "closed_by_name": viewer["name"], "closed_at": now(), "closing_reference": reason, "updated_at": now()})
        record_review(application["id"], "buyout", buyout["id"], before=buyout["verificationStatus"], after="RELEASED", comments=reason, officer=viewer)
        add_event(application_id=application["id"], actor=viewer, type="buyout", message=f"{name_of(buyout)} is no longer settled by this loan: {reason}")
    return buyout, updated


def change_purpose(viewer, application, value, policy, product):
    """What the loan is for, changed by an officer before anyone recommends it. Loans that don't go with the new purpose
    must be taken off first, so none is dropped by a side effect."""
    purpose, reason = value.get("purpose"), why(value.get("reason"), "Say why the loan purpose is changing.")
    if purpose not in purposes_for(product, policy):
        fail(400, "That loan purpose isn’t available for this loan.", "purpose_unavailable")
    with transaction.atomic():
        require_changeable(lock_case(application["id"]))
        before = purpose_of(application["id"])
        if purpose == before:
            fail(409, "The application already has that purpose.", "invalid_state")
        if purpose != NORMAL and on_pre_approval_route(application):
            fail(409, "Take the case off the pre-approval route first: this purpose needs the full review.", "invalid_state")
        left = [name_of(buyout) for buyout in buyouts_of(application["id"], active=True) if buyout["kind"] not in SETTLES.get(purpose, ())]
        if left:
            fail(409, "Take these loans off the application first: " + ", ".join(left) + ".", "loans_remain")
        save_purpose(application["id"], purpose, actor=viewer)
        add_event(application_id=application["id"], actor=viewer, type="purpose", message=f"Loan purpose changed from “{PURPOSES[before]['label']}” to “{PURPOSES[purpose]['label']}”: {reason}",
            detail={"from": before, "to": purpose, "customerMessage": f"Your loan purpose is now “{PURPOSES[purpose]['label']}”."}, visible_to_customer=True)
    return {"purpose": before}, {"purpose": purpose, "reason": reason}


def add_loan(viewer, application, value, policy):
    """One more loan for this one to settle, entered by an officer. Our own loans are found by the applicant's ID and
    email address, as they are for the applicant."""
    purpose = purpose_of(application["id"])
    if purpose not in SETTLES:
        fail(409, "This application doesn’t settle other loans. Change its purpose first.", "invalid_state")
    loan = read_loans([value], purpose, policy, lambda: loans_of_application(application, policy))[0]
    with transaction.atomic():
        require_changeable(lock_case(application["id"]))
        if purpose_of(application["id"]) != purpose:
            fail(409, "The loan purpose changed a moment ago. Refresh and try again.", "stale")
        require_room([*[buyout["kind"] for buyout in buyouts_of(application["id"]) if buyout["status"] == "active"], loan["kind"]], policy)
        if loan["kind"] == "non_performing":
            from .non_performing import account_of, add_account, read_account  # it builds on this module
            account = account_of(application["id"], value["accountId"]) if value.get("accountId") else add_account(application["id"], read_account({**value, "balance": value.get("outstandingBalance")}))
            loan["account_id"] = account["id"]
        buyout = add_buyout(application["id"], loan, actor=viewer)
        add_event(application_id=application["id"], actor=viewer, type="buyout", message=f"{name_of(buyout)} added to the loans this one settles")
    return None, buyout


# ---------------------------------------------------------------------------
# Figures and their verification
# ---------------------------------------------------------------------------


def use_current_rules(viewer, application, value):
    """Judges a case by the rules now in force instead of those it was filed under. Never by itself: an officer who
    may decide cases asks for it, before anyone recommends this one."""
    reason = why(value.get("reason"), "Say why this case should follow the current rules.")
    with transaction.atomic():
        require_changeable(lock_case(application["id"]))
        chosen, policy = purpose_row(application["id"]), get_policy()
        if not chosen or not switched_on(policy):
            fail(409, "This case follows no rules for buyouts or reported accounts.", "invalid_state")
        before, after = chosen["policyVersion"], current_version(viewer)
        if before == after:
            fail(409, "The case already follows the current rules.", "unchanged")
        execute("UPDATE application_purposes SET policy_version=%s, updated_at=%s WHERE application_id=%s", [after, now(), application["id"]])
        record_review(application["id"], "policy", application["id"], before=before and str(before), after=str(after), comments=reason, officer=viewer, detail={"rules": credit_rules(policy)})
        add_event(application_id=application["id"], actor=viewer, type="purpose", message=f"Now judged by version {after} of the rules for this loan purpose" + (f" instead of version {before}" if before else "") + f": {reason}")
    return {"policyVersion": before}, {"policyVersion": after, "reason": reason}


def attach_quotation(viewer, application, buyout_id, document_id, fields, policy, file_hash=None):
    """A new settlement quotation. It starts verification again, and a verified one can't be replaced until it has
    run out or a verification officer has asked for another."""
    with transaction.atomic():
        lock_case(application["id"])
        buyout = buyout_of(application["id"], buyout_id)
        require_figures_open(buyout)
        if buyout["kind"] == "internal":
            fail(409, "Our own loans need no quotation: the figures come from the LMS.", "invalid_state")
        if verification_of(buyout) == "VERIFIED":
            fail(409, "This quotation is already verified.", "already_verified")
        changes = {**read_quotation(fields, policy), "quotation_document_id": document_id, "quotation_hash": file_hash, "quotation_by": viewer["id"], "verification_status": "PENDING_VERIFICATION",
            "stated_settlement": amount_field(fields, "settlementAmount", "The settlement amount", zero=False, optional=True) or buyout["statedSettlement"], "updated_at": now()}
        updated = update("loan_buyouts", buyout["id"], changes)
        shown = lambda row: {"settlement": row["statedSettlement"], "issuedOn": row["quotationIssuedOn"], "expiresOn": row["quotationExpiresOn"], "documentId": row["quotationDocumentId"]}  # noqa: E731
        record_review(application["id"], "buyout", buyout["id"], before=buyout["verificationStatus"], after="PENDING_VERIFICATION", comments="New settlement quotation", officer=viewer, detail={"quotation": shown(updated), "replaces": shown(buyout)})
        add_event(application_id=application["id"], actor=viewer, type="buyout", message=f"New settlement quotation for {name_of(buyout)}" + (f": {kwacha(updated['statedSettlement'])}" if updated["statedSettlement"] else ""), visible_to_customer=True)
    return buyout, updated


def record_figures(viewer, application, buyout_id, value):
    """What an officer read in the LMS for one of our own loans, for someone else to check there again."""
    with transaction.atomic():
        lock_case(application["id"])
        buyout = buyout_of(application["id"], buyout_id)
        require_figures_open(buyout)
        if buyout["kind"] != "internal":
            fail(409, "Only our own loans have LMS figures. This one needs the institution’s quotation.", "invalid_state")
        reference = text(value.get("reference"), 120)
        if short(reference):
            fail(400, "Give the LMS loan number or statement these figures come from.", "reference_required")
        recorded = {"balance": amount_field(value, "balance", "The balance"), "settlement": amount_field(value, "settlementAmount", "The settlement amount", zero=False), "repayment": amount_field(value, "monthlyRepayment", "The monthly repayment"),
            "source": "officer", "reference": reference, "by": viewer["id"], "byName": viewer["name"], "asAt": iso_string(now())}
        updated = update("loan_buyouts", buyout["id"], {"recorded": recorded, "verification_status": "PENDING_VERIFICATION", "updated_at": now()})
        record_review(application["id"], "buyout", buyout["id"], before=buyout["verificationStatus"], after="PENDING_VERIFICATION", comments=f"LMS figures recorded ({reference})", officer=viewer, detail={"recorded": recorded, "replaces": buyout["recorded"]})
        add_event(application_id=application["id"], actor=viewer, type="buyout", message=f"LMS figures recorded for {name_of(buyout)}: {kwacha(recorded['settlement'])} to settle")
    return buyout, updated


def lms_figures_now(application, buyout_id, policy):
    """One of our own loans as the LMS has it at this moment. Asked before the case is locked, as it can take a while."""
    buyout = buyout_of(application["id"], buyout_id)
    if buyout["kind"] != "internal":
        return None
    try:
        return lms_figures(buyout["lmsReference"], policy, applicant_id(application["loanType"], application["data"]))
    except (LmsError, OSError):
        fail(503, "The LMS didn’t give this loan’s balance. Try again in a few minutes.", "lms_unavailable")


def verified_figures(buyout, value, figures):
    if buyout["kind"] != "internal":
        if not buyout["quotationDocumentId"]:
            fail(409, "There is no settlement quotation on file for this loan.", "quotation_missing")
        if quotation_expired(buyout):
            fail(409, "The settlement quotation has expired. Ask for a new one.", "quotation_expired")
        if buyout["kind"] == "non_performing" and value.get("creditorAccepts") is not True:
            fail(400, "Confirm that the creditor accepts this amount to clear the account.", "acceptance_required")
    given = {"verified_settlement": amount_field(value, "settlementAmount", "The verified settlement amount", zero=False), "verified_balance": amount_field(value, "balance", "The verified balance"),
        "verified_repayment": amount_field(value, "monthlyRepayment", "The verified monthly repayment")}
    if buyout["kind"] != "internal":
        return {**given, "creditor_accepts": value.get("creditorAccepts") is True or None}
    figures = figures or buyout["recorded"]
    if not figures:
        fail(409, "Nobody has recorded what the LMS shows for this loan yet.", "figures_missing")
    if any(given[column] != money(figures[key]) for column, key in (("verified_settlement", "settlement"), ("verified_balance", "balance"), ("verified_repayment", "repayment"))):
        fail(409, "These figures differ from the ones on record for this loan. Check the LMS again.", "figures_differ")
    return {**given, "recorded": figures}


def decide_buyout(viewer, application, buyout_id, value, policy):
    """A verification officer's decision on one loan's settlement figures."""
    decision, comments = value.get("decision"), why(value.get("comments"), "Write down what you checked.")
    if decision not in DECISIONS:
        fail(400, "Choose verified, rejected, more information or expired.", "invalid_input")
    current = lms_figures_now(application, buyout_id, policy) if decision == "VERIFIED" else None
    with transaction.atomic():
        lock_case(application["id"])
        buyout = buyout_of(application["id"], buyout_id)
        paid, concerns = require_figures_open(buyout), None
        require_another_person(viewer, application, [buyout["createdBy"], buyout["quotationBy"], obj(buyout["recorded"]).get("by")], "verify these figures")
        if decision == "VERIFIED":
            figures = verified_figures(buyout, value, current)
            if figures["verified_settlement"] < paid:
                fail(409, f"{kwacha(float(paid))} is already paid to {buyout['institution']}. Give the whole settlement, with that included.", "invalid_amount")
            confirmation = confirmation_of(value, buyout["kind"] != "internal" and policy["buyouts"]["requireCreditorConfirmation"], buyout["institution"])
            concerns = accept_concerns([*file_uses(viewer, application["id"], buyout["quotationHash"], but=buyout["id"]), *similar_loans(viewer, buyout)], value)
            figures["verified_until"] = good_until(buyout, policy, current)
        else:
            figures, confirmation = {"verified_settlement": None, "verified_balance": None, "verified_repayment": None, "verified_until": None, "creditor_accepts": None}, None
        updated = update("loan_buyouts", buyout["id"], {**figures, "verification_status": decision, "verified_by": viewer["id"], "verified_by_name": viewer["name"], "verified_at": now(), "verification_note": comments, "updated_at": now()})
        before = {key: buyout[key] for key in ("verifiedSettlement", "verifiedBalance", "verifiedRepayment", "verifiedUntil")}
        record_review(application["id"], "buyout", buyout["id"], before=buyout["verificationStatus"], after=decision, comments=comments, officer=viewer,
            detail={"before": before, "after": {key: updated[key] for key in before}, "stated": {"settlement": buyout["statedSettlement"], "balance": buyout["statedBalance"], "repayment": buyout["statedRepayment"]}, "confirmation": confirmation, **({"concerns": concerns} if concerns else {})})
        said = {"VERIFIED": f"Settlement of {name_of(buyout)} verified at {kwacha(updated['verifiedSettlement'] or ZERO)}", "REJECTED": f"Settlement figures for {name_of(buyout)} rejected",
            "MORE_INFORMATION_REQUIRED": f"More information needed on {name_of(buyout)}", "EXPIRED": f"The quotation for {name_of(buyout)} has expired"}[decision]
        add_event(application_id=application["id"], actor=viewer, type="buyout", message=f"{said}: {comments}")
    return buyout, updated


def close_buyout(viewer, application, buyout_id, value, policy):
    """Marks the old loan settled, once its creditor has the money and the books agree. For our own loans this is the
    only thing that ends them here, and it never happens on an approval or a payment alone."""
    reference, note = text(value.get("reference"), 120), why(value.get("note"), "Say how the settlement was reconciled.")
    if short(reference):
        fail(400, "Give the accounting or LMS reference of the reconciled settlement.", "reference_required")
    current = lms_figures_now(application, buyout_id, policy)
    with transaction.atomic():
        lock_case(application["id"])
        buyout, settlements = buyout_of(application["id"], buyout_id), settlements_of(application["id"])
        if buyout["status"] != "active":
            fail(409, "This loan has already been closed.", "invalid_state")
        if not paid_in_full(buyout, settlements):
            fail(409, "The settlement hasn’t been confirmed in full yet.", "settlement_incomplete")
        mine = [row for row in settlements if row["buyoutId"] == buyout["id"] and row["status"] in PAID]
        require_another_person(viewer, application, reconcilers_barred(mine, policy), "reconcile this settlement")
        if current and current["balance"] > 0:
            fail(409, f"The LMS still shows {kwacha(current['balance'])} owing on this loan.", "still_owing")
        updated = update("loan_buyouts", buyout["id"], {"status": "settled", "closed_by": viewer["id"], "closed_by_name": viewer["name"], "closed_at": now(), "closing_reference": reference, "updated_at": now()})
        for row in mine:
            mark_reconciled(viewer, row, reference)
        record_review(application["id"], "buyout", buyout["id"], before="active", after="settled", comments=note, officer=viewer, detail={"reference": reference, "paid": paid_to(buyout, settlements)})
        add_event(application_id=application["id"], actor=viewer, type="buyout", message=f"{name_of(buyout)} settled and reconciled ({reference})", visible_to_customer=True)
        if buyout["facilityApplicationId"]:
            add_event(application_id=buyout["facilityApplicationId"], actor=viewer, type="buyout", message=f"Loan settled by {application['reference']} ({reference})", detail={"settledBy": application["id"]}, visible_to_customer=True)
    return buyout, updated


def reconcilers_barred(payments, policy):
    """Who can't reconcile these payments: whoever started one, and where the rules want a third person, whoever confirmed one."""
    return [row[key] for row in payments for key in (("initiatedBy", "confirmedBy") if policy["settlements"]["separateReconciler"] else ("initiatedBy",))]


def mark_reconciled(viewer, payment, reference):
    return update("loan_settlements", payment["id"], {"reconciled_by": viewer["id"], "reconciled_by_name": viewer["name"], "reconciled_at": now(), "reconciliation_reference": reference})
