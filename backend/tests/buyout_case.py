"""People, applications and uploads for the tests of loan buyouts and clearance letters (docs/loan-buyouts.md).

Everything goes through the real endpoints: an application is submitted from a draft with its files, and officers
act on it as the workflow lets them. Only the stages before the approval are skipped, by `to_approval`; one test
walks all of them."""
import datetime as dt
import json
import secrets
import uuid
from types import SimpleNamespace

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client

from applications import loan_policy, obligation_notices
from applications.buyouts import today
from applications.crb_normalize import build_stored_report
from applications.evidence import hash_of
from configuration.blob import put_blob
from core.json import dumps
from core.kv import kv
from core.roles import clear_roles_cache
from core.security import sessions
from core.settings_store import get_setting, set_setting
from staff.db import execute, fetch_all, fetch_one
from workflow.versions import get_published_workflow, invalidate

PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")
SLOTS = ("payslips", "bankStatements", "nrcCopy", "tpin", "passportPhoto")
NRC = "123456/10/1"


def pdf():
    return PDF + f"% {uuid.uuid4().hex}\n".encode()


def day(offset=0):
    """A date as the forms send it, so many days from today in Lusaka."""
    return (today() + dt.timedelta(days=offset)).isoformat()


def external(institution="Zambezi Bank", account="ZB-100200", settlement=65000, repayment=3000, **changes):
    """A loan at another institution, as an applicant states it."""
    return {"kind": "external", "institution": institution, "accountReference": account, "originalAmount": 90000, "outstandingBalance": settlement, "monthlyRepayment": repayment, "remainingTenure": 18,
        "settlementAmount": settlement, "quotationIssuedOn": day(-2), "quotationExpiresOn": day(20), "contact": {"name": "Settlements desk", "phone": "0211000000", "email": "settlements@zambezi.test"}, **changes}


def declared(institution="Kafue Finance", reference="1064567579", letter=True, **changes):
    """An account the applicant says they have settled, with its clearance letter."""
    sent = {"issuer": institution, "referenceNo": "KF/CL/88", "issuedOn": day(-5), "clearedOn": day(-9)} if letter is True else letter
    return {"institution": institution, "accountReference": reference, "balance": 7388, "classification": "Written off", "classifiedOn": day(-200), **changes, **({"letter": sent} if sent else {})}


def confirmation(**changes):
    return {"method": "phone", "contact": "Grace Phiri, settlements desk", "confirmedOn": day(), **changes}


def bureau_account(status="WRITTEN OFF", balance=7388.0, ref="106XXXX579", **changes):
    return {"currency": "ZMW", "accountType": "Installment", "repaymentTerm": "Monthly", "disputed": "false", "arrearAmount": balance, "arrearDays": 150, "worstArrear": 150, "balanceAmount": balance, "principalAmount": "9984",
        "scheduledPaymentAmount": 1845.0, "tradeSector": "MicroFinance Sector", "accountStatus": status, "accountNo": ref, "createdDate": "2025-09-19T14:57:00+00:00", **changes}


class Person(Client):
    """Somebody signed in. Every call is JSON unless it carries a file."""

    def __init__(self, role, *, email=None, name=None, **columns):
        super().__init__()
        values = {"email": email or f"{role}-{uuid.uuid4().hex[:10]}@unit.test", "name": name or f"Unit {role} {uuid.uuid4().hex[:4]}", "role": role, "status": "active", **columns}
        self.user = fetch_one(f"INSERT INTO users ({','.join(values)}) VALUES ({','.join(['%s'] * len(values))}) RETURNING *", list(values.values()))
        self.id, self.name, self.email = str(self.user["id"]), self.user["name"], self.user["email"]
        self.cookies[sessions.SESSION_COOKIE] = sessions.create_session(SimpleNamespace(META={"REMOTE_ADDR": "127.0.0.1"}), self.user).token

    def send(self, path, value=None, *, method="post"):
        return getattr(self, method)(f"/api/v1{path}", data=json.dumps(value if value is not None else {}), content_type="application/json")

    def read(self, path):
        return self.get(f"/api/v1{path}")

    def upload(self, path, *, data=None, name="file.pdf", **fields):
        """Another file each time, as real evidence is. Pass `data` for a given one."""
        return self.post(f"/api/v1{path}", {**fields, "file": SimpleUploadedFile(name, pdf() if data is None else data, content_type="application/pdf")})


def new_role(key, permissions, scope="all"):
    """A role an administrator made, as Team → Roles stores it."""
    execute("INSERT INTO roles (key, label, description, scope, permissions) VALUES (%s, %s, 'Unit', %s, %s::jsonb)", [key, key.replace("_", " ").title(), scope, dumps(permissions)])
    clear_roles_cache()
    return key


