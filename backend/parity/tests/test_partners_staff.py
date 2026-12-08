"""Settings → Partners: a partner's staff list (upload, look-up, page, edit by hand) and the partner names.

api/_handlers/partners.js:20-93, api/_lib/preApproval.js, src/config/partners.js (parseStaffCsv).
"""

import pytest

from harness.client import Api
from harness import config
from tests import _partners_helpers as h

ACME = h.ACME
STAFF = f"/api/v1/admin/partners/{ACME}/staff"
PEOPLE = f"{STAFF}/people"
MISSING_PERSON = "00000000-0000-4000-8000-000000000000"


@pytest.fixture
def admin(signed_in) -> Api:
    api = signed_in("admin")
    h.set_partners(api)
    return api


def partners_setting(admin: Api) -> dict:
    """The partners as stored (GET /settings, unrecorded: its body belongs to the settings group)."""
    settings = admin.get("/api/v1/settings", record=False, check_contract=False, expect=200).json()["settings"]
    return {entry["id"]: entry for entry in settings["partners"]["list"]}


# --- POST /admin/partners/{id}/staff: upload --------------------------------------------------


def test_upload_the_sample_csv(admin):
    r = admin.post(STAFF, json={"csv": h.sample_csv()}, expect=200)
    body = r.json()
    assert body["count"] == 30 and body["skipped"] == 0 and body["errors"] == []
    assert body["staffList"]["version"] == 1 and body["staffList"]["uploadedByName"] == "Ada Admin"
    assert partners_setting(admin)[ACME]["staffList"]["count"] == 30
    admin.get(f"{PEOPLE}?pageSize=5", expect=200)
    h.audit_entries(admin, "partner.staff_list_uploaded", expect=200)


def test_upload_the_sample_xlsx_as_the_browser_converts_it(admin):
    csv = h.sample_xlsx_as_csv()
    assert csv.splitlines()[0].lower().startswith("nrc,")
    r = admin.post(STAFF, json={"csv": csv}, expect=200)
    assert r.json()["count"] == 30
    admin.get(f"{STAFF}?nrc=145131/10/1", expect=200)


def test_a_new_upload_replaces_the_list_and_bumps_the_version(admin):
    h.upload_staff_list(admin, expect=200)
    admin.post(f"{PEOPLE}", json={"nrc": "999999/99/9", "name": "Added By Hand"}, record=False, expect=200)
    assert partners_setting(admin)[ACME]["staffList"].get("editedByName") == "Ada Admin"
    r = admin.post(STAFF, json={"csv": "nrc,name\n111111/11/1,Only One\n"}, expect=200)
    assert r.json()["staffList"]["version"] == 2
    stored = partners_setting(admin)[ACME]["staffList"]
    assert "editedAt" not in stored and "editedByName" not in stored and stored["count"] == 1
    # The old version's rows are gone.
    assert admin.get(f"{PEOPLE}", expect=200).json()["total"] == 1
    admin.get(f"{STAFF}?nrc={h.APPLICANT_NRC}", expect=200)
    # The other partner's list is untouched (it has none).
    assert partners_setting(admin)[h.ZAMCO]["staffList"]["version"] == 0


def test_parser_rules(admin):
    """`;` or `,` separators, quotes, a BOM, header aliases in any case, spaces in NRCs, duplicates
    dropped silently, blank lines ignored, and the file line numbers of rows without a valid NRC."""
    csv = (
        "﻿Employee No; Full Name ;NRC Number\r\n"
        'E-1;"Banda, Mwila";145131/10/1\r\n'
        "E-2;Chanda;224 324/47/1\r\n"
        "\r\n"
        "E-3;Bad Row;12345/1/1\r\n"
        "E-4;Duplicate;145131/10/1\r\n"
        "E-5;No NRC;\r\n"
        '"E-6";"Quote ""Q"" Person";303517/84/1\n'
    )
    r = admin.post(STAFF, json={"csv": csv}, expect=200)
    body = r.json()
    assert body["count"] == 3 and body["errors"] == [5, 7] and body["skipped"] == 2
    admin.get(f"{PEOPLE}", expect=200)


