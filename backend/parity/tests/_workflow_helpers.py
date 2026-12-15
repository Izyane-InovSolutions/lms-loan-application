"""Building blocks for the workflow group's tests: a submitted case, and moving it along.

Submitting copies the approach of _applications_helpers.py (owned by another group, so it is
copied rather than imported): the applicant confirms their email, starts a draft, uploads
every document and posts POST /api/v1/applications. Setup steps are never recorded.

The default workflow (GET /api/v1/admin/workflow, legacy v1):

    submitted (Pre-screening)  --start_review (claim)-->  appraisal (work=terms)
    appraisal  --appraised-->  in_review (work=underwriting)  --underwritten-->  decision
    decision   --recommend-->  pending_approval
    pending_approval  --approve | reject | return (all four-eyes)-->  approved | declined | in_review
    approved (offer, onAccept accepted)  -->  accepted (handToLms)  --pay_out-->  paid_out

Who does what here: the loan officer works the case and recommends; the sales manager decides
(four eyes: not the one who recommended); the customer accepts and signs.
"""

import base64
import time
import uuid

from harness import db, mail, people

CUSTOMER_EMAIL = people.email("customer")
APPLICANT_NRC = "123456/10/1"

# The smallest files the backend's type sniffing accepts (api/_lib/fileChecks.js: magic bytes).
PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)
SIGNATURE = {"name": "Chipo Customer", "method": "drawn", "image": "data:image/png;base64," + base64.b64encode(PNG).decode()}

PERSONAL_SLOTS = ("payslips", "bankStatements", "nrcCopy", "tpin", "passportPhoto")
LOCATION = {"latitude": -15.416667, "longitude": 28.283333, "accuracy": 12.4}

# Values that change between runs inside a case body (Api.request(mask=…)):
# - size: generated PDFs print today's date, so their size moves with the calendar;
# - at: contactVerification.at is epoch milliseconds (other `at`s are ISO times anyway);
# - verifications: keyed by document id, and the harness normalises values, not keys.
#   Tests that write verifications assert their content themselves.
CASE_MASK = ("size", "at", "verifications")
# After an upload with no known slot: Node names it extra.<ms>, response.<ms> or
# stage.<kind>.upload.<ms> (Date.now()), so `slot` is hidden too and tests assert the prefix.
UPLOAD_MASK = CASE_MASK + ("slot",)

# GET /applications/{id} once the case holds an offer consent. The contract now lists consent
# type `offer` and its methods, so these reads are validated like any other.
OFFER_CONSENT_GET = {}


def case_path(case_id: str, suffix: str = "") -> str:
    return f"/api/v1/applications/{case_id}{suffix}"


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Submitting
# ---------------------------------------------------------------------------


def draft_path(slot: str) -> str:
    return f"personal.documents.{slot}"


def personal_data(email: str = CUSTOMER_EMAIL, *, collateral=None) -> dict:
    """The personal wizard's data for a salaried Zambian, every document attached."""
    documents = {slot: {"__draftFile__": draft_path(slot)} for slot in PERSONAL_SLOTS}
    documents.update({"custom": {}, "collateral": []})
    return {
        "personalInfo": {
            "firstName": "Chipo", "middleName": "", "surname": "Customer", "phone": "971234567", "email": email,
            "nrc": APPLICANT_NRC, "tpin": "1001234567", "passportNumber": "", "zraVerifiedName": "",
            "gender": "Female", "maritalStatus": "Single", "birthDate": "1990-04-12",
        },
        "employmentInfo": {
            "residentialAddress": "Plot 12, Kabulonga, Lusaka", "occupation": "Employed", "employerName": "Parity Mining Ltd",
            "nationality": "Zambia", "principalObjectiveOfLoan": "School fees", "nextOfKinName": "Mwila Customer",
            "nextOfKinPhone": "961234567", "nextOfKinEmail": "", "nextOfKinRelationship": "Sibling",
        },
        "documents": documents,
        "collateral": {"items": collateral or []},
        "guarantors": [],
    }


BOUNDARY = "parity-boundary-wf-5c1e"


def multipart(fields: dict, file: tuple | None = None) -> tuple[bytes, dict]:
    """A multipart/form-data body encoded up front (the harness needs request.content).
    `file` is (field name, filename, bytes, content type)."""
    parts = []
    for name, value in fields.items():
        parts.append(f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    if file:
        name, filename, content, content_type = file
        head = f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'
        parts.append(head.encode() + content + b"\r\n")
    parts.append(f"--{BOUNDARY}--\r\n".encode())
    return b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}


def upload(api, path: str, *, fields=None, content: bytes = PDF, filename: str = "file.pdf",
           content_type: str = "application/pdf", headers=None, **kwargs):
    """A multipart POST with one `file` (and `fields`), as the workspace's upload buttons send."""
    body, ct = multipart(fields or {}, ("file", filename, content, content_type))
    return api.post(path, data=body, headers={**ct, **(headers or {})}, **kwargs)


