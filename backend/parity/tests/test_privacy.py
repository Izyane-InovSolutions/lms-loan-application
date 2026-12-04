"""Data subject requests: search, export, preview, erase, and the request ledger.

api/_handlers/privacy.js. Keep-or-fix #5 (backend/docs/coverage/README.md) is open, so the
earlier privacy.* audit entries keep the erased person's email in clear, as Node does today.
"""

import json
import re
import urllib.parse

import pytest

from harness import db, people
from harness.client import Api
from tests import _partners_helpers as h

BASE = "/api/v1/admin/data-requests"
LEDGER = f"{BASE}/ledger"
CUSTOMER = people.email("customer")
MISSING = "00000000-0000-4000-8000-000000000000"


def q(email: str, **extra) -> str:
    return "?" + urllib.parse.urlencode({"email": email, **extra})


@pytest.fixture
def admin(signed_in) -> Api:
    return signed_in("admin")


def file_case(admin: Api, anon: Api, email: str = CUSTOMER, **kwargs) -> dict:
    """A submitted personal application for `email`, settled (prescreen and credit report done)."""
    filed = h.submit(anon, email=email, **kwargs)
    h.wait_for_case(admin, filed["id"])
    return filed


def set_status(application_id: str, status: str) -> None:
    """Moving a case to approved or paid out takes the whole workflow; the status is what matters here."""
    conn = db.connect()
    try:
        conn.execute("UPDATE applications SET status = %s WHERE id = %s", (status, application_id))
    finally:
        conn.close()


def log_request(admin: Api, email: str, kind: str, **kwargs) -> dict:
    kwargs.setdefault("record", False)
    return admin.post(LEDGER, json={"email": email, "type": kind, **kwargs.pop("body", {})}, expect=200, **kwargs).json()


# --- GET /admin/data-requests: search ---------------------------------------------------------


def test_search_a_person_with_an_account_and_an_application(admin, anon, signed_in):
    signed_in("customer")  # a sign-in, so the account has lastLoginAt
    file_case(admin, anon)
    r = admin.get(f"{BASE}{q(CUSTOMER.upper())}", expect=200)
    body = r.json()
    assert body["email"] == CUSTOMER and body["account"] is not None and body["canErase"] is True
    assert body["documents"] == 5 and body["hasDraft"] is False and len(body["applications"]) == 1
    # The address is kept in clear in the audit entry (keep-or-fix #5).
    r = h.audit_entries(admin, "privacy.searched", expect=200)
    assert r.json()["entries"][0]["detail"] == {"email": CUSTOMER}


def test_search_someone_unknown(admin):
    admin.get(f"{BASE}{q('nobody@parity.test')}", expect=200)


def test_search_a_draft_only(admin, anon):
    h.start_draft(anon, h.APPLICANT_EMAIL, h.personal_data(h.APPLICANT_EMAIL, h.APPLICANT_NRC))
    assert admin.get(f"{BASE}{q(h.APPLICANT_EMAIL)}", expect=200).json()["hasDraft"] is True


@pytest.mark.parametrize("path", [BASE, f"{BASE}/export", f"{BASE}/preview"])
def test_reads_refuse_staff_accounts_and_bad_emails(admin, path):
    assert admin.get(f"{path}{q(people.email('loan_officer'))}", expect=400).json()["code"] == "staff_account"
    assert admin.get(f"{path}?email=not-an-email", expect=400).json()["code"] == "invalid_input"
    assert admin.get(path, expect=400).json()["code"] == "invalid_input"


@pytest.mark.parametrize("path", [BASE, f"{BASE}/export"])
def test_reads_check_the_linked_ledger_entry(admin, path):
    entry = log_request(admin, "someone-else@parity.test", "access")
    assert admin.get(f"{path}{q(CUSTOMER, requestId='not-a-uuid')}", expect=400).json()["code"] == "invalid_input"
    assert admin.get(f"{path}{q(CUSTOMER, requestId=MISSING)}", expect=404).json()["code"] == "not_found"
    assert admin.get(f"{path}{q(CUSTOMER, requestId=entry['id'])}", expect=400).json()["code"] == "request_mismatch"
    # The entry stayed open.
    admin.get(f"{LEDGER}?status=open", expect=200)


