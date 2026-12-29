"""The loan purpose sent with a new application: `purpose` in the body of POST /applications (docs/loan-buyouts.md).

Without it, or for a NORMAL_LOAN, nothing here runs and the application is filed as it always was. With it, what the
purpose needs is checked before anything is stored, and stored with the application or not at all."""
import re

from core.http import fail
from .buyout_math import ZERO, assess, money, record_assessment, total
from .buyouts import add_buyout, insert, name_of, read_loans
from .eligibility import amount_of, kwacha
from .identity import applicant_id
from .loan_policy import FILE_TYPES
from .loan_purposes import CLEARANCE, CONSOLIDATION, LOAN_PURPOSES, NORMAL, NPA_BUYOUT, get_policy, purposes_for, save_purpose
from .non_performing import add_account, read_account, read_letter
from .obligation_notices import ask_to_verify
from .own_loans import loans_found, same_borrower, same_contact
from .products import obj

SLOT = re.compile(r"(buyout|npa)\.([0-9]{1,2})\.(quotation|letter|support([0-9]{1,2}))\Z")
MOST_ACCOUNTS = 20


def wanted_purpose(value, product):
    """The purpose asked for, or None for a normal loan."""
    asked = value.get("purpose")
    if asked is None or obj(asked).get("type") in (None, NORMAL) and isinstance(asked, dict):
        return None
    purpose, policy = obj(asked).get("type"), get_policy()
    if purpose not in LOAN_PURPOSES or purpose not in purposes_for(product, policy):
        fail(400, "That loan purpose isn’t available for this loan.", "purpose_unavailable")
    return PurposePlan(purpose, obj(asked), policy)