def _verification_ticket(api, email: str) -> str:
    api.post("/api/v1/verification/start", json={"channel": "email", "email": email}, record=False, check_contract=False, expect=200)
    code = mail.latest_code(email)
    r = api.post("/api/v1/verification/check", json={"channel": "email", "email": email, "code": code},
                 record=False, check_contract=False, expect=200)
    return r.json()["ticket"]


def submit(anon, *, email: str = CUSTOMER_EMAIL, amount=5000, tenure=6, income="25000", collateral=None) -> dict:
    """The applicant files a personal application (nothing recorded). Returns {id, reference}."""
    data = personal_data(email, collateral=collateral)
    ticket = _verification_ticket(anon, email)
    r = anon.post("/api/draft", json={"email": email, "loanType": "personal", "currentStep": 0, "personalData": data,
                                      "verificationTicket": ticket}, record=False, check_contract=False, expect=200)
    token = r.json()["draftToken"]
    for slot in PERSONAL_SLOTS:
        content = PNG if slot == "passportPhoto" else PDF
        upload(anon, "/api/draft/documents", fields={"fieldKey": draft_path(slot)}, content=content,
               filename=f"{slot}.{'png' if content is PNG else 'pdf'}", content_type="application/octet-stream",
               headers=bearer(token), record=False, check_contract=False, expect=200)
    body = {
        "submissionKey": f"parity-{uuid.uuid4()}",
        "loanType": "personal",
        "data": data,
        "loanData": {"amount": amount, "tenure": tenure, "productId": "personal", "income": income, "commitments": "0"},
        "consents": {"dataProcessing": True, "crb": True},
        "location": dict(LOCATION),
    }
    r = anon.post("/api/v1/applications", json=body, headers=bearer(token), record=False, expect=200)
    mail.clear()
    return r.json()


# ---------------------------------------------------------------------------
# Waiting for background work
# ---------------------------------------------------------------------------


def wait_until(api, path: str, ready, *, timeout: float = 20.0, interval: float = 0.25) -> dict:
    """GETs `path` unrecorded until `ready(body)` holds and two reads in a row agree, so the
    background work (afterResponse) has settled before anything recorded happens."""
    deadline = time.monotonic() + timeout
    last = None
    while True:
        body = api.get(path, record=False, check_contract=False).json()
        if ready(body) and body == last:
            return body
        last = body
        if time.monotonic() > deadline:
            raise AssertionError(f"{path} did not settle within {timeout}s")
        time.sleep(interval)


def settled_case(api, case_id: str, ready=lambda case: True, **kwargs) -> dict:
    """The case once its prescreen is filed and nothing is changing it any more."""
    return wait_until(api, case_path(case_id), lambda case: case.get("prescreen") is not None and ready(case), **kwargs)


# The submit's "New application" bell rows, and those whose email is still to go out. Both
# backends insert every row first, then email the people one at a time and stamp emailed_at
# after each send; demo users and those who switched staff emails off are never emailed.
_NEW_CASE_EMAILS = """
    SELECT count(*),
           count(*) FILTER (WHERE n.emailed_at IS NULL AND NOT u.is_demo
                            AND coalesce(u.notification_prefs ->> 'email', 'true') <> 'false')
    FROM notifications n JOIN users u ON u.id = n.user_id
    WHERE n.application_id = %s AND n.type = 'new_application'"""


def staff_emails_sent(admin, case_id: str, *, timeout: float = 20.0, interval: float = 0.1) -> None:
    """Waits until the submit has emailed staff about the new case. Node sends these after its
    response, and after the credit report, so a settled case doesn't mean they went out: a
    mailbox cleared earlier receives them later (the officer's "New application" email in
    test_assign). Django sends them before responding, so this returns at once there."""
    settings = admin.get("/api/v1/settings", record=False, check_contract=False, expect=200).json()["settings"]
    if not settings["notifications"]["staffEmail"]:
        return
    deadline = time.monotonic() + timeout
    with db.connect() as conn:
        while True:
            rows, unsent = conn.execute(_NEW_CASE_EMAILS, (case_id,)).fetchone()
            if rows and not unsent:
                return
            if time.monotonic() > deadline:
                raise AssertionError(f"case {case_id}: {rows} new-application notifications, {unsent} not emailed within {timeout}s")
            time.sleep(interval)


def new_case(anon, admin, **kwargs) -> dict:
    """A submitted case whose submit background work (prescreen, credit report, emails) is done."""
    created = submit(anon, **kwargs)
    case = settled_case(admin, created["id"], lambda c: bool(c["crbReports"]))
    staff_emails_sent(admin, created["id"])
    mail.clear()
    return case


