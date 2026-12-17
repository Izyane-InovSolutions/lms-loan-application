"""Accounts the credit bureau reports as non-performing, and the clearance letters for them (docs/loan-buyouts.md).

The bureau's report in crb_reports is the original and is never changed. An account found there is copied, as first
reported, to non_performing_accounts, and a later report's version of it is kept beside that copy. A letter, however
good, changes neither: it is evidence a verification officer weighs. Nothing here rejects or approves anybody."""
import datetime as dt
import hashlib
import math
import re

from django.db import transaction

from core.http import fail
from core.json import camelize
from core.security._js import iso_string
from core.settings_store import get_setting
from staff.db import fetch_one, is_uuid, now
from staff.inputs import text
from staff.views.users import js_to_number
from .buyout_math import money
from .buyouts import DECISIONS, amount_field, confirmation_of, day_field, insert, lock_case, record_review, require_another_person, rows, short, today, update, why
from .credit_report import account_row, entries, performs, unique
from .crb_normalize import stable_stringify
from .crb_outcome import outcome_of
from .evidence import accept_concerns, file_uses
from .loan_policy import CATEGORIES, policy_of, treatment_of_category
from .loan_purposes import keep_policy, purpose_row
from .products import build_products, obj, product_for
from .records import add_event

SETTLED_STATUSES = ("ACCOUNT CLOSED", "ACCOUNT CLOSED STATUS", "CLOSED", "SETTLED", "EARLY SETTLEMENT", "PAID UP")


def classify(account):
    """performing, settled, written_off, restructured or non_performing, for one account of a report. The split between
    performing and not is the printed report's (credit_report.PERFORMING); this only says which kind each is. What
    any of them means for the loan is the policy's to say (loan_policy.treatment_of_category)."""
    status = (account["accountStatus"] or "").upper()
    if performs(account):
        return "settled" if status in SETTLED_STATUSES else "performing"
    if re.search(r"WRIT(E|TEN)[ -]?OFF|CHARGED?[ -]?OFF", status):
        return "written_off"
    return "restructured" if re.search(r"RE-?STRUCTUR", status) else "non_performing"


def reported_accounts(report):
    """Every account of a stored report with its classification. One about somebody else says nothing about the applicant."""
    if not report or outcome_of(report) not in ("report", "incomplete"):
        return []
    seen, accounts = {}, []
    for account in unique(entries(obj(report.get("reportData")), "accountList"), stable_stringify):
        row = account_row(account)
        # What stays the same from report to report. Two accounts can share all of it, so they are also counted.
        same = stable_stringify([row[key] for key in ("accountRef", "tradeSector", "accountType", "listingDate", "principalAmount", "currency", "ownership")])
        seen[same] = seen.get(same, 0) + 1
        accounts.append({**row, "category": classify(row), "key": hashlib.sha256(f"{same}#{seen[same]}".encode()).hexdigest()[:40]})
    return accounts


def category_of(account, policy):
    """Its classification, with one the bureau still calls performing as `delinquent` once it is this far in arrears."""
    late = js_to_number(account["daysInArrears"] if account["daysInArrears"] is not None else math.nan)
    return "delinquent" if account["category"] == "performing" and money(account["balanceAmount"]) and late >= policy["nonPerforming"]["delinquentAfterDays"] else account["category"]


def is_followed(account, policy, product_id):
    """Whether a reported account goes on the case. One the policy ignores, or with a smaller balance, stays on the report alone."""
    return account["category"] in CATEGORIES and treatment_of_category(policy, product_id, account["category"]) != "ignore" and (money(account["balanceAmount"]) or 0) >= money(policy["nonPerforming"]["minimumBalance"])


def same_account(masked, full):
    """Whether a full account number could be the bureau's masked one ("106XXXX579")."""
    tidy = lambda value: re.sub(r"[^A-Z0-9]", "", (value or "").upper())  # noqa: E731
    masked, full = tidy(masked), tidy(full)
    if len(masked) < 5 or len(masked) != len(full):
        return False
    pattern = re.sub(r"X{2,}", lambda run: "." * len(run[0]), re.escape(masked))
    return sum(char != "." for char in pattern) >= 4 and bool(re.fullmatch(pattern, full))