def set_policy(**sections):
    """Switches the feature on, with these rules over the defaults. A case already filed keeps the rules it has."""
    execute("DELETE FROM settings WHERE key=%s", [loan_policy.SETTING])
    set_setting(loan_policy.SETTING, loan_policy.over_defaults({"enabled": True, **sections}))


# Every reported account is shown to the officer, and none of them holds the approval.
FLAGGED = {"treatment": {"delinquent": "flag", "non_performing": "flag", "written_off": "flag", "restructured": "flag"}}


def form_data(email, *, nrc=NRC, files=()):
    documents = {slot: {"__draftFile__": f"personal.documents.{slot}"} for slot in SLOTS}
    documents.update({"custom": {}, "collateral": [], "purpose": [{"__draftFile__": f"personal.documents.{slot}"} for slot in files]})
    return {"personalInfo": {"firstName": "Thandiwe", "middleName": "", "surname": "Banda", "phone": "971234567", "email": email, "nrc": nrc, "tpin": "1001234567", "passportNumber": "", "zraVerifiedName": "", "gender": "Female",
            "maritalStatus": "Single", "birthDate": "1990-04-12"},
        "employmentInfo": {"residentialAddress": "Plot 12, Kabulonga, Lusaka", "occupation": "Employed", "employerName": "Unit Mining Ltd", "nationality": "Zambia", "principalObjectiveOfLoan": "School fees", "nextOfKinName": "Mwila Banda",
            "nextOfKinPhone": "961234567", "nextOfKinEmail": "", "nextOfKinRelationship": "Sibling"},
        "documents": documents, "collateral": {"items": []}, "guarantors": []}


def start_draft(email, *, nrc=NRC, files=None, verified=True):
    """A finished draft with its files, as the application form leaves it. `files` are the purpose's own, by slot."""
    files, token, documents = files or {}, secrets.token_hex(24), {}
    for slot in [*SLOTS, *files]:
        content = files.get(slot) or (PNG if slot == "passportPhoto" else PDF)
        photo = content.startswith(b"\x89PNG")
        filename, kind = slot.replace(".", "-") + (".png" if photo else ".pdf"), "image/png" if photo else "application/pdf"
        stored = put_blob(f"drafts/{email}/personal.documents.{slot}-{filename}", content, contentType=kind)
        documents[f"personal.documents.{slot}"] = {**stored, "filename": filename, "contentType": kind, "size": len(content), **({"sha256": hash_of(content)} if slot.startswith(("buyout.", "npa.")) else {})}
    kv.set(f"draftToken:{token}", email, ex=600)
    kv.set(f"draft:{email}", {"id": str(uuid.uuid4()), "loanType": "personal", "personalData": form_data(email, nrc=nrc, files=files), "documents": documents, **({"verified": {"channel": "email", "value": email}} if verified else {})}, ex=600)
    return token


def submit(email=None, purpose=None, *, amount=65000, tenure=24, income="25000", commitments="3000", nrc=NRC, files=None, verified=True, client=None, token=None, **changes):
    """POST /applications, as the form sends it. `purpose` is the body's own; a quotation or letter is uploaded for
    every loan and account that needs one, unless `files` says which were."""
    email = email or f"applicant-{uuid.uuid4().hex[:10]}@unit.test"
    if files is None:
        asked = purpose if isinstance(purpose, dict) else {}
        files = {f"buyout.{index}.quotation": pdf() for index, loan in enumerate(asked.get("loans") or []) if loan.get("kind") != "internal"}
        files.update({f"npa.{index}.letter": pdf() for index, account in enumerate(asked.get("accounts") or []) if account.get("letter")})
    token = token or start_draft(email, nrc=nrc, files=files, verified=verified)
    body = {"submissionKey": f"unit-{uuid.uuid4()}", "loanType": "personal", "data": form_data(email, nrc=nrc, files=files), "loanData": {"amount": amount, "tenure": tenure, "productId": "personal", "income": income, "commitments": commitments},
        "consents": {"dataProcessing": True, "crb": True}, "location": {"latitude": -15.416667, "longitude": 28.283333, "accuracy": 12.4}, **({"purpose": purpose} if purpose is not None else {}), **changes}
    return (client or Client()).post("/api/v1/applications", data=json.dumps(body), content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}")


def row_of(id, table="applications"):
    return fetch_one(f"SELECT * FROM {table} WHERE id=%s", [id])


def rows_of(table, application_id, order="created_at, id"):
    return fetch_all(f"SELECT * FROM {table} WHERE application_id=%s ORDER BY {order}", [application_id])


