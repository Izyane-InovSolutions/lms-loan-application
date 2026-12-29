"""Building blocks for tests that need an application, a draft or an upload.

Other groups can copy these. The usual way to get a submitted application:

    from tests._applications_helpers import submit_application, wait_for_case

    app = submit_application(anon)                         # the applicant, with their own draft token
    app = submit_application(signed_in("dsa"), assisted=True)   # an agent, with the customer's code
    case = wait_for_case(signed_in("admin"), app["id"])    # once the after-response work is done

`submit_application` does every setup step unrecorded (verification code, draft, uploads,
the consent code) and records only the POST /api/v1/applications itself (masked with MASK;
pass record=False to leave it out). Keyword overrides go to submission_body: `amount`,
`tenure`, `income` into loanData, `data_overrides` merged into the form data, and any
other keyword (branchId=…, referralCode=…, location=…) straight into the body.

Responses that carry a case reference or a draft record need mask=MASK when recorded.
Uploads go through `upload`/`post_multipart`, which pre-encode the multipart body (the
harness can't record a streamed `files=` request).

How an applicant gets a draft token (Node: api/draft/index.js, api/_handlers/verification.js):
  1. POST /api/v1/verification/start {channel: email, email}  → a six-digit code by email
  2. POST /api/v1/verification/check {channel, email, code}    → {ticket}
  3. POST /api/draft {email, loanType, personalData, verificationTicket} → {draftToken, draft}
An existing draft is resumed with POST /api/otp/request {purpose: resume} + /api/otp/verify.
"""

import re
import time
import uuid

from harness import config, mail
from stubs.applications import AI_PREFIX, LMS_METHODS

APPLICANT_EMAIL = "applicant@parity.test"
APPLICANT_NRC = "123456/10/1"

# The smallest files the backend's type sniffing accepts (api/_lib/fileChecks.js: magic bytes).
PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)

# Values no normaliser can know: the case reference carries the current year (LOS-2026-000001),
# and draft records keep epoch-millisecond times (savedAt, uploadedAt, verified.at, …).
MASK = ("reference", "at", "savedAt", "uploadedAt")
REFERENCE = re.compile(r"^LOS-\d{4}-\d{6}$")

# The personal product's required documents (GET /api/v1/products), as draft paths.
PERSONAL_SLOTS = ("payslips", "bankStatements", "nrcCopy", "tpin", "passportPhoto")
# Wrong codes the tests send on purpose; any other consentCode is a real, random one.
FIXED_CODES = {"000000", "111111", "222222"}
LOCATION = {"latitude": -15.416667, "longitude": 28.283333, "accuracy": 12.4}


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def draft_path(slot: str, loan_type: str = "personal") -> str:
    return f"{loan_type}.documents.{slot}"


def personal_data(email: str = APPLICANT_EMAIL, *, attach=PERSONAL_SLOTS, nrc: str = APPLICANT_NRC) -> dict:
    """The personal wizard's data, as the frontend sends it (src/pages/apply/formDefaults.js),
    for a salaried Zambian. Each slot in `attach` holds a draft-file marker."""
    documents = {slot: None for slot in PERSONAL_SLOTS}
    documents.update({slot: {"__draftFile__": draft_path(slot)} for slot in attach})
    documents.update({"custom": {}, "collateral": []})
    return {
        "personalInfo": {
            "firstName": "Thandiwe",
            "middleName": "",
            "surname": "Banda",
            "phone": "971234567",
            "email": email,
            "nrc": nrc,
            "tpin": "1001234567",
            "passportNumber": "",
            "zraVerifiedName": "",
            "gender": "Female",
            "maritalStatus": "Single",
            "birthDate": "1990-04-12",
        },
        "employmentInfo": {
            "residentialAddress": "Plot 12, Kabulonga, Lusaka",
            "occupation": "Employed",
            "employerName": "Parity Mining Ltd",
            "nationality": "Zambia",
            "principalObjectiveOfLoan": "School fees",
            "nextOfKinName": "Mwila Banda",
            "nextOfKinPhone": "961234567",
            "nextOfKinEmail": "",
            "nextOfKinRelationship": "Sibling",
        },
        "documents": documents,
        "collateral": {"items": []},
        "guarantors": [],
    }