def mail_quiet(wait: float = 1.0) -> None:
    """Gives fire-and-forget email a moment, then empties Mailpit."""
    time.sleep(wait)
    mail.clear()


# ---------------------------------------------------------------------------
# Acting
# ---------------------------------------------------------------------------


def version_of(api, case_id: str) -> int:
    """The case's version as `api` reads it; 0 when they can't read it (their request is then
    refused before its version is looked at)."""
    body = api.get(case_path(case_id), record=False, check_contract=False).json()
    return body["application"]["version"] if "application" in body else 0


def act(api, case_id: str, action: str, *, version=None, record: bool = True, expect=200, mask=CASE_MASK, **body):
    """POST /actions with the case's current version (read unrecorded) unless one is given."""
    if version is None:
        version = version_of(api, case_id)
    return api.post(case_path(case_id, "/actions"), json={"action": action, "version": version, **body},
                    record=record, expect=expect, mask=mask)


def events_of(case: dict, *types) -> list:
    return [event for event in case["events"] if not types or event["type"] in types]


def messages(case: dict) -> list:
    """The timeline's messages, newest first."""
    return [event["message"] for event in case["events"]]


def subjects_to(address: str, *, at_least: int = 1, wait: float = 5.0) -> list:
    return sorted(message["Subject"] for message in mail.messages_to(address, at_least=at_least, wait=wait))


def audit_actions(admin, case_id: str) -> list:
    """The audit log's actions for one case, oldest first (unrecorded). Case views are left out:
    how many there are depends on how often a test polled for background work."""
    r = admin.get(f"/api/v1/audit?entity=application:{case_id}", record=False, check_contract=False, expect=200).json()
    return [entry["action"] for entry in reversed(r["entries"]) if entry["action"] != "application.viewed"]


def stage_document(case: dict, kind: str) -> dict:
    return next(document for document in case["stageDocuments"] if document["kind"] == kind)


# ---------------------------------------------------------------------------
# Moving a case along the default workflow (setup: nothing recorded)
# ---------------------------------------------------------------------------


def setup_act(api, case_id: str, action: str, **body) -> dict:
    return act(api, case_id, action, record=False, **body).json()


def to_appraisal(officer, case_id: str) -> dict:
    """The officer starts the review (a claiming move: they become the case's officer)."""
    return setup_act(officer, case_id, "start_review")


def to_underwriting(officer, case_id: str) -> dict:
    to_appraisal(officer, case_id)
    setup_act(officer, case_id, "save_terms")
    return setup_act(officer, case_id, "transition", actionId="appraised")


def verify_documents(officer, case_id: str, case: dict) -> dict:
    for document in case["documents"]:
        if document["source"] in ("applicant", "staff"):
            officer.post(case_path(case_id, "/verifications"), json={"target": "document", "id": document["id"], "status": "verified"},
                         record=False, expect=200)
    return officer.get(case_path(case_id), record=False, check_contract=False).json()


def to_decision(officer, case_id: str, case: dict) -> dict:
    to_underwriting(officer, case_id)
    verify_documents(officer, case_id, case)
    return setup_act(officer, case_id, "transition", actionId="underwritten")


def to_pending_approval(officer, case_id: str, case: dict) -> dict:
    to_decision(officer, case_id, case)
    return setup_act(officer, case_id, "recommend", verdict="approve", rationale="Affordable and well documented.")


def offer_ready(case: dict) -> bool:
    """The offer letter is made and emailed (background work after approval)."""
    return any(d["kind"] == "offer_letter" and d["status"] == "sent" for d in case["stageDocuments"]) and any(
        event["message"].startswith("Sent to the applicant to sign: Offer letter") for event in case["events"])


def accepted_ready(case: dict) -> bool:
    """The facility letter the Loan Booking stage sends is made and emailed."""
    return any(d["kind"] == "loan_agreement" and d["status"] == "sent" for d in case["stageDocuments"]) and any(
        event["message"].startswith("Sent to the applicant to sign: Facility letter") for event in case["events"])


def to_offer(officer, manager, case_id: str, case: dict, **decide) -> dict:
    """Recommended by the officer, approved by the manager (four eyes); waits for the offer letter."""
    to_pending_approval(officer, case_id, case)
    setup_act(manager, case_id, "decide", verdict="approve", rationale="Agreed.", **decide)
    settled = settled_case(manager, case_id, offer_ready)
    mail_quiet(0.5)
    return settled


def to_accepted(officer, manager, customer, case_id: str, case: dict) -> dict:
    to_offer(officer, manager, case_id, case)
    customer.post(f"/api/v1/me/applications/{case_id}/accept", json={"agreed": True, "signature": SIGNATURE}, record=False, expect=200)
    settled = settled_case(manager, case_id, accepted_ready)
    mail_quiet(0.5)
    return settled