@pytest.mark.parametrize("path", [BASE, f"{BASE}/export"])
def test_working_on_an_open_request_moves_it_to_in_progress(admin, path):
    entry = log_request(admin, f"  {CUSTOMER.upper()} ", "access")
    admin.get(f"{path}{q(CUSTOMER, requestId=entry['id'])}", expect=200)
    r = admin.get(LEDGER, expect=200)
    assert r.json()["items"][0]["status"] == "in_progress"
    # Already in progress: stays so, and an access request is never completed automatically.
    admin.get(f"{path}{q(CUSTOMER, requestId=entry['id'])}", expect=200)
    assert admin.get(LEDGER, expect=200).json()["items"][0]["status"] == "in_progress"


# --- GET /admin/data-requests/export ---------------------------------------------------------


EXPORT_KEYS = ["exportedAt", "subject", "account", "applications", "documents", "timeline", "consents", "locations",
               "creditReports", "unfinishedDraft"]


def test_export_everything_held(admin, anon, signed_in):
    signed_in("customer")
    filed = file_case(admin, anon)
    h.start_draft(anon, CUSTOMER, h.personal_data(CUSTOMER, h.APPLICANT_NRC))
    # Epoch-millisecond times (contactVerification.at, unfinishedDraft.savedAt) differ per run.
    r = admin.get(f"{BASE}/export{q(CUSTOMER)}", expect=200, mask=("at", "savedAt"))
    assert r.headers["content-type"] == "application/json; charset=utf-8"
    assert r.headers["content-disposition"] == 'attachment; filename="personal-data-customer@parity.test.json"'
    assert r.headers["cache-control"] == "private, no-store"
    # 2-space indented, no trailing newline, keys in this order.
    assert r.text.startswith('{\n  "exportedAt": ') and not r.text.endswith("\n")
    payload = json.loads(r.text, object_pairs_hook=lambda pairs: dict(pairs))
    assert list(payload) == EXPORT_KEYS
    assert payload["subject"] == CUSTOMER
    account = payload["account"]
    assert account["email"] == CUSTOMER and not {"passwordHash", "totpSecret", "recoveryCodes"} & set(account)
    [application] = payload["applications"]
    assert application["id"] == filed["id"] and "submissionKey" not in application
    assert isinstance(application["amount"], (int, float)) and isinstance(application["totalRepayable"], (int, float))
    assert len(payload["documents"]) == 5
    assert all(not {"url", "pathname", "lmsFileUrl"} & set(d) for d in payload["documents"])
    assert payload["timeline"] and all(e["visibleToCustomer"] is True for e in payload["timeline"])
    assert {c["type"] for c in payload["consents"]} >= {"data_processing", "location"}
    [point] = payload["locations"]
    assert point["latitude"] == pytest.approx(-15.416667) and isinstance(point["longitude"], float)
    assert isinstance(payload["creditReports"], list)
    draft = payload["unfinishedDraft"]
    # businessData is undefined on a personal draft, so JSON.stringify leaves the key out.
    assert list(draft) == ["savedAt", "loanType", "personalData"]
    assert re.search(r'"savedAt": \d+,', r.text) and draft["loanType"] == "personal"
    r = h.audit_entries(admin, "privacy.exported", expect=200)
    assert r.json()["entries"][0]["detail"] == {"email": CUSTOMER, "applications": 1}


def test_export_of_someone_unknown(admin):
    r = admin.get(f"{BASE}/export{q('Odd+Name@Parity.Test')}", expect=200)
    assert r.headers["content-disposition"] == 'attachment; filename="personal-data-odd_name@parity.test.json"'
    payload = json.loads(r.text)
    assert payload["account"] is None and payload["applications"] == [] and payload["unfinishedDraft"] is None


# --- GET /admin/data-requests/preview -------------------------------------------------------


