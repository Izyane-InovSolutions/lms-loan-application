"""GET /api/v1/applications/:id/crb: the stored bureau report in the printed report's layout.

BUREAU is the bureau's answer behind the owner's sample print (its own test identity), in the field names
and types of the bureau's schema; every expected figure below is read off that print."""
import copy
import datetime as dt
import uuid
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.test import Client
from openapi_schema_validator import OAS30Validator

from applications.crb_normalize import build_stored_report
from applications.crb_provider import demo_report
from core.contract import additions
from core.json import dumps
from core.security import sessions
from staff.db import execute, fetch_all, fetch_one

pytestmark = pytest.mark.django_db
NRC = "390791/99/9"
LUSAKA = ZoneInfo("Africa/Lusaka")


def at(printed):
    """The time the bureau sent, from the one printed."""
    return dt.datetime.fromisoformat(printed).replace(tzinfo=LUSAKA)


LOAN = {"currency": "ZMW", "accountType": "Installment", "repaymentTerm": "Monthly", "disputed": "false", "arrearAmount": 0.0,
        "arrearDays": 0, "worstArrear": 0, "balanceAmount": 0.0, "scheduledPaymentAmount": 0.0, "tradeSector": "MicroFinance Sector"}
# Principal, listing date, status and reference of accounts 2 to 11.
MICROFINANCE = [(6000, "2024-02-07 16:16", "EARLY SETTLEMENT", "103XXXX485"), (6000, "2024-06-05 11:12", "ACCOUNT CLOSED", "104XXXX687"),
                (10000, "2024-09-04 17:16", "ACCOUNT CLOSED", "105XXXX573"), (10000, "2024-07-03 09:05", "ACCOUNT CLOSED", "104XXXX443"),
                (6000, "2024-03-30 14:21", "ACCOUNT CLOSED", "104XXXX172"), (10000, "2024-10-09 15:51", "ACCOUNT CLOSED", "105XXXX795"),
                (10000, "2025-03-18 11:12", "ACCOUNT CLOSED", "105XXXX183"), (10000, "2024-06-05 11:12", "ACCOUNT CLOSED", "104XXXX112"),
                (10000, "2024-08-02 09:51", "ACCOUNT CLOSED", "104XXXX606"), (10000, "2024-11-02 09:33", "ACCOUNT CLOSED", "105XXXX022")]
# The Summary table as printed. The lines with a date, and the total values, are below.
COUNTS = {"bouncedCheques": (0, 0), "closedAccounts": (0, 0), "creditApplications": (0, 0), "creditHistory": (36, 27), "directDebits": (4, 0),
          "enquiries31to60Days": (203, 6), "enquiries61to90Days": (0, 0), "enquiries91Days": (0, 2), "enquiriesLast30Days": (884, 0), "fraudulentCases": (0, 0),
          "legalSuits": (0, 0), "npaAccounts": (0, 1), "openAccounts": (0, 1), "paAccounts": (1, 10), "paClosedAccounts": (1, 10), "paOpenAccounts": (0, 0)}