def latest_report(application_id):
    return camelize(fetch_one("SELECT id, report, created_at FROM crb_reports WHERE application_id=%s ORDER BY created_at DESC LIMIT 1", [application_id]))


def accounts_of(application_id):
    return rows("non_performing_accounts", application_id)


def letters_of(application_id):
    return rows("clearance_letters", application_id)


def record_reported(application, policy):
    """Copies the latest report's accounts that need clearing to the case, and notes how that report shows the ones
    already there. Safe to run any number of times. Returns the newly found ones."""
    row = latest_report(application["id"])
    if not row:
        return []
    chosen = purpose_row(application["id"])
    policy = policy_of(application["id"]) if chosen else policy  # the rules the case was filed under, if it has any
    product_id = product_for(application, build_products(get_setting("products")))["id"]
    reported, found = [{**account, "category": category_of(account, policy)} for account in reported_accounts(row["report"])], []
    if not reported and not accounts_of(application["id"]):
        return []
    with transaction.atomic():
        lock_case(application["id"])
        known = accounts_of(application["id"])
        for account in reported:
            shown = {"reportId": row["id"], "classification": account["accountStatus"], "category": account["category"], "balance": money(account["balanceAmount"]), "seenAt": iso_string(row["createdAt"])}
            mine = next((entry for entry in known if entry["accountKey"] == account["key"]), None)
            if mine is None and is_followed(account, policy, product_id):
                # The applicant may have declared it before the report came in: then it is that account, with its letter.
                mine = next((entry for entry in known if entry["source"] == "declared" and not entry["bureau"] and same_account(account["accountRef"], entry["accountReference"])), None)
                original = {"crb_report_id": row["id"], "account_key": account["key"], "classification": account["accountStatus"], "category": account["category"], "currency": account["currency"],
                    "balance": money(account["balanceAmount"]), "bureau": {key: value for key, value in account.items() if key != "key"}, "latest": shown}
                if mine:
                    update("non_performing_accounts", mine["id"], {**original, "updated_at": now()})
                    add_event(application_id=application["id"], type="bureau_account", message=f"The credit report shows the account declared at {mine['institution']}: {account['accountStatus'] or 'no status given'}")
                    continue
                found.append(insert("non_performing_accounts", {"application_id": application["id"], "source": "bureau", "account_reference": account["accountRef"], **original}))
            elif mine and obj(mine["latest"]).get("reportId") != row["id"]:
                update("non_performing_accounts", mine["id"], {"latest": shown, "updated_at": now()})
                if mine["latest"] and obj(mine["latest"]).get("classification") != account["accountStatus"]:
                    add_event(application_id=application["id"], type="bureau_account", message=f"A newer credit report shows {describe(mine)} as {account['accountStatus'] or 'no status given'}")
        if found:
            keep_policy(application["id"])
            add_event(application_id=application["id"], type="bureau_account", message=f"The credit report shows {len(found)} non-performing {'account' if len(found) == 1 else 'accounts'}: " + "; ".join(describe(entry) for entry in found))
    return found


def describe(account):
    """How the case names an account. The bureau doesn't say who the lender is, only its sector."""
    where = account["institution"] or obj(account["bureau"]).get("tradeSector") or "an institution the bureau doesn’t name"
    return where + (f" ({account['accountReference']})" if account["accountReference"] else "")


def account_of(application_id, account_id):
    row = camelize(fetch_one("SELECT * FROM non_performing_accounts WHERE id=%s AND application_id=%s", [account_id, application_id])) if is_uuid(account_id) else None
    if not row:
        fail(404, "That account isn’t on this application.", "not_found")
    return row