def test_preview_counts_and_moves_nothing(admin, anon):
    file_case(admin, anon)
    entry = log_request(admin, CUSTOMER, "erasure")
    r = admin.get(f"{BASE}/preview{q(CUSTOMER, requestId=entry['id'])}", expect=200)
    assert r.json()["counts"]["account"] == 1 and r.json()["counts"]["applications"] == 1
    # requestId is ignored: the entry is still open.
    assert admin.get(LEDGER, expect=200).json()["items"][0]["status"] == "open"
    h.audit_entries(admin, "privacy.previewed", expect=200)


def test_preview_and_search_show_kept_loan_records(admin, anon):
    first = file_case(admin, anon)
    second = file_case(admin, anon, nrc="123456/10/1")
    set_status(first["id"], "approved")
    set_status(second["id"], "disbursed")
    admin.get(f"{BASE}/preview{q(CUSTOMER)}", expect=200)
    r = admin.get(f"{BASE}{q(CUSTOMER)}", expect=200)
    assert r.json()["canErase"] is False and sorted(r.json()["blockedBy"]) == sorted([first["reference"], second["reference"]])


# --- POST /admin/data-requests/erase --------------------------------------------------------


def test_erase_cascade(admin, anon, signed_in):
    customer = signed_in("customer")
    me = customer.get("/api/v1/auth/me", record=False, expect=200).json()["user"]
    filed = file_case(admin, anon)
    h.start_draft(anon, CUSTOMER, h.personal_data(CUSTOMER, h.APPLICANT_NRC))
    admin.get(f"{BASE}{q(CUSTOMER)}", expect=200)
    entry = log_request(admin, CUSTOMER, "erasure")
    other = log_request(admin, CUSTOMER, "access")
    r = admin.post(f"{BASE}/erase", json={"email": CUSTOMER, "confirm": CUSTOMER, "requestId": entry["id"]}, expect=200)
    assert r.json() == {"erased": {"applications": 1, "account": True, "draft": True}}
    # Nothing is left to find.
    admin.get(f"{BASE}/preview{q(CUSTOMER)}", expect=200)
    assert admin.get(f"/api/v1/applications/{filed['id']}", record=False, check_contract=False).status_code == 404
    # The customer's session went with the account.
    assert customer.get("/api/v1/auth/me", record=False, check_contract=False, expect=200).json()["user"] is None
    # Their own audit entries stay, without the name; the earlier search keeps the email (#5).
    r = admin.get(f"/api/v1/audit?actor={me['id']}", expect=200)
    assert r.json()["entries"] and all(e["actorLabel"] == "Erased customer" for e in r.json()["entries"])
    assert h.audit_entries(admin, "privacy.searched", expect=200).json()["entries"][0]["detail"]["email"] == CUSTOMER
    h.audit_entries(admin, "privacy.erased", expect=200)
    # The linked erasure entry is completed; the access entry is left as it was.
    items = {item["id"]: item for item in admin.get(LEDGER, expect=200).json()["items"]}
    assert items[entry["id"]]["status"] == "completed" and items[entry["id"]]["outcome"] == "Erased 1 application and the account."
    assert items[other["id"]]["status"] == "open"


def test_erase_without_an_account_or_draft(admin, anon):
    file_case(admin, anon, email=h.APPLICANT_EMAIL)
    file_case(admin, anon, email=h.APPLICANT_EMAIL)
    r = admin.post(f"{BASE}/erase", json={"email": h.APPLICANT_EMAIL, "confirm": h.APPLICANT_EMAIL}, expect=200)
    assert r.json() == {"erased": {"applications": 2, "account": False, "draft": False}}