BUREAU = {"responseCode": 200, "reportData": {
    "header": {"crbName": "Credit Reference Bureau(Africa) Limited", "reportDate": at("2026-12-03 16:30"), "requestNo": 77, "requester": "ABSA Bank Zambia PLC", "productDisplayName": "Credit Risk [Bank Sector]"},
    "personalProfile": {"crn": 390791, "surname": "Surname", "fullName": "Surname Othername", "nationalID": NRC, "gender": "M"},
    "scoreOutput": {"grade": "HH", "positiveScore": "549", "probability": "28.25", "reasonCodeAARC1": "Low credit activity in Bank Sector", "reasonCodeAARC2": "High level of historical credit activity"},
    # Midnight in Lusaka is the day before in UTC. The total values are lists; the print shows 0.00 for them.
    "summary": {"paTotalValueList": [{"currency": "ZMW", "mySector": 0.0, "otherSectors": 0.0}], "lastNPAListingDate": {"otherSectors": at("2025-09-19 00:00")},
                "npaTotalValueList": [{"currency": "ZMW", "mySector": 0.0, "otherSectors": 7388.0}], **{name: {"mySector": mine, "otherSectors": other} for name, (mine, other) in COUNTS.items()}},
    "accountList": [
        {**LOAN, "tradeSector": "Bank Sector", "principalAmount": "12,000.00", "createdDate": at("2023-05-12 16:41"), "accountStatus": "ACCOUNT CLOSED", "accountNo": "0536XXXX30245", "scheduledPaymentAmount": 138.0},
        {**LOAN, "principalAmount": "9984", "balanceAmount": 7388.0, "createdDate": at("2025-09-19 16:57"), "accountStatus": "WRITTEN OFF", "accountNo": "106XXXX579", "scheduledPaymentAmount": 1845.0, "arrearAmount": 7388.0, "arrearDays": 150, "worstArrear": 150},
        *[{**LOAN, "principalAmount": str(principal), "createdDate": at(listed), "accountStatus": status, "accountNo": ref} for principal, listed, status, ref in MICROFINANCE]],
}}
PRINTED_LOAN = {"tradeSector": "MicroFinance Sector", "currency": "ZMW", "balanceAmount": 0, "accountType": "Installment", "lastPayment": None, "disputed": False,
                "repaymentTerms": "Monthly", "daysInArrears": 0, "scheduledPayments": 0, "arrearsAmount": 0, "listedAmount": None, "worstArrear": 0, "ownership": None}
SECTIONS = ["header", "personalProfile", "physicalAddresses", "phones", "directorships", "shareholdings", "summary", "performingAccounts",
            "nonPerformingAccounts", "creditScoreBands", "bureauScore", "reportSummary"]


@pytest.fixture
def case():
    """A submitted case. `case.store(...)` files a report as a pull does, and `case.read(role)` asks for it."""
    email = f"credit-report-{uuid.uuid4().hex[:10]}@unit.test"
    row = fetch_one("INSERT INTO applications (reference, submission_key, loan_type, applicant_email, applicant_name, amount, tenure, total_repayable, monthly_instalment, data) "
                    "VALUES (%s, %s, 'personal', %s, 'Unit Applicant', 10000, 12, 11000, 916.67, '{}') RETURNING *", [f"UNIT-{uuid.uuid4().hex[:10]}", uuid.uuid4().hex, email])

    def person(role="admin", address=None):
        user = fetch_one("INSERT INTO users (email, name, role, status) VALUES (%s, 'Unit Credit Report', %s, 'active') RETURNING *", [address or f"credit-report-{uuid.uuid4().hex[:10]}@unit.test", role])
        client = Client()
        client.cookies[sessions.SESSION_COOKIE] = sessions.create_session(SimpleNamespace(META={"REMOTE_ADDR": "127.0.0.1"}), user).token
        client.user = user
        return client

    def store(report, score, provider="product109", at="2026-12-10T08:00:00Z"):
        execute("INSERT INTO crb_reports (application_id, provider, score, report, created_at) VALUES (%s, %s, %s, %s::jsonb, %s)", [row["id"], provider, score, dumps(report), at])

    def answer(raw, **options):
        built = build_stored_report(raw, {"nrc": NRC})
        store(built["report"], built["score"], **options)

    path = f"/api/v1/applications/{row['id']}/crb"
    return SimpleNamespace(id=str(row["id"]), email=email, reference=row["reference"], path=path, person=person, store=store, answer=answer, read=lambda role="admin": person(role).get(path))


def documented_shape(body):
    """`body` is what the API documentation says this endpoint returns, and nothing more."""
    schema = {"$ref": "#/components/schemas/CreditReport", "components": additions()["components"]}
    assert [error.message for error in OAS30Validator(schema).iter_errors(body)] == []
    return body