def read_account(source):
    """An account someone says the bureau still reports: where it is, and what they know about it."""
    source = obj(source)
    institution, reference = text(source.get("institution"), 160), text(source.get("accountReference"), 80)
    if short(institution):
        fail(400, "Name the institution the account is with.", "invalid_account", {"field": "institution"})
    if len(re.sub(r"[^A-Za-z0-9]", "", reference)) < 4:
        fail(400, f"Enter the account or loan number at {institution}.", "invalid_account", {"field": "accountReference"})
    return {"source": "declared", "institution": institution, "account_reference": reference, "category": source.get("category") if source.get("category") in CATEGORIES else "non_performing", "classification": text(source.get("classification"), 80) or None,
        "balance": amount_field(source, "balance", "The reported balance", optional=True), "classified_on": day_field(source, "classifiedOn", "the date it was classified", optional=True, latest=today()),
        "account_key": "declared:" + hashlib.sha256(f"{re.sub(r'[^a-z0-9]', '', institution.lower())}|{re.sub(r'[^a-z0-9]', '', reference.lower())}".encode()).hexdigest()[:40]}


def add_account(application_id, values):
    if any(entry["accountKey"] == values["account_key"] for entry in accounts_of(application_id)):
        fail(409, "That account is already on this application.", "account_exists")
    return insert("non_performing_accounts", {**values, "application_id": application_id})


def identify_account(application_id, account, source):
    """Fills in who the lender is and when it was classified, which the bureau leaves out. It never overwrites what is there."""
    institution = text(source.get("institution"), 160) or None
    classified = day_field(source, "classifiedOn", "the date it was classified", optional=True, latest=today())
    changes = {**({"institution": institution} if institution and not account["institution"] else {}), **({"classified_on": classified} if classified and not account["classifiedOn"] else {})}
    return update("non_performing_accounts", account["id"], {**changes, "updated_at": now()}) if changes else account


# ---------------------------------------------------------------------------
# Clearance letters
# ---------------------------------------------------------------------------


def letter_status(letter):
    """Its status today: a verified letter past its date no longer counts."""
    return "EXPIRED" if letter["status"] == "VERIFIED" and letter["expiresOn"] and letter["expiresOn"] < today() else letter["status"]


def latest_letter(account, letters):
    return next((letter for letter in reversed(letters) if letter["accountId"] == account["id"]), None)


def read_letter(source, *, issuer=None):
    """What the uploader says the letter says. All of it is checked by the verification officer."""
    source = obj(source)
    issued = day_field(source, "issuedOn", "the date on the letter", latest=today(), message="The letter can’t be dated in the future.")
    reference = text(source.get("referenceNo"), 120)
    if not reference:
        fail(400, "Enter the letter’s reference number. If it has none, enter “none”.", "invalid_letter", {"field": "referenceNo"})
    return {"issuer": text(source.get("issuer"), 160) or issuer, "reference_no": reference, "issued_on": issued,
        "cleared_on": day_field(source, "clearedOn", "the date the account was cleared", latest=today(), message="The account can’t be cleared in the future.")}


def add_letter(viewer, application, account_id, document_id, fields, file_hash=None):
    """A letter for one account. A new one replaces the last for the purpose of the decision, and both stay on file."""
    with transaction.atomic():
        lock_case(application["id"])
        account = account_of(application["id"], account_id)
        before = latest_letter(account, letters_of(application["id"]))
        if before and letter_status(before) == "VERIFIED":
            fail(409, "This account’s clearance letter is already verified.", "already_verified")
        account = identify_account(application["id"], account, fields)
        letter = insert("clearance_letters", {**read_letter(fields, issuer=account["institution"]), "application_id": application["id"], "account_id": account["id"], "document_id": document_id, "file_hash": file_hash,
            "uploaded_by": obj(viewer).get("id"), "uploaded_by_name": obj(viewer).get("name")})
        add_event(application_id=application["id"], actor=viewer, type="clearance_letter", message=("Replacement clearance letter" if before else "Clearance letter") + f" received for {describe(account)}", visible_to_customer=True)
    return before, letter