def audits_of(id, action=None):
    return fetch_all("SELECT action, actor_id, detail, at FROM audit_log WHERE entity_id=%s" + (" AND action=%s" if action else "") + " ORDER BY id", [str(id), *([f"application.{action}"] if action else [])])


def bureau_report(accounts, *, nrc=NRC):
    """A credit report with these accounts, as a credit check stores it."""
    return build_stored_report({"responseCode": 200, "reportData": {"header": {"requestNo": secrets.randbelow(10**6)}, "personalProfile": {"nationalID": nrc, "fullName": "Thandiwe Banda"}, "scoreOutput": {"grade": "HH", "positiveScore": "549"},
        "summary": {}, "accountList": accounts}}, {"nrc": nrc})


def file_report(id, accounts, *, nrc=NRC):
    built = bureau_report(accounts, nrc=nrc)
    return fetch_one("INSERT INTO crb_reports (application_id, provider, score, report) VALUES (%s, 'product109', %s, %s::jsonb) RETURNING *", [id, built["score"], dumps(built["report"])])


class Case:
    """One application, and the people who handle it."""

    def __init__(self, office, id):
        self.office, self.id, self._applicant = office, str(id), None

    @property
    def row(self):
        return row_of(self.id)

    @property
    def buyouts(self):
        return rows_of("loan_buyouts", self.id)

    @property
    def accounts(self):
        return rows_of("non_performing_accounts", self.id)

    @property
    def letters(self):
        return rows_of("clearance_letters", self.id)

    @property
    def payments(self):
        return rows_of("loan_settlements", self.id, "initiated_at, id")

    @property
    def applicant(self):
        if self._applicant is None:
            self._applicant = Person("customer", email=self.row["applicant_email"], name="Thandiwe Banda")
        return self._applicant

    def path(self, rest=""):
        return f"/applications/{self.id}{rest}"

    def view(self, person=None):
        answer = (person or self.office.admin).read(self.path("/obligations"))
        assert answer.status_code == 200, answer.content
        return answer.json()

    def under_current_rules(self):
        """As if the case had been filed under the rules now in force."""
        execute("UPDATE application_purposes SET policy_version=%s WHERE application_id=%s", [loan_policy.current_version(), self.id])
        return self

    def needs(self):
        return [need["code"] for need in self.view()["requirements"]]

    def act(self, person, action, **body):
        return person.send(self.path("/actions"), {"action": action, "version": self.row["version"], **body})

    def move(self, person, action, **body):
        return self.act(person, "transition", actionId=action, **body)

    def taken(self):
        """Taken by the officer, at the appraisal stage."""
        answer = self.move(self.office.officer, "start_review")
        assert answer.status_code == 200, answer.content
        return self

    def verify(self, index=0, person=None, **changes):
        """The verification officer confirms one loan's figures, by default exactly as stated."""
        buyout = self.buyouts[index]
        value = {"decision": "VERIFIED", "comments": "Checked with the creditor by phone", "settlementAmount": str(buyout["stated_settlement"] or 0), "balance": str(buyout["stated_balance"] or 0), "monthlyRepayment": str(buyout["stated_repayment"] or 0),
            "confirmation": confirmation(), **({"creditorAccepts": True} if buyout["kind"] == "non_performing" else {}), **changes}
        return (person or self.office.verifier).send(self.path(f"/buyouts/{buyout['id']}/decision"), value)

    def verified(self):
        for index in range(len(self.buyouts)):
            answer = self.verify(index)
            assert answer.status_code == 200, answer.content
        return self

    def judge_letter(self, decision="VERIFIED", index=-1, person=None, **changes):
        value = {"decision": decision, "comments": "Called the issuer", "confirmation": confirmation(), **changes}
        return (person or self.office.verifier).send(self.path(f"/clearance-letters/{self.letters[index]['id']}/decision"), value)

    def to_approval(self):
        """As the case stands once the officer has worked it and recommended approval."""
        officer, row = self.office.officer, self.row
        execute("UPDATE applications SET state='pending_approval', status='pending_approval', assigned_officer=%s, version=version+1 WHERE id=%s", [officer.id, self.id])
        execute("INSERT INTO appraisals (application_id, kind, verdict, amount, tenure, rationale, officer_id, officer_name) VALUES (%s, 'recommendation', 'approve', %s, %s, 'Good', %s, %s)", [self.id, row["amount"], row["tenure"], officer.id, officer.name])
        return self

    def approve(self, person=None, **body):
        return self.move(person or self.office.approver, "approve", rationale="Within policy", **body)

    def accepted(self):
        """Approved, and the applicant has accepted the offer: the case is ready to be paid out."""
        answer = self.to_approval().approve()
        assert answer.status_code == 200, answer.content
        answer = self.applicant.send(f"/me/applications/{self.id}/accept", {"agreed": True})
        assert answer.status_code == 200, answer.content
        # Whoever pays loans out and whoever confirms it both work on this stage, whoever holds the case.
        execute("UPDATE applications SET state_assignee=NULL, assigned_officer=%s WHERE id=%s", [self.office.payer.id, self.id])
        return self

    def pay(self, component="settlement", index=0, person=None, key=None, **body):
        value = {"component": component, "idempotencyKey": key or uuid.uuid4().hex, **({"buyoutId": str(self.buyouts[index]["id"])} if component == "settlement" else {}), **body}
        return (person or self.office.payer).send(self.path("/settlements"), value)

    def started(self, component="settlement", index=0):
        answer = self.pay(component, index)
        assert answer.status_code == 200, answer.content
        return answer.json()["payment"]["id"]

    def prove(self, payment, *kinds, person=None):
        for kind in kinds or ("payment_proof", "settlement_confirmation"):
            answer = (person or self.office.payer).upload(self.path(f"/settlements/{payment}/documents?kind={kind}"))
            assert answer.status_code == 200, answer.content

    def confirm(self, payment, person=None, **changes):
        return (person or self.office.checker).send(self.path(f"/settlements/{payment}/confirm"), {"paymentReference": f"BANK-{payment}", "paymentDate": day(), "confirmationReference": "ZB-CLEAR-1", **changes})

    def settle(self, component="settlement", index=0):
        """One payment: started, proved and confirmed."""
        payment = self.started(component, index)
        self.prove(payment, *(("payment_proof",) if component == "top_up" else ()))
        answer = self.confirm(payment)
        assert answer.status_code == 200, answer.content
        return payment

    def close(self, index=0, person=None, **changes):
        return (person or self.office.checker).send(self.path(f"/buyouts/{self.buyouts[index]['id']}/close"), {"reference": "GL-2026-118", "note": "Agreed with the LMS ledger", **changes})