def printed_times(accounts):
    """`accounts` with each listing date as printed: the time in Lusaka."""
    return [{**account, "listingDate": f"{dt.datetime.fromisoformat(account['listingDate']).astimezone(LUSAKA):%Y-%m-%d %H:%M}"} for account in accounts]


def test_the_report_is_the_printed_one(case):
    case.answer(BUREAU)
    r = case.read()
    assert r.status_code == 200 and r["Cache-Control"] == "no-store"
    body = documented_shape(r.json())
    assert [key for key in body if key in SECTIONS] == SECTIONS  # the print's order
    assert (body["applicationId"], body["provider"], body["pulledAt"], body["sample"], body["found"]) == (case.id, "product109", "2026-12-10T08:00:00.000Z", False, True)
    assert body["header"] == {"bureau": "Credit Reference Bureau(Africa) Limited", "requester": "ABSA Bank Zambia PLC", "product": "Credit Risk [Bank Sector]", "reportDate": "2026-12-03T14:30:00.000Z", "requestNo": "77"}
    assert body["personalProfile"] == {"crn": "390791", "names": "Surname Othername", "id": NRC, "gender": "M", "bureauScore": "549-HH"}
    assert body["physicalAddresses"] == body["phones"] == body["directorships"] == body["shareholdings"] == []
    assert [line["name"] for line in body["summary"]] == sorted([*COUNTS, "lastNPAListingDate", "npaTotalValueList", "paTotalValueList"])
    lines = {line.pop("name"): line for line in body["summary"]}
    undated = {"date": None, "yourSectorDate": None, "otherSectorsDate": None}
    assert {name: lines.pop(name) for name in COUNTS} == {name: {"yourSector": mine, "otherSectors": other, **undated, "currency": None} for name, (mine, other) in COUNTS.items()}
    assert lines == {"lastNPAListingDate": {"yourSector": None, "otherSectors": None, "date": "2025-09-19", "yourSectorDate": None, "otherSectorsDate": "2025-09-19", "currency": None},
                     "npaTotalValueList": {"yourSector": 0, "otherSectors": 7388, **undated, "currency": "ZMW"}, "paTotalValueList": {"yourSector": 0, "otherSectors": 0, **undated, "currency": "ZMW"}}
    assert body["performingAccounts"][0]["listingDate"] == "2023-05-12T14:41:00.000Z"
    assert printed_times(body["performingAccounts"]) == [
        {**PRINTED_LOAN, "number": 1, "tradeSector": "Bank Sector", "principalAmount": 12000, "listingDate": "2023-05-12 16:41", "accountStatus": "ACCOUNT CLOSED", "scheduledPayments": 138, "accountRef": "0536XXXX30245"},
        *[{**PRINTED_LOAN, "number": number, "principalAmount": principal, "listingDate": listed, "accountStatus": status, "accountRef": ref} for number, (principal, listed, status, ref) in enumerate(MICROFINANCE, 2)]]
    assert printed_times(body["nonPerformingAccounts"]) == [{**PRINTED_LOAN, "number": 1, "principalAmount": 9984, "balanceAmount": 7388, "listingDate": "2025-09-19 16:57", "accountStatus": "WRITTEN OFF",
                                              "daysInArrears": 150, "scheduledPayments": 1845, "arrearsAmount": 7388, "worstArrear": 150, "accountRef": "106XXXX579"}]
    assert [(band["band"], band["from"], band["to"], band["risk"]) for band in body["creditScoreBands"]] == [
        ("AA", 624, None, "Lowest risk"), ("BB", 615, 623, None), ("CC", 608, 614, None), ("DD", 601, 607, None), ("EE", 596, 600, None),
        ("FF", 584, 595, None), ("GG", 567, 583, None), ("HH", 548, 566, None), ("II", 529, 547, None), ("JJ", 0, 528, "Highest risk")]
    assert body["bureauScore"] == {"score": 549, "grade": "HH", "printed": "549-HH", "probabilityOfDefault": 28.25,
                                   "adverseActionReasons": ["Low credit activity in Bank Sector", "High level of historical credit activity"]}
    # The print's zeros, and what they leave out.
    assert body["reportSummary"] == {"monthlyCommitments": 0, "outstandingBalance": 0, "totalArrears": 0, "maxDaysInArrears": 0, "creditScore": 549, "grade": "HH",
                                     "nonPerforming": {"accounts": 1, "monthlyCommitments": 1845, "outstandingBalance": 7388, "totalArrears": 7388, "maxDaysInArrears": 150}}