def decide_letter(viewer, application, letter_id, value, policy):
    """A verification officer's decision on a letter. Verified means confirmed with the issuer, and nothing more: the
    case still goes through every check and approval it would have had."""
    decision, comments, rules = value.get("decision"), why(value.get("comments"), "Write down what you checked."), policy["clearanceLetters"]
    if decision not in DECISIONS:
        fail(400, "Choose verified, rejected, more information or expired.", "invalid_input")
    with transaction.atomic():
        lock_case(application["id"])
        letters = letters_of(application["id"])
        letter = next((entry for entry in letters if entry["id"] == letter_id), None)
        if not letter:
            fail(404, "That letter isn’t on this application.", "not_found")
        account = account_of(application["id"], letter["accountId"])
        if latest_letter(account, letters)["id"] != letter["id"]:
            fail(409, "A newer letter has replaced this one.", "replaced")
        require_another_person(viewer, application, [letter["uploadedBy"]], "verify this letter")
        confirmation, expires, concerns = None, None, None
        if decision == "VERIFIED":
            if not letter["documentId"]:
                fail(409, "The letter’s file is no longer on the case. Ask for it again.", "document_missing")
            expires = letter["issuedOn"] + dt.timedelta(days=rules["validityDays"]) if rules["validityDays"] and letter["issuedOn"] else None
            if expires and expires < today():
                fail(409, f"This letter is more than {rules['validityDays']} days old. Mark it expired and ask for a new one.", "letter_expired")
            confirmation = confirmation_of(value, rules["requireIssuerConfirmation"], letter["issuer"] or "the issuer")
            concerns = accept_concerns(file_uses(viewer, application["id"], letter["fileHash"], but=letter["id"], kind="letter"), value)
        updated = update("clearance_letters", letter["id"], {"status": decision, "comments": comments, "expires_on": expires, "verified_by": viewer["id"], "verified_by_name": viewer["name"], "verified_at": now()})
        record_review(application["id"], "letter", letter["id"], before=letter["status"], after=decision, comments=comments, officer=viewer, detail={"accountId": account["id"], "confirmation": confirmation, "expiresOn": expires, **({"concerns": concerns} if concerns else {})})
        said = {"VERIFIED": "verified with the issuer" if confirmation else "verified", "REJECTED": "rejected", "MORE_INFORMATION_REQUIRED": "needs more information", "EXPIRED": "has expired"}[decision]
        add_event(application_id=application["id"], actor=viewer, type="clearance_letter", message=f"Clearance letter for {describe(account)} {said}: {comments}")
    return letter, updated, account


def assess_account(viewer, application, account_id, value):
    """An officer's own judgement of the risk an account carries: in place of a letter, or on top of a creditor's
    acceptance when the loan settles it. Someone else still approves the case."""
    outcome, note = value.get("outcome"), why(value.get("note"), "Explain the risk and why it is, or isn’t, acceptable.")
    if outcome not in ("acceptable", "unacceptable"):
        fail(400, "Choose acceptable or unacceptable.", "invalid_input")
    with transaction.atomic():
        lock_case(application["id"])
        account = account_of(application["id"], account_id)
        updated = update("non_performing_accounts", account["id"], {"assessment": outcome, "assessment_note": note, "assessed_by": viewer["id"], "assessed_by_name": viewer["name"], "assessed_at": now(), "updated_at": now()})
        record_review(application["id"], "account", account["id"], before=account["assessment"], after=outcome, comments=note, officer=viewer)
        add_event(application_id=application["id"], actor=viewer, type="bureau_account", message=f"Risk of {describe(account)} assessed as {outcome}: {note}")
    return account, updated


def resolved_at_bureau(account):
    """A later report shows the account paid or performing again. One that is merely missing from it proves nothing."""
    return obj(account["latest"]).get("category") in ("settled", "performing")


def standing(account, letters, buyouts):
    """Where an account stands: what clears it, or what it still waits for."""
    letter, buyout = latest_letter(account, letters), next((entry for entry in buyouts if entry["accountId"] == account["id"] and entry["status"] != "released"), None)
    if buyout:
        return "BEING_SETTLED"
    if resolved_at_bureau(account):
        return "UPDATED_AT_BUREAU"
    if account["assessment"] == "unacceptable":
        return "UNACCEPTABLE"
    if letter and letter_status(letter) == "VERIFIED":
        return "CLEARED"
    if account["assessment"] == "acceptable":
        return "ASSESSED"
    return "LETTER_" + letter_status(letter) if letter else "UNRESOLVED"