def test_erase_a_draft_only(admin, anon):
    h.start_draft(anon, h.APPLICANT_EMAIL, h.personal_data(h.APPLICANT_EMAIL, h.APPLICANT_NRC))
    entry = log_request(admin, h.APPLICANT_EMAIL, "erasure")
    admin.get(f"{BASE}{q(h.APPLICANT_EMAIL, requestId=entry['id'])}", record=False, expect=200)
    r = admin.post(f"{BASE}/erase", json={"email": h.APPLICANT_EMAIL, "confirm": h.APPLICANT_EMAIL, "requestId": entry["id"]}, expect=200)
    assert r.json() == {"erased": {"applications": 0, "account": False, "draft": True}}
    assert admin.get(f"{BASE}{q(h.APPLICANT_EMAIL)}", expect=200).json()["hasDraft"] is False
    assert admin.get(LEDGER, expect=200).json()["items"][0]["outcome"] == "Erased 0 applications."


def test_erase_of_someone_unknown(admin):
    r = admin.post(f"{BASE}/erase", json={"email": "nobody@parity.test", "confirm": "nobody@parity.test"}, expect=200)
    assert r.json() == {"erased": {"applications": 0, "account": False, "draft": False}}


def test_erase_is_refused_while_a_loan_record_must_be_kept(admin, anon):
    filed = file_case(admin, anon)
    set_status(filed["id"], "accepted")
    r = admin.post(f"{BASE}/erase", json={"email": CUSTOMER, "confirm": CUSTOMER}, expect=409)
    assert r.json()["code"] == "retention_required" and filed["reference"] in r.json()["message"]
    # Nothing was removed.
    admin.get(f"{BASE}/preview{q(CUSTOMER)}", expect=200)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"email": CUSTOMER},
        {"email": CUSTOMER, "confirm": "other@parity.test"},
        {"email": CUSTOMER.upper(), "confirm": CUSTOMER.upper()},
        {"email": "not-an-email", "confirm": "not-an-email"},
    ],
)
def test_erase_needs_the_email_typed_again(admin, body):
    assert admin.post(f"{BASE}/erase", json=body, expect=400).json()["code"] == "invalid_input"


def test_erase_refusals(admin):
    staff = people.email("loan_officer")
    assert admin.post(f"{BASE}/erase", json={"email": staff, "confirm": staff}, expect=400).json()["code"] == "staff_account"
    entry = log_request(admin, "someone-else@parity.test", "erasure")
    body = {"email": CUSTOMER, "confirm": CUSTOMER}
    assert admin.post(f"{BASE}/erase", json={**body, "requestId": entry["id"]}, expect=400).json()["code"] == "request_mismatch"
    assert admin.post(f"{BASE}/erase", json={**body, "requestId": MISSING}, expect=404).json()["code"] == "not_found"
    assert admin.post(f"{BASE}/erase", json={**body, "requestId": "nope"}, expect=400).json()["code"] == "invalid_input"
    # The staff account is still there.
    admin.get(f"{BASE}/preview{q(CUSTOMER)}", expect=200)


# --- The ledger -------------------------------------------------------------------------------


def test_ledger_create(admin):
    r = admin.post(LEDGER, json={"email": " Someone@Parity.Test ", "type": "erasure", "receivedAt": "2026-01-15T09:30:00Z"}, expect=200)
    entry = r.json()
    assert entry["status"] == "open" and entry["outcome"] is None and entry["completedAt"] is None
    assert entry["dueAt"] == "2026-02-14T09:30:00.000Z"
    # The same person, however the address is typed, gets the same hash; the address itself isn't kept.
    again = admin.post(LEDGER, json={"email": "someone@parity.test", "type": "access"}, expect=200).json()
    assert again["emailHash"] == entry["emailHash"] and "someone" not in json.dumps(again)
    h.audit_entries(admin, "privacy.request_logged", expect=200)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"email": "not-an-email", "type": "access"},
        {"email": "a@parity.test"},
        {"email": "a@parity.test", "type": "rectification"},
        {"email": "a@parity.test", "type": "access", "receivedAt": "yesterday-ish"},
        {"email": "a@parity.test", "type": "access", "receivedAt": "2099-01-01"},
    ],
)
def test_ledger_create_refusals(admin, body):
    assert admin.post(LEDGER, json=body, expect=400).json()["code"] == "invalid_input"