def test_the_sections_the_sample_print_has_empty(case):
    raw = copy.deepcopy(BUREAU)
    raw["reportData"].update({
        "physicalAddressList": [{"address": "Plot 1", "town": "Lusaka", "durationInYears": 2, "durationInMonths": 3}, {"address": "PLOT 1", "town": "LUSAKA"}, {"address": "N/A"}],
        "phoneList": [{"phoneNo": "0977 000 001", "phoneType": "Mobile"}, {"phoneNumber": "0977000001"}, {"phoneNo": "55628606.15"}],
        "directorshipList": [{"companyCrn": 9001, "companyName": "Unit Ltd", "title": "Director"}] * 2,
        "shareholdingList": [{"companyCrn": 9002, "companyName": "Unit Plc", "numberOfShares": "1,000", "shareValue": 2500.5}, {}]})
    case.answer(raw)
    body = documented_shape(case.read().json())
    assert body["physicalAddresses"] == [{"address": "Plot 1", "city": "Lusaka", "durationMonths": 3, "durationYears": 2}]
    assert body["phones"] == [{"phoneNumber": "0977 000 001", "phoneType": "Mobile"}]
    assert body["directorships"] == [{"companyCrn": "9001", "companyName": "Unit Ltd", "title": "Director"}]
    assert body["shareholdings"] == [{"companyCrn": "9002", "companyName": "Unit Plc", "numberOfShares": 1000, "value": 2500.5}]


def test_open_accounts_are_the_ones_counted(case):
    raw = copy.deepcopy(BUREAU)
    raw["reportData"]["accountList"] = [
        {"accountStatus": "Current", "outstandingBalance": "1,500.255", "monthlyInstalment": 100.1, "arrearAmount": 20, "arrearDays": "31", "disputed": "true"},
        {"accountStatus": "ACTIVE", "balanceAmount": 500, "scheduledPaymentAmount": 50.2, "arrearDays": 5},
        {"accountStatus": "ACCOUNT ACTIVE", "balanceAmount": 10, "scheduledPaymentAmount": 1}, {"accountStatus": "PAID UP", "scheduledPaymentAmount": 2},
        {"accountStatus": "SETTLED", "balanceAmount": 9, "scheduledPaymentAmount": 9, "arrearDays": 99}, {"accountStatus": "Default", "balanceAmount": 70, "arrearAmount": 70, "arrearDays": 200}, {}]
    case.answer(raw)
    body = documented_shape(case.read().json())
    assert [(account["number"], account["accountStatus"], account["disputed"]) for account in body["performingAccounts"]] == [(1, "Current", True), (2, "ACTIVE", False), (3, "ACCOUNT ACTIVE", False), (4, "PAID UP", False), (5, "SETTLED", False)]
    assert [(account["number"], account["accountStatus"]) for account in body["nonPerformingAccounts"]] == [(1, "Default"), (2, None)]
    assert {key: body["reportSummary"][key] for key in ("monthlyCommitments", "outstandingBalance", "totalArrears", "maxDaysInArrears", "nonPerforming")} == {
        "monthlyCommitments": 151.3, "outstandingBalance": 2010.26, "totalArrears": 20, "maxDaysInArrears": 31,
        "nonPerforming": {"accounts": 2, "monthlyCommitments": 0, "outstandingBalance": 70, "totalArrears": 70, "maxDaysInArrears": 200}}