class Office:
    """Staff who settle loans. The verification officer's role is one an administrator made for it."""

    def __init__(self):
        new_role("verification_officer", ["obligations.verify"])
        self.admin, self.verifier = Person("admin"), Person("verification_officer")
        self.officer, self.approver, self.payer, self.checker = (Person("loan_officer") for _ in range(4))

    def file(self, purpose=None, **options):
        answer = submit(purpose=purpose, **options)
        assert answer.status_code == 200, answer.content
        return Case(self, answer.json()["id"])

    def external(self, *loans, purpose="EXTERNAL_LOAN_BUYOUT", **options):
        return self.file({"type": purpose, "loans": list(loans) or [external()]}, **options)

    def clearance(self, *accounts, **options):
        return self.file({"type": "NON_PERFORMING_ACCOUNT_CLEARANCE", "accounts": list(accounts) or [declared()]}, **options)

    def own_loan(self, email, *, amount=20000, nrc=NRC, status="disbursed", lms_reference="LN-1", **changes):
        """A loan already paid out to this borrower."""
        values = {"reference": f"OLD-{uuid.uuid4().hex[:10]}", "submission_key": uuid.uuid4().hex, "loan_type": "personal", "product_id": "personal", "applicant_email": email, "applicant_name": "Thandiwe Banda", "amount": amount, "tenure": 12,
            "approved_amount": amount, "approved_tenure": 12, "total_repayable": 21175, "monthly_instalment": "1764.58", "data": dumps(form_data(email, nrc=nrc)), "status": status, "state": "paid_out",
            "workflow_version": get_published_workflow()["version"], "lms_reference": lms_reference, **changes}
        return fetch_one(f"INSERT INTO applications ({','.join(values)}) VALUES ({','.join('%s::jsonb' if key == 'data' else '%s' for key in values)}) RETURNING *", list(values.values()))


@pytest.fixture
def blobs(tmp_path, settings):
    """Uploads kept in a folder of this test's own."""
    settings.LOCAL_BLOB_DIR = tmp_path / "blob"
    return settings.LOCAL_BLOB_DIR


@pytest.fixture
def told(monkeypatch):
    """What people would be told: (task name, its arguments without the address of the site)."""
    sent = []
    monkeypatch.setattr(obligation_notices, "enqueue", lambda task, *args: sent.append((task.name.rsplit(".", 1)[-1], *args[:-1])))
    return sent


@pytest.fixture
def office(blobs, db):
    """The feature switched on, with the people who use it. Offers need no drawn signature here."""
    call_command("ensure_defaults", verbosity=0)  # a test that commits leaves the tables empty after it
    invalidate()
    set_policy()
    set_setting("offers", {**get_setting("offers"), "requireSignature": False})
    yield Office()
    invalidate()
    clear_roles_cache()
