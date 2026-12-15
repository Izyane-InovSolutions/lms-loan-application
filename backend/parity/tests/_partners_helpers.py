"""Setup for the partners, privacy and ZRA tests (partners-privacy-zra group).

A partner-queue case needs, in this order (all through the API except the partner users):
  1. Two MoU partners in Settings → Partners (PUT /api/v1/settings/partners).
  2. The built-in personal product pre-approved for the first one (PUT /api/v1/settings/products).
  3. That partner's staff list, holding the applicant's NRC (POST /admin/partners/{id}/staff).
  4. A partner_staff user per partner (harness/db.py create_user(..., partner_id=…)): the API
     can invite one, but only by email link, which is slow and adds nothing here.
  5. An applicant's submission (their own draft token: verification code → ticket → draft →
     uploads → POST /api/v1/applications), then waiting for the after-response chain
     (prescreen, credit report, enterPreApproval) to put the case in the partner's queue.

The applicant flow follows api/draft/index.js, api/draft/documents.js and
api/_handlers/applications.js (submitApplication). Every setup step is unrecorded.
"""

import re
import time
import uuid
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from harness import db, mail
from harness.client import Api

# --- Partners -------------------------------------------------------------------------

ACME = "acme-mining"
ZAMCO = "zamco-foods"
PARTNERS = [
    {"id": ACME, "name": "Acme Mining", "mouReference": "MOU-ACME-01", "mouEndsOn": "2099-12-31", "active": True},
    {"id": ZAMCO, "name": "Zamco Foods", "mouReference": "MOU-ZAM-07", "mouEndsOn": "2099-12-31", "active": True},
]

ACME_STAFF = ("hr@acme.parity.test", "Hilda Acme-HR")
ZAMCO_STAFF = ("hr@zamco.parity.test", "Zebron Zamco-HR")
UNLINKED_STAFF = ("hr@nowhere.parity.test", "Nora No-Partner")

APPLICANT_EMAIL = "thandiwe@parity.test"
APPLICANT_NRC = "123456/10/1"
OTHER_APPLICANT_EMAIL = "mwansa@parity.test"
OTHER_APPLICANT_NRC = "654321/20/1"

STAFF_CSV = (
    "nrc,employee_number,name\n"
    f"{APPLICANT_NRC},EMP-0001,Thandiwe Banda\n"
    "145131/10/1,EMP-01001,Mwila Banda\n"
    "224324/47/1,EMP-01002,Chanda Phiri\n"
)


SAMPLES = Path(__file__).resolve().parents[3] / "docs" / "samples"


def sample_csv() -> str:
    """docs/samples/staff-list-sample.csv as the browser reads it (File.text(): the bytes as UTF-8)."""
    return (SAMPLES / "staff-list-sample.csv").read_bytes().decode("utf-8")


def sample_xlsx_as_csv() -> str:
    """docs/samples/staff-list-sample.xlsx turned into CSV text as the browser does it before uploading
    (src/admin/staffListFile.js staffCsvFromWorkbook): the "Staff list" sheet, each non-empty row's
    cells trimmed, at least 3 columns wide, quoted when they hold `",;` or a newline, joined by \\n."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    with zipfile.ZipFile(SAMPLES / "staff-list-sample.xlsx") as book:
        workbook = ElementTree.fromstring(book.read("xl/workbook.xml"))
        rels = ElementTree.fromstring(book.read("xl/_rels/workbook.xml.rels"))
        targets = {rel.get("Id"): rel.get("Target") for rel in rels}
        sheets = {s.get("name"): s.get(f"{{{ns['r']}}}id") for s in workbook.find("m:sheets", ns)}
        target = targets[sheets.get("Staff list") or next(rid for name, rid in sheets.items() if name != "Instructions")]
        target = target.lstrip("/")
        target = target if target.startswith("xl/") else f"xl/{target}"
        shared = []
        if "xl/sharedStrings.xml" in book.namelist():
            for item in ElementTree.fromstring(book.read("xl/sharedStrings.xml")).findall("m:si", ns):
                shared.append("".join(t.text or "" for t in item.iter(f"{{{ns['m']}}}t")))
        sheet = ElementTree.fromstring(book.read(target))

    def column(ref: str) -> int:
        letters = re.match(r"[A-Z]+", ref).group(0)
        index = 0
        for letter in letters:
            index = index * 26 + ord(letter) - 64
        return index - 1

    lines = []
    for row in sheet.iter(f"{{{ns['m']}}}row"):
        cells = {}
        for cell in row.findall("m:c", ns):
            kind, value = cell.get("t"), cell.find("m:v", ns)
            if kind == "s":
                text = shared[int(value.text)]
            elif kind == "inlineStr":
                text = "".join(t.text or "" for t in cell.iter(f"{{{ns['m']}}}t"))
            else:
                text = value.text if value is not None else ""
            cells[column(cell.get("r"))] = (text or "").strip()
        if not any(cells.values()):
            continue
        width = max(max(cells) + 1, 3)
        row_cells = [cells.get(i, "") for i in range(width)]
        lines.append(",".join(f'"{c.replace(chr(34), chr(34) * 2)}"' if re.search(r'[",;\r\n]', c) else c for c in row_cells))
    return "\n".join(lines)


def set_partners(admin: Api, partners=PARTNERS) -> None:
    admin.put("/api/v1/settings/partners", json={"list": partners}, record=False, check_contract=False, expect=200)


def personal_product(admin: Api) -> dict:
    products = admin.get("/api/v1/products", record=False, check_contract=False, expect=200).json()["products"]
    return next(p for p in products if p["id"] == "personal")


def pre_approve_personal(admin: Api, partner_id: str = ACME, max_amount=20000) -> None:
    """The built-in personal product, pre-approved for `partner_id`'s employees."""
    product = personal_product(admin)
    keep = ("name", "tagline", "description", "enabled", "minAmount", "maxAmount", "exampleAmount", "minTenure",
            "maxTenure", "defaultTenure", "interestRate", "interestBasis", "facilityFee", "facilityFeeType",
            "loanType", "subcategory", "interestType", "eligibility", "documents", "collateral", "guarantors")
    entry = {key: product[key] for key in keep if key in product}
    entry["preApproval"] = {"enabled": True, "partnerId": partner_id, "maxAmount": max_amount}
    admin.put("/api/v1/settings/products", json={"personal": entry}, record=False, check_contract=False, expect=200)