def test_an_account_the_bureau_repeats_is_listed_once(case):
    raw = copy.deepcopy(BUREAU)
    loan = {**LOAN, "accountNo": "104XXXX112", "accountStatus": "CURRENT", "principalAmount": "500", "maturityDate": at("2027-01-01 00:00")}
    raw["reportData"]["accountList"] = [loan, dict(loan), {**loan, "maturityDate": at("2028-01-01 00:00")}]  # the last is another loan behind the same masked reference
    case.answer(raw)
    assert [account["accountRef"] for account in documented_shape(case.read().json())["performingAccounts"]] == ["104XXXX112", "104XXXX112"]


def test_what_the_bureau_says_replaces_the_prints_fixed_words(case):
    raw = copy.deepcopy(BUREAU)
    raw["reportData"]["accountList"] = [{**LOAN, "accountStatus": "CURRENT", "principalAmount": "500", "accountOwner": "Joint", "lastPaymentDate": at("2026-11-30 10:00"), "accountOpeningDate": at("2026-01-31 08:00")}]
    case.answer(raw)
    account = documented_shape(case.read().json())["performingAccounts"][0]
    assert (account["ownership"], account["lastPayment"], account["listingDate"], account["listedAmount"]) == ("Joint", "2026-11-30T08:00:00.000Z", "2026-01-31T06:00:00.000Z", None)


def test_the_summary_tables_odd_lines(case):
    raw = copy.deepcopy(BUREAU)
    raw["reportData"]["summary"] = {
        "both": {"mySector": at("2024-01-01 00:30"), "otherSectors": at("2025-09-19 23:30")}, "day": "2025-09-19", "empty": None, "list": [1, 2], "nested": {"mySector": {"value": 7}, "otherSectors": [1]}, "notADay": "2025-19-19",
        "npaTotalValueList": [{"currency": "ZMW", "mySector": 0, "otherSectors": "7,388.00"}, {"currency": "USD", "mySector": 5}], "number": 20250919, "numberAsText": "10001201", "onlyMine": {"mySector": 2}, "word": "unknown"}
    case.answer(raw)
    body = documented_shape(case.read().json())
    assert [tuple(line.values()) for line in body["summary"]] == [  # a figure it can't read is null, and not zero
        ("both", None, None, "2024-01-01", "2024-01-01", "2025-09-19", None), ("day", None, None, "2025-09-19", "2025-09-19", None, None),
        ("list", None, None, None, None, None, None), ("nested", None, None, None, None, None, None), ("notADay", None, None, None, None, None, None),
        ("npaTotalValueList", 0, 7388, None, None, None, "ZMW"), ("npaTotalValueList", 5, None, None, None, None, "USD"),
        ("number", 20250919, None, None, None, None, None), ("numberAsText", 10001201, None, None, None, None, None),
        ("onlyMine", 2, None, None, None, None, None), ("word", None, None, None, None, None, None)]


def test_the_latest_report_is_the_one_shown(case):
    case.answer(BUREAU, at="2026-12-10T08:00:00Z")
    newer = copy.deepcopy(BUREAU)
    newer["reportData"]["scoreOutput"] = {"grade": "AA", "positiveScore": "640"}
    case.answer(newer, at="2026-12-11T08:00:00Z")
    case.answer(BUREAU, at="2026-12-09T08:00:00Z")
    body = documented_shape(case.read().json())
    assert (body["pulledAt"], body["bureauScore"]["printed"], body["bureauScore"]["probabilityOfDefault"], body["bureauScore"]["adverseActionReasons"]) == ("2026-12-11T08:00:00.000Z", "640-AA", None, [])