def test_only_the_first_fifty_error_lines_are_listed(admin):
    rows = "\n".join(f"bad-{n}" for n in range(60))
    r = admin.post(STAFF, json={"csv": f"nrc\n145131/10/1\n{rows}"}, expect=200)
    assert r.json()["skipped"] == 60 and len(r.json()["errors"]) == 50


@pytest.mark.parametrize(
    "csv, code",
    [
        ("", "invalid_input"),
        ("   \n  ", "invalid_input"),
        ("employee_number,name\nE-1,Someone\n", "invalid_csv"),
        ("nrc,name\nnot-an-nrc,Someone\n", "invalid_csv"),
        (None, "invalid_input"),
    ],
)
def test_upload_refusals(admin, csv, code):
    r = admin.post(STAFF, json={} if csv is None else {"csv": csv}, expect=400)
    assert r.json()["code"] == code


def test_more_than_20000_people_is_too_large(admin):
    rows = "\n".join(f"{n:06d}/{n % 100:02d}/1" for n in range(100000, 120001))
    r = admin.post(STAFF, json={"csv": f"nrc\n{rows}"}, record=False, expect=400)
    h.record_summarised(admin, r)
    assert r.json()["code"] == "too_large"
    assert "20,000" in r.json()["message"]


def test_exactly_20000_after_duplicates_are_dropped_is_accepted(admin):
    rows = "\n".join(f"{n:06d}/{n % 100:02d}/1" for n in range(100000, 120000))
    r = admin.post(STAFF, json={"csv": f"nrc\n{rows}\n100000/00/1"}, record=False, expect=200)
    h.record_summarised(admin, r)
    assert r.json()["count"] == 20000


@pytest.mark.fixed("#14")
def test_a_body_over_6_mb_is_refused_without_a_code(admin):
    r = admin.post(STAFF, json={"csv": "nrc\n" + "x" * (6 * 1024 * 1024 + 10)}, record=False, expect=413)
    h.record_summarised(admin, r)
    if config.TARGET == "django":
        assert r.json() == {"code": "too_large", "message": "The request is too large."}
        assert r.headers["cache-control"] == "no-store"
    else:
        assert "code" not in r.json()


def test_upload_to_an_unknown_partner(admin):
    r = admin.post("/api/v1/admin/partners/no-such-partner/staff", json={"csv": h.STAFF_CSV}, expect=404)
    assert r.json()["code"] == "not_found"


# --- GET /admin/partners/{id}/staff?nrc=: one look-up -----------------------------------------


def test_lookup(admin):
    admin.get(f"{STAFF}?nrc={h.APPLICANT_NRC}", expect=200)  # before any list: not found
    h.upload_staff_list(admin, expect=200)
    assert admin.get(f"{STAFF}?nrc={h.APPLICANT_NRC}", expect=200).json()["found"] is True
    assert admin.get(f"{STAFF}?nrc=%20123%20456/10/1%20", expect=200).json()["found"] is True
    assert admin.get(f"{STAFF}?nrc=999999/99/9", expect=200).json()["found"] is False
    # The audit keeps whether it was found, never the NRC.
    r = h.audit_entries(admin, "partner.staff_looked_up", expect=200)
    assert h.APPLICANT_NRC not in r.text


@pytest.mark.parametrize("query", ["", "?nrc=", "?nrc=12345/1/1", "?nrc=123456-10-1"])
def test_lookup_needs_a_valid_nrc(admin, query):
    r = admin.get(f"{STAFF}{query}", expect=400)
    assert r.json()["code"] == "invalid_input"


def test_lookup_on_an_unknown_partner_is_404_before_the_nrc_check(admin):
    r = admin.get("/api/v1/admin/partners/no-such-partner/staff?nrc=bad", expect=404)
    assert r.json()["code"] == "not_found"