def upload_staff_list(admin: Api, partner_id: str = ACME, csv: str = STAFF_CSV, **kwargs):
    kwargs.setdefault("record", False)
    return admin.post(f"/api/v1/admin/partners/{partner_id}/staff", json={"csv": csv}, **kwargs)


def create_partner_user(email: str, name: str, partner_id) -> str:
    conn = db.connect()
    try:
        return db.create_user(conn, email=email, name=name, role="partner_staff", partner_id=partner_id)
    finally:
        conn.close()


def partner_api(recorder, who=ACME_STAFF, actor: str | None = None) -> Api:
    api = Api(recorder, actor or who[0].split("@")[1].split(".")[0] + "_staff")
    api.login(who[0])
    return api


def partners_ready(admin: Api, *, staff_list: bool = True) -> None:
    """Steps 1–4: partners, the pre-approved product, Acme's staff list and the partner users."""
    set_partners(admin)
    pre_approve_personal(admin)
    if staff_list:
        upload_staff_list(admin, expect=200)
    create_partner_user(*ACME_STAFF, ACME)
    create_partner_user(*ZAMCO_STAFF, ZAMCO)
    create_partner_user(*UNLINKED_STAFF, None)


# --- An applicant's submission ---------------------------------------------------------

PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)
PERSONAL_SLOTS = ("payslips", "bankStatements", "nrcCopy", "tpin", "passportPhoto")
LOCATION = {"latitude": -15.416667, "longitude": 28.283333, "accuracy": 12.4}
BOUNDARY = "parity-partners-boundary"


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def personal_data(email: str, nrc: str, first: str = "Thandiwe", surname: str = "Banda") -> dict:
    documents = {slot: {"__draftFile__": f"personal.documents.{slot}"} for slot in PERSONAL_SLOTS}
    documents.update({"custom": {}, "collateral": []})
    return {
        "personalInfo": {
            "firstName": first, "middleName": "", "surname": surname, "phone": "971234567", "email": email,
            "nrc": nrc, "tpin": "1001234567", "passportNumber": "", "zraVerifiedName": "", "gender": "Female",
            "maritalStatus": "Single", "birthDate": "1990-04-12",
        },
        "employmentInfo": {
            "residentialAddress": "Plot 12, Kabulonga, Lusaka", "occupation": "Accountant", "employerName": "Acme Mining",
            "nationality": "Zambia", "principalObjectiveOfLoan": "School fees", "nextOfKinName": "Mwila Banda",
            "nextOfKinPhone": "961234567", "nextOfKinEmail": "", "nextOfKinRelationship": "Sibling",
        },
        "documents": documents,
        "collateral": {"items": []},
        "guarantors": [],
    }