def test_a_report_about_someone_else_says_so(case):
    raw = copy.deepcopy(BUREAU)
    raw["reportData"]["personalProfile"]["nationalID"] = "111111/11/1"
    built = build_stored_report(raw, {"nrc": NRC})
    case.store({**built["report"], "testIdentity": {"nrc": NRC}}, built["score"])
    assert documented_shape(case.read().json())["identity"] == {"requestedNrc": NRC, "reportedNrc": "111111/11/1", "mismatch": True, "testIdentity": NRC}


def test_a_sample_report_and_an_unknown_person_have_no_tables(case):
    sample = demo_report({"nrc": NRC})
    case.store(sample["report"], sample["score"], provider="demo", at="2026-12-10T08:00:00Z")
    body = documented_shape(case.read().json())
    assert (body["sample"], body["found"], body["header"]["bureau"], body["bureauScore"]["score"], body["personalProfile"]["bureauScore"]) == (True, True, None, sample["score"], str(sample["score"]))
    case.answer({"responseCode": 404, "reportData": {}}, at="2026-12-11T08:00:00Z")
    unknown = documented_shape(case.read().json())
    assert (unknown["sample"], unknown["found"], unknown["personalProfile"]["bureauScore"], unknown["reportSummary"]["creditScore"]) == (False, False, None, None)
    for report in (body, unknown):
        assert {tuple(report[name]) for name in ("physicalAddresses", "phones", "directorships", "shareholdings", "summary", "performingAccounts", "nonPerformingAccounts")} == {()}


def test_a_case_without_a_report(case):
    r = case.read()
    assert r.status_code == 404 and r.json() == {"code": "no_credit_report", "message": "No credit report has been pulled for this application."}


def test_only_staff_who_work_cases_and_can_see_this_one(case):
    case.answer(BUREAU)
    assert (Client().get(case.path).status_code, Client().get(case.path).json()["code"]) == (401, "unauthenticated")
    # The applicant, and staff whose role doesn't work cases: the case page doesn't give them the full report either.
    for client in (case.person("customer", case.email), case.person("dsa")):
        r = client.get(case.path)
        assert (r.status_code, r.json()["code"]) == (403, "forbidden")
    officer = case.person("loan_officer")  # works cases, but this one isn't theirs
    execute("UPDATE applications SET state = 'nowhere', workflow_version = 1 WHERE id = %s", [case.id])
    assert (officer.get(case.path).status_code, officer.get(case.path).json()["code"]) == (404, "not_found")
    execute("UPDATE applications SET assigned_officer = %s WHERE id = %s", [officer.user["id"], case.id])
    assert officer.get(case.path).status_code == 200
    for id in (uuid.uuid4(), "nothing", "-" * 36):
        assert case.person().get(f"/api/v1/applications/{id}/crb").json()["code"] == "not_found"


def test_reading_pulls_nothing_and_is_on_the_audit_log_once(case, monkeypatch):
    monkeypatch.setattr("applications.credit_pull.get_crb", lambda: pytest.fail("reading a report asked the bureau"))
    case.answer(BUREAU)
    reader = case.person()
    counts = "SELECT (SELECT count(*) FROM crb_reports)::int AS reports, (SELECT count(*) FROM application_events)::int AS events, (SELECT count(*) FROM prescreens)::int AS prescreens"
    before, case_before = fetch_one(counts), fetch_one("SELECT * FROM applications WHERE id = %s", [case.id])
    views = lambda: [(row["action"], row["actor_id"], row["detail"]) for row in fetch_all("SELECT action, actor_id, detail FROM audit_log WHERE entity_id = %s", [case.id])]  # noqa: E731
    assert [reader.get(case.path).status_code for _ in range(2)] == [200, 200]
    once = [("application.viewed", reader.user["id"], {"reference": case.reference})]
    assert views() == once
    assert reader.get(case.path.removesuffix("/crb")).status_code == 200 and views() == once  # the case page counts as the same view
    assert fetch_one(counts) == before and fetch_one("SELECT * FROM applications WHERE id = %s", [case.id]) == case_before