# --- GET /admin/partners/{id}/staff/people: a page --------------------------------------------


def test_people_page_without_a_list_is_page_one(admin):
    admin.get(f"{PEOPLE}?page=3&pageSize=10", expect=200)


def test_people_paging_and_search(admin):
    admin.post(STAFF, json={"csv": h.sample_csv() + "100001/01/1,EMP-9,\n100002/02/1,,50%_off\\name\n"}, record=False, expect=200)
    admin.get(f"{PEOPLE}", expect=200)
    admin.get(f"{PEOPLE}?page=2&pageSize=10", expect=200)
    admin.get(f"{PEOPLE}?page=99&pageSize=10", expect=200)
    admin.get(f"{PEOPLE}?pageSize=1000", expect=200)
    admin.get(f"{PEOPLE}?page=-4&pageSize=0", expect=200)
    admin.get(f"{PEOPLE}?page=abc&pageSize=abc", expect=200)
    admin.get(f"{PEOPLE}?q=banda", expect=200)
    admin.get(f"{PEOPLE}?q=EMP-0101", expect=200)
    admin.get(f"{PEOPLE}?q=145131", expect=200)
    # LIKE wildcards are matched literally.
    assert admin.get(f"{PEOPLE}?q=%25", expect=200).json()["total"] == 1
    assert admin.get(f"{PEOPLE}?q=_", expect=200).json()["total"] == 1
    assert admin.get(f"{PEOPLE}?q=%5C", expect=200).json()["total"] == 1
    r = h.audit_entries(admin, "partner.staff_list_viewed", expect=200)
    assert "banda" not in r.text.lower()


def test_people_on_an_unknown_partner(admin):
    admin.get("/api/v1/admin/partners/no-such-partner/staff/people", expect=404)


# --- POST/PATCH/DELETE /admin/partners/{id}/staff/people: by hand ---------------------------


def test_add_a_person_to_a_partner_without_a_list_starts_version_1(admin):
    r = admin.post(PEOPLE, json={"nrc": " 145131/10/1 ", "employeeNumber": " EMP-7 ", "name": " Mwila Banda "}, expect=200)
    assert r.json()["staffList"]["version"] == 1 and r.json()["staffList"]["count"] == 1
    admin.post(PEOPLE, json={"nrc": "224324/47/1"}, expect=200)
    admin.get(PEOPLE, expect=200)
    h.audit_entries(admin, "partner.staff_added", expect=200)


def test_add_refusals(admin):
    h.upload_staff_list(admin, expect=200)
    assert admin.post(PEOPLE, json={"nrc": "12/34"}, expect=400).json()["code"] == "invalid_nrc"
    assert admin.post(PEOPLE, json={}, expect=400).json()["code"] == "invalid_nrc"
    assert admin.post(PEOPLE, json={"nrc": h.APPLICANT_NRC}, expect=409).json()["code"] == "already_listed"
    assert admin.post("/api/v1/admin/partners/no-such-partner/staff/people", json={"nrc": "145131/10/1"}, expect=404).json()["code"] == "not_found"


def test_edit_a_person(admin):
    h.upload_staff_list(admin, expect=200)
    people = admin.get(PEOPLE, record=False, expect=200).json()["people"]
    target = next(p for p in people if p["nrc"] == "145131/10/1")
    r = admin.patch(f"{PEOPLE}/{target['id']}", json={"name": "Mwila B. Banda"}, expect=200)
    assert r.json()["person"]["employeeNumber"] == "EMP-01001" and r.json()["staffList"]["version"] == 1
    admin.patch(f"{PEOPLE}/{target['id']}", json={"nrc": "145131/10/2", "employeeNumber": ""}, expect=200)
    admin.get(PEOPLE, expect=200)
    h.audit_entries(admin, "partner.staff_edited", expect=200)