def _multipart(field_key: str, filename: str, content: bytes) -> tuple[bytes, dict]:
    body = (
        f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="fieldKey"\r\n\r\n{field_key}\r\n'
        f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + content + f"\r\n--{BOUNDARY}--\r\n".encode()
    return body, {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}


def start_draft(api: Api, email: str, data: dict) -> str:
    """Verification code → ticket → a new draft. Returns the draft token."""
    api.post("/api/v1/verification/start", json={"channel": "email", "email": email}, record=False, check_contract=False, expect=200)
    code = mail.latest_code(email)
    ticket = api.post("/api/v1/verification/check", json={"channel": "email", "email": email, "code": code},
                      record=False, check_contract=False, expect=200).json()["ticket"]
    r = api.post("/api/draft", json={"email": email, "loanType": "personal", "currentStep": 0, "personalData": data,
                                     "verificationTicket": ticket}, record=False, check_contract=False, expect=200)
    return r.json()["draftToken"]


def upload_documents(api: Api, token: str) -> None:
    for slot in PERSONAL_SLOTS:
        content = PNG if slot == "passportPhoto" else PDF
        body, headers = _multipart(f"personal.documents.{slot}", f"{slot}.{'png' if content is PNG else 'pdf'}", content)
        api.post("/api/draft/documents", data=body, headers={**headers, **bearer(token)}, record=False, check_contract=False, expect=200)


def submit(api: Api, *, email: str = APPLICANT_EMAIL, nrc: str = APPLICANT_NRC, amount: int = 5000, tenure: int = 6,
           first: str = "Thandiwe", surname: str = "Banda", keep_draft: bool = False) -> dict:
    """An applicant files a personal application with their own draft token. Returns {id, reference}.
    `keep_draft`: afterwards, start a new (unsubmitted) draft for the same email as well."""
    data = personal_data(email, nrc, first, surname)
    token = start_draft(api, email, data)
    upload_documents(api, token)
    body = {
        "submissionKey": f"parity-{uuid.uuid4()}",
        "loanType": "personal",
        "data": data,
        "loanData": {"amount": amount, "tenure": tenure, "productId": "personal", "income": "25000", "commitments": "0"},
        "consents": {"dataProcessing": True, "crb": True},
        "location": dict(LOCATION),
    }
    r = api.post("/api/v1/applications", json=body, headers=bearer(token), record=False, check_contract=False, expect=200)
    return r.json()


def wait_for_case(admin: Api, application_id: str, ready=lambda case: True, timeout: float = 20.0) -> dict:
    """The staff case, once the submit's background work has stopped changing it."""
    deadline = time.monotonic() + timeout
    last = None
    while True:
        case = admin.get(f"/api/v1/applications/{application_id}", record=False, check_contract=False).json()
        settled = case.get("prescreen") is not None and ready(case)
        if settled and case == last:
            return case
        last = case if settled else None
        if time.monotonic() > deadline:
            raise AssertionError(f"case {application_id} did not settle: {str(case)[:400]}")
        time.sleep(0.3)


def at_stage(stage: str):
    return lambda case: (case.get("application", {}).get("preApproval") or {}).get("stage") == stage


def pending_request(admin: Api, anon: Api, **submit_kwargs) -> dict:
    """A case waiting in Acme's queue (stage partner). Returns {id, reference}."""
    filed = submit(anon, **submit_kwargs)
    wait_for_case(admin, filed["id"], at_stage("partner"))
    return filed


def audit_entries(admin: Api, action: str, **kwargs):
    """GET /api/v1/audit filtered to one action (recorded unless record=False)."""
    return admin.get(f"/api/v1/audit?action={action}", **kwargs)


def record_summarised(api: Api, response, **kwargs) -> None:
    """Records an exchange whose request body is too big for a snapshot: the request JSON
    becomes its byte count (send the request itself with record=False)."""
    api.recorder.add(api.actor, response, **kwargs)
    exchange = api.recorder.exchanges[-1]
    if "json" in exchange["request"]:
        exchange["request"]["json"] = f"<{len(response.request.content)} bytes>"


# --- ZRA -------------------------------------------------------------------------------------

def zra_uat_mode() -> bool:
    """PARITY_ZRA_UAT=1: the backend under test was started with the ZRA UAT gate open (see
    test_zra_uat.py for the environment it needs). Then test_zra_uat.py runs and test_zra.py
    (the closed gate) is skipped; otherwise the other way round. The shared stack (stack.sh,
    stack.env) keeps the gate closed, so by default only test_zra.py runs."""
    import os

    return os.environ.get("PARITY_ZRA_UAT") == "1"


def scrub(api: Api, old: str, new: str) -> None:
    """Replaces `old` by `new` in the last recorded request body (e.g. the stub's port, which
    differs per slot)."""
    import json as _json

    exchange = api.recorder.exchanges[-1]
    if "json" in exchange["request"]:
        exchange["request"]["json"] = _json.loads(_json.dumps(exchange["request"]["json"]).replace(old, new))