def test_ledger_list_filters_sorting_and_paging(admin):
    for email, kind, received in [
        ("a@parity.test", "access", "2020-01-01"),
        ("b@parity.test", "erasure", "2020-03-01"),
        ("c@parity.test", "access", "2026-11-30T08:00:00Z"),
        ("d@parity.test", "erasure", "2020-02-01"),
    ]:
        log_request(admin, email, kind, body={"receivedAt": received})
    items = admin.get(LEDGER, record=False, expect=200).json()["items"]
    done = next(i for i in items if i["receivedAt"].startswith("2020-02"))
    admin.patch(f"{LEDGER}/{done['id']}", json={"status": "completed", "outcome": "Done."}, record=False, expect=200)
    admin.get(LEDGER, expect=200)
    for query in ["?status=active", "?status=open", "?status=completed", "?status=in_progress", "?status=bogus",
                  "?type=erasure", "?type=bogus", "?sort=received", "?sort=received&dir=desc", "?dir=desc",
                  "?page=2&pageSize=2", "?pageSize=0", "?pageSize=500&page=0", "?status=open&type=access"]:
        admin.get(f"{LEDGER}{query}", expect=200)


def test_ledger_status_changes(admin):
    entry = log_request(admin, CUSTOMER, "access")
    url = f"{LEDGER}/{entry['id']}"
    admin.patch(url, json={"status": "in_progress"}, expect=200)
    r = admin.patch(url, json={"status": "completed", "outcome": "Sent the export."}, expect=200)
    assert r.json()["completedAt"] is not None
    # Re-opening clears completedAt; a blank outcome keeps the old one.
    r = admin.patch(url, json={"status": "open", "outcome": "  "}, expect=200)
    assert r.json()["completedAt"] is None and r.json()["outcome"] == "Sent the export."
    assert admin.patch(url, json={"status": "rejected"}, expect=400).json()["code"] == "invalid_input"
    r = admin.patch(url, json={"status": "rejected", "outcome": "Could not verify identity."}, expect=200)
    assert r.json()["completedAt"] is not None
    h.audit_entries(admin, "privacy.request_updated", expect=200)


def test_ledger_update_refusals(admin):
    entry = log_request(admin, CUSTOMER, "access")
    assert admin.patch(f"{LEDGER}/{entry['id']}", json={"status": "done"}, expect=400).json()["code"] == "invalid_input"
    assert admin.patch(f"{LEDGER}/{entry['id']}", json={}, expect=400).json()["code"] == "invalid_input"
    # An unknown or malformed id is a 404, before the body is looked at.
    assert admin.patch(f"{LEDGER}/{MISSING}", json={"status": "open"}, expect=404).json()["code"] == "not_found"
    assert admin.patch(f"{LEDGER}/not-a-uuid", json={"status": "bogus"}, expect=404).json()["code"] == "not_found"


# --- Who may ----------------------------------------------------------------------------------

ROUTES = [
    ("GET", f"{BASE}{q(CUSTOMER)}", None),
    ("GET", f"{BASE}/export{q(CUSTOMER)}", None),
    ("GET", f"{BASE}/preview{q(CUSTOMER)}", None),
    ("GET", LEDGER, None),
    ("POST", LEDGER, {"email": CUSTOMER, "type": "access"}),
    ("PATCH", f"{LEDGER}/{MISSING}", {"status": "open"}),
    ("POST", f"{BASE}/erase", {"email": CUSTOMER, "confirm": CUSTOMER}),
]


@pytest.mark.parametrize("method, path, body", ROUTES)
def test_signed_out(anon, method, path, body):
    assert anon.request(method, path, json=body, expect=401).json()["code"] == "unauthenticated"


@pytest.mark.parametrize("role", ["sales_manager", "loan_officer", "customer"])
@pytest.mark.parametrize("method, path, body", ROUTES)
def test_wrong_role(signed_in, role, method, path, body):
    assert signed_in(role).request(method, path, json=body, expect=403).json()["code"] == "forbidden"