class PurposePlan:
    """What a submission asks for beyond the loan itself."""

    def __init__(self, purpose, asked, policy):
        self.purpose, self.asked, self.policy, self.loans, self.accounts, self.assessment, self.hashes = purpose, asked, policy, [], [], None, {}

    def read(self, *, form, data, company, verified, staff, address):
        """Checks the loans and accounts. Our own loans are looked up by who the applicant has shown they are: the
        contact they confirmed (or, with staff, the email the customer's code goes to) and the ID on the application."""
        contact = verified or ({"channel": "email", "value": address} if staff else None)

        def find_own_loans():
            if not contact:
                fail(409, "Confirm your email address or phone number first, so we can find your loans.", "verification_required")
            return loans_found([same_contact(contact), same_borrower(form, data, company)], applicant_id(form, data), address, self.policy)

        if self.purpose != CLEARANCE:
            self.loans = read_loans(self.asked.get("loans"), self.purpose, self.policy, find_own_loans)
            fewest = self.policy["consolidation"]["minimumLoans"]
            if self.purpose == CONSOLIDATION and len(self.loans) < fewest:
                fail(400, f"Choose at least {fewest} loans to combine.", "loans_required")
        if self.purpose == CLEARANCE:
            entries = self.asked.get("accounts")
            if not isinstance(entries, list) or not entries:
                fail(400, "Add the account your credit report still shows.", "accounts_required")
            if len(entries) > MOST_ACCOUNTS:
                fail(400, f"Add up to {MOST_ACCOUNTS} accounts.", "too_many_accounts")
            self.accounts = [{"values": read_account(entry), "letter": read_letter(obj(entry)["letter"], issuer=read_account(entry)["institution"]) if obj(entry).get("letter") else None} for entry in entries]
        elif self.purpose == NPA_BUYOUT:
            self.accounts = [{"values": read_account({**obj(entry), "balance": obj(entry).get("outstandingBalance")}), "letter": None} for entry in self.asked["loans"]]
        if len({account["values"]["account_key"] for account in self.accounts}) < len(self.accounts):
            fail(400, "The same account is listed twice.", "duplicate_account")

    def affordable(self, product, *, income, commitments, amount, tenure):
        """Affordability with the loans being settled treated as the policy says. At this point nothing is verified,
        so where the policy allows a provisional treatment this is a first look, and approval works it out again."""
        treatment = self.policy["affordability"]["provisionalTreatment"]
        loans = [{"id": None, "label": name_of({"institution": loan["institution"], "accountReference": loan.get("account_reference")}), "repayment": loan.get("stated_repayment") or ZERO,
            "treatment": "provisional" if treatment == "after_verification" else "counted",
            "reason": "As stated: it counts again at approval unless it has been verified." if treatment == "after_verification" else "Still owed."} for loan in self.loans]
        settles = total(money(loan.get("stated_settlement") if loan["kind"] != "internal" else obj(loan["recorded"]).get("settlement")) for loan in self.loans)
        if settles > money(amount):
            fail(400, f"A loan of {kwacha(amount)} doesn’t cover the {kwacha(float(settles))} these loans need to be settled.", "settlement_shortfall")
        self.assessment = assess({}, product, income=income, stated=commitments, bureau=None, loans=loans, amount=amount, tenure=tenure, policy=self.policy["affordability"])
        return self.assessment

    def documents(self, refs):
        """The files uploaded for these loans and accounts, by slot, with a label for each. Others are dropped."""
        kept = {}
        for slot, ref in refs.items():
            match = SLOT.match(slot)
            if not match or match[3] == ("letter" if match[1] == "buyout" else "quotation"):
                continue
            entries = self.loans if match[1] == "buyout" else self.accounts
            if int(match[2]) >= len(entries):
                continue
            entry = entries[int(match[2])]
            if match[4] is not None:
                if int(match[4]) < len(self.supporting):
                    self.check_file(ref)
                    kept[slot] = {"label": f"{self.supporting[int(match[4])]}, {(entry if match[1] == 'buyout' else entry['values'])['institution']}", "docType": "buyoutSupport"}
            elif match[1] == "buyout" and entry["kind"] != "internal":
                self.check_file(ref)
                kept[slot] = {"label": f"Settlement quotation, {entry['institution']}", "docType": "settlementQuotation"}
            elif match[1] == "npa" and entry["letter"]:
                self.check_letter(ref)
                kept[slot] = {"label": f"Clearance letter, {entry['values']['institution']}", "docType": "clearanceLetter"}
        missing = [loan["institution"] for index, loan in enumerate(self.loans) if loan["kind"] != "internal" and f"buyout.{index}.quotation" not in kept]
        if missing:
            fail(400, "Upload the settlement quotation from: " + ", ".join(missing) + ".", "missing_documents")
        unsent = [account["values"]["institution"] for index, account in enumerate(self.accounts) if account["letter"] and f"npa.{index}.letter" not in kept]
        if unsent:
            fail(400, "Upload the clearance letter from: " + ", ".join(unsent) + ".", "missing_documents")
        # A supporting document is asked for once for each loan, or for each account of a clearance application.
        kind, names = ("buyout", [loan["institution"] for loan in self.loans]) if self.loans else ("npa", [account["values"]["institution"] for account in self.accounts])
        absent = [f"{document} ({name})" for index, name in enumerate(names) for number, document in enumerate(self.supporting) if f"{kind}.{index}.support{number}" not in kept]
        if absent:
            fail(400, "Upload these documents: " + ", ".join(absent) + ".", "missing_documents")
        self.hashes = {slot: ref.get("sha256") for slot, ref in refs.items() if slot in kept}
        return kept

    @property
    def supporting(self):
        return self.policy["purposes"][self.purpose]["documents"]

    def check_file(self, ref):
        if ref.get("contentType") not in FILE_TYPES:
            fail(400, "Upload a PDF, or a photo in JPEG or PNG.", "unsupported_type")

    def check_letter(self, ref):
        rules = self.policy["clearanceLetters"]
        if ref.get("contentType") not in rules["fileTypes"]:
            fail(400, "Clearance letters must be a PDF or a photo we accept.", "unsupported_type")
        if (ref.get("size") or 0) > rules["maximumFileKb"] * 1024:
            fail(413, f"That clearance letter is too large. Upload a file of {rules['maximumFileKb']} KB or less.", "file_too_large")

    def save(self, application_id, documents, *, stated, actor=None):
        """Stores it all, inside the transaction that files the application. `documents` is each slot's document id."""
        save_purpose(application_id, self.purpose, stated={key: money(amount_of(value)) for key, value in stated.items()}, actor=actor)
        accounts = [add_account(application_id, account["values"]) for account in self.accounts]
        for index, loan in enumerate(self.loans):
            quotation = documents.get(f"buyout.{index}.quotation")
            add_buyout(application_id, {**loan, "quotation_document_id": quotation, "quotation_hash": self.hashes.get(f"buyout.{index}.quotation"), "quotation_by": obj(actor).get("id"), **({"account_id": accounts[index]["id"]} if loan["kind"] == "non_performing" else {})}, actor=actor)
        for index, account in enumerate(self.accounts):
            if account["letter"]:
                insert("clearance_letters", {**account["letter"], "application_id": application_id, "account_id": accounts[index]["id"], "document_id": documents.get(f"npa.{index}.letter"), "file_hash": self.hashes.get(f"npa.{index}.letter"), "uploaded_by": obj(actor).get("id"), "uploaded_by_name": obj(actor).get("name")})
        if self.assessment:
            record_assessment(application_id, "submission", self.assessment, actor=actor)

    def announce(self, application, origin, actor=None):
        """Tells the verification officers what came with it."""
        sent = [f"a settlement quotation from {loan['institution']}" for loan in self.loans if loan["kind"] != "internal"] + [f"a clearance letter from {account['values']['institution']}" for account in self.accounts if account["letter"]]
        if sent:
            what = ", ".join(sent)
            ask_to_verify(application, what[0].upper() + what[1:], origin, but=actor)

    def summary(self):
        """For the audit trail: what was asked for, without anybody's account numbers."""
        return {"purpose": self.purpose, "loans": [{"kind": loan["kind"], "institution": loan["institution"], "settlement": loan.get("stated_settlement")} for loan in self.loans],
            "accounts": len(self.accounts), "letters": sum(bool(account["letter"]) for account in self.accounts)}