def verification_ticket(api, email: str = APPLICANT_EMAIL) -> str:
    """Steps 1–2 above: the code the applicant is emailed, exchanged for a ticket."""
    api.post("/api/v1/verification/start", json={"channel": "email", "email": email}, record=False, check_contract=False, expect=200)
    code = mail.latest_code(email)
    r = api.post("/api/v1/verification/check", json={"channel": "email", "email": email, "code": code}, record=False, check_contract=False, expect=200)
    return r.json()["ticket"]


def start_draft(api, email: str = APPLICANT_EMAIL, *, data=None, assisted: bool = False, record: bool = False, **body) -> str:
    """A new personal draft for `email`; returns its draft token. The applicant confirms
    their email first; an agent (`assisted`, `api` signed in) needs no code."""
    payload = {"email": email, "loanType": "personal", "currentStep": 0, "personalData": data or personal_data(email), **body}
    if assisted:
        payload["assisted"] = True
    else:
        payload["verificationTicket"] = verification_ticket(api, email)
    r = api.post("/api/draft", json=payload, record=record, expect=200)
    return r.json()["draftToken"]


BOUNDARY = "parity-boundary-7d3f"


def multipart(fields: dict, file: tuple | None = None) -> tuple[bytes, dict]:
    """A multipart/form-data body, encoded up front. (The harness reads `request.content`
    to record and validate, which httpx can't give for a streamed `files=` upload, so
    uploads go through `data=<bytes>` with this body and its Content-Type.)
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


def post_multipart(api, path: str, fields: dict, file: tuple | None = None, *, headers=None, **kwargs):
    body, content_type = multipart(fields, file)
    return api.post(path, data=body, headers={**content_type, **(headers or {})}, **kwargs)


def upload(api, token: str, slot: str, *, content: bytes = PDF, filename: str | None = None, field_key: str | None = None,
           record: bool = False, expect=200, **kwargs):
    """POST /api/draft/documents for one slot of the personal form."""
    name = filename or f"{slot}.{'png' if content.startswith(b'\x89PNG') else 'pdf'}"
    return post_multipart(
        api,
        "/api/draft/documents",
        {"fieldKey": field_key or draft_path(slot)},
        ("file", name, content, "application/octet-stream"),
        headers=bearer(token),
        record=record,
        expect=expect,
        **kwargs,
    )


def upload_all(api, token: str, slots=PERSONAL_SLOTS) -> None:
    for slot in slots:
        upload(api, token, slot, content=PNG if slot == "passportPhoto" else PDF)


def consent_code(api, email: str = APPLICANT_EMAIL) -> str:
    """The code an agent's customer is emailed (purpose consent) and reads back."""
    api.post("/api/otp/request", json={"email": email, "purpose": "consent"}, record=False, check_contract=False, expect=200)
    return mail.latest_code(email)


def submission_body(email: str = APPLICANT_EMAIL, *, amount=5000, tenure=6, income="25000", data_overrides=None, **body_overrides) -> dict:
    """The body the wizard posts (src/pages/apply/DashboardPage.tailwind.jsx), for the
    built-in personal product, by the finder route (stated income)."""
    data = personal_data(email)
    for key, value in (data_overrides or {}).items():
        data[key] = {**data[key], **value} if isinstance(value, dict) and isinstance(data.get(key), dict) else value
    body = {
        "submissionKey": f"parity-{uuid.uuid4()}",
        "loanType": "personal",
        "data": data,
        "loanData": {"amount": amount, "tenure": tenure, "productId": "personal", "income": income, "commitments": "0"},
        "consents": {"dataProcessing": True, "crb": True},
        "location": dict(LOCATION),
    }
    body.update(body_overrides)
    return body