def test_edit_refusals(admin):
    h.upload_staff_list(admin, expect=200)
    people = admin.get(PEOPLE, record=False, expect=200).json()["people"]
    target = next(p for p in people if p["nrc"] == "145131/10/1")
    assert admin.patch(f"{PEOPLE}/{target['id']}", json={"nrc": "bad"}, expect=400).json()["code"] == "invalid_nrc"
    assert admin.patch(f"{PEOPLE}/{target['id']}", json={"nrc": h.APPLICANT_NRC}, expect=409).json()["code"] == "already_listed"
    # Its own NRC again is fine.
    admin.patch(f"{PEOPLE}/{target['id']}", json={"nrc": "145131/10/1"}, expect=200)
    assert admin.patch(f"{PEOPLE}/{MISSING_PERSON}", json={"name": "x"}, expect=404).json()["code"] == "not_found"
    assert admin.patch(f"{PEOPLE}/not-a-uuid", json={"name": "x"}, expect=404).json()["code"] == "not_found"
    assert admin.patch(f"/api/v1/admin/partners/{h.ZAMCO}/staff/people/{target['id']}", json={"name": "x"}, expect=404).json()["code"] == "not_found"


def test_a_person_from_an_older_version_is_not_found(admin):
    h.upload_staff_list(admin, expect=200)
    old = admin.get(PEOPLE, record=False, expect=200).json()["people"][0]
    h.upload_staff_list(admin, expect=200)
    admin.patch(f"{PEOPLE}/{old['id']}", json={"name": "x"}, expect=404)
    admin.delete(f"{PEOPLE}/{old['id']}", expect=404)


def test_remove_a_person(admin):
    h.upload_staff_list(admin, expect=200)
    people = admin.get(PEOPLE, record=False, expect=200).json()["people"]
    r = admin.delete(f"{PEOPLE}/{people[0]['id']}", expect=200)
    assert r.json()["staffList"]["count"] == 2
    admin.delete(f"{PEOPLE}/{people[0]['id']}", expect=404)
    admin.delete(f"{PEOPLE}/not-a-uuid", expect=404)
    admin.delete(f"/api/v1/admin/partners/no-such-partner/staff/people/{people[1]['id']}", expect=404)
    h.audit_entries(admin, "partner.staff_removed", expect=200)


# --- GET /partners -------------------------------------------------------------------------


def test_partner_names(admin):
    admin.get("/api/v1/partners", expect=200)


def test_partner_names_without_partners(signed_in):
    signed_in("admin").get("/api/v1/partners", expect=200)


# --- Who may ----------------------------------------------------------------------------------

STAFF_ROUTES = [
    ("POST", STAFF, {"csv": h.STAFF_CSV}),
    ("GET", f"{STAFF}?nrc={h.APPLICANT_NRC}", None),
    ("GET", PEOPLE, None),
    ("POST", PEOPLE, {"nrc": "145131/10/1"}),
    ("PATCH", f"{PEOPLE}/{MISSING_PERSON}", {"name": "x"}),
    ("DELETE", f"{PEOPLE}/{MISSING_PERSON}", None),
    ("GET", "/api/v1/partners", None),
]


@pytest.mark.parametrize("method, path, body", STAFF_ROUTES)
def test_signed_out(anon, method, path, body):
    r = anon.request(method, path, json=body, expect=401)
    assert r.json()["code"] == "unauthenticated"


@pytest.mark.parametrize("role", ["loan_officer", "sales_manager"])
@pytest.mark.parametrize("method, path, body", STAFF_ROUTES)
def test_wrong_role(signed_in, role, method, path, body):
    r = signed_in(role).request(method, path, json=body, expect=403)
    assert r.json()["code"] == "forbidden"


def test_partner_staff_cannot_manage_lists(admin, recorder):
    h.create_partner_user(*h.ACME_STAFF, ACME)
    hr = h.partner_api(recorder)
    hr.get(PEOPLE, expect=403)
    hr.get("/api/v1/partners", expect=403)