def submit_application(api, *, email: str = APPLICANT_EMAIL, assisted: bool = False, token: str | None = None,
                       body: dict | None = None, uploads=PERSONAL_SLOTS, record: bool = True, expect=200, **overrides) -> dict:
    """Files a personal application and returns {id, reference, token, body, response}.

    - The applicant (default): confirms their email, starts a draft, uploads every document.
    - `assisted=True`: `api` must be signed in as staff with applications.assist; the draft
      is started by them and the customer's consent code is requested and sent.
    - `token`: use this draft (and its uploads) instead of starting one.
    - `body`: the exact body to send; otherwise submission_body(email, **overrides).
    """
    if token is None:
        token = start_draft(api, email, assisted=assisted)
        upload_all(api, token, uploads)
    if body is None:
        body = submission_body(email, **overrides)
        if assisted:
            body["assisted"] = True
            body["consentCode"] = consent_code(api, email)
    # The harness masks responses, not requests: a body carrying the customer's emailed code
    # (random per run) is sent unrecorded, and what it filed is checked through later GETs.
    if body.get("consentCode") and body["consentCode"] not in FIXED_CODES:
        record = False
    r = api.post("/api/v1/applications", json=body, headers=bearer(token), record=record, expect=expect, mask=MASK)
    result = r.json()
    return {**result, "token": token, "body": body, "response": r}


def wait_for(api, path: str, ready, *, timeout: float = 15.0, interval: float = 0.5):
    """GETs `path` unrecorded until `ready(json)` holds (and twice in a row gives the same
    body), so background work has settled before the recorded GET."""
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


def wait_for_case(api, application_id: str, *, timeout: float = 15.0) -> dict:
    """The staff case once the submit's background work (ZRA check, prescreen, credit
    report, notifications, stage documents) has stopped changing it."""
    return wait_for(api, f"/api/v1/applications/{application_id}", lambda case: case.get("prescreen") is not None, timeout=timeout)


def wait_for_mail(address: str, subject_part: str, *, timeout: float = 10.0) -> dict:
    """The newest email to `address` whose subject contains `subject_part`."""
    deadline = time.monotonic() + timeout
    while True:
        found = [m for m in mail.messages_to(address, wait=0) if subject_part in m["Subject"]]
        if found:
            return found[0]
        if time.monotonic() > deadline:
            raise AssertionError(f"no email to {address} about {subject_part!r}")
        time.sleep(0.2)


# ---------------------------------------------------------------------------
# Settings an admin changes for a test (unrecorded setup)
# ---------------------------------------------------------------------------

def put_setting(admin, key: str, value: dict) -> dict:
    return admin.put(f"/api/v1/settings/{key}", json=value, record=False, check_contract=False, expect=200).json()


def use_ai_stub(admin, model: str = "stub-ok", **extra) -> None:
    """Settings → AI: the OpenAI-compatible stand-in in stubs/applications.py. The model
    name picks its behaviour (stub-ok, stub-busy, stub-bad). It reads images, not PDFs."""
    put_setting(admin, "ai", {
        "enabled": True, "insights": True, "provider": "openai-compatible", "fallback": False, "fallbacks": [],
        "openaiCompatibleBaseUrl": config.STUB_URL + AI_PREFIX, "openaiCompatibleModel": model, **extra,
    })


def use_lms_stub(admin) -> None:
    """Settings → LMS connection: the Frappe stand-in in stubs/applications.py (token auth)."""
    put_setting(admin, "lmsConnection", {
        "enabled": True, "baseUrl": config.STUB_URL, "authMethod": "token", "apiKey": "stub-key", "apiSecret": "stub-secret",
        "methods": LMS_METHODS, "referenceField": "los_reference", "statusField": "loan_application_status",
        "disbursedStatuses": ["Disbursed"], "timeoutSeconds": 10,
    })


# ---------------------------------------------------------------------------
# Keep-or-fix #4: the standalone endpoints (/api/draft*, /api/ai/*) get no-store, the
# same-origin check and a `code` on every error in Django. Tests that record them are
# marked @pytest.mark.fixed("#4") and call this on each response.
# ---------------------------------------------------------------------------

def check_fixed_4(response) -> None:
    if config.TARGET != "django":
        return
    assert "no-store" in response.headers.get("cache-control", ""), "keep-or-fix #4: standalone responses are no-store"
    if response.status_code >= 400 and "json" in response.headers.get("content-type", ""):
        assert response.json().get("code"), "keep-or-fix #4: every standalone error has a code"


def message_error(response, message, code):
    expected = {"message": message}
    if config.TARGET == "django":
        expected["code"] = code
    assert response.json() == expected
