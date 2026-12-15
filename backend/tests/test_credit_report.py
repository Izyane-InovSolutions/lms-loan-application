"""GET /api/v1/applications/:id/crb: the stored bureau report in the printed report's layout.

BUREAU is the bureau's answer behind the owner's sample print (its own test identity), in the field names
and types of the bureau's schema; every expected figure below is read off that print, except the totals.
The print counts open accounts only and shows K0.00; the owner chose to count every account with a balance."""
import copy
import datetime as dt
import json
import uuid
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.test import Client
from openapi_schema_validator import OAS30Validator

from applications import credit_pull
from applications.crb_normalize import build_stored_report
from applications.crb_provider import CrbError, demo_report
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
                "repaymentTerms": "Monthly", "daysInArrears": 0, "scheduledPayments": 0, "arrearsAmount": 0, "listedAmount": None, "worstArrear": 0, "ownership": None, "notReported": []}
SECTIONS = ["header", "personalProfile", "physicalAddresses", "phones", "directorships", "shareholdings", "summary", "performingAccounts",
            "nonPerformingAccounts", "creditScoreBands", "bureauScore", "reportSummary"]


def bureau(accounts):
    """The bureau's answer, with these accounts."""
    raw = copy.deepcopy(BUREAU)
    raw["reportData"]["accountList"] = accounts
    return raw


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


def money(accounts, commitments, outstanding, arrears, days, missing=()):
    return {"accounts": accounts, "monthlyCommitments": commitments, "outstandingBalance": outstanding, "totalArrears": arrears, "maxDaysInArrears": days, "notReported": list(missing)}


NOTHING = money(0, 0, 0, 0, 0)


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
    assert (body["outcome"], body["responseCode"]) == ("report", 200)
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
    # The written-off debt is the only one left. The print shows 0.00 for it.
    debt = money(1, 1845, 7388, 7388, 150)
    kwacha = {"currency": "ZMW", **debt, "nonPerforming": debt}
    assert body["reportSummary"] == {**kwacha, "otherCurrencies": False, "totalsByCurrency": [kwacha], "creditScore": 549, "grade": "HH"}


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


def totals_of(case, accounts, **options):
    """The totals when these are the person's accounts. A second report in a test needs a later `at`."""
    case.answer(bureau(accounts), **options)
    return documented_shape(case.read().json())["reportSummary"]["totalsByCurrency"]


def owed(balance, instalment=0.0, **other):
    return {**LOAN, "accountStatus": "CURRENT", "principalAmount": "9000", "balanceAmount": balance, "scheduledPaymentAmount": instalment, **other}


def test_every_account_with_a_balance_is_counted_and_no_other(case):
    case.answer(bureau([{"currency": "ZMW", **account} for account in [
        {"accountStatus": "Current", "outstandingBalance": "1,500.255", "monthlyInstalment": 100.1, "arrearAmount": 20, "arrearDays": "31", "disputed": "true"},
        {"accountStatus": "ACTIVE", "balanceAmount": 500, "scheduledPaymentAmount": 50.2, "arrearDays": 5},
        {"accountStatus": "ACCOUNT ACTIVE", "balanceAmount": 10, "scheduledPaymentAmount": 1}, {"accountStatus": "PAID UP", "scheduledPaymentAmount": 2},
        {"accountStatus": "SETTLED", "balanceAmount": 9, "scheduledPaymentAmount": 9, "arrearDays": 99}, {"accountStatus": "Default", "balanceAmount": 70, "arrearAmount": 70, "arrearDays": 200}, {},
        # Nothing owed, although the bureau still gives an instalment, arrears and days; then an overpaid one.
        {"accountStatus": "WRITTEN OFF", "balanceAmount": 0, "scheduledPaymentAmount": 300, "arrearAmount": 300, "arrearDays": 400},
        {"accountStatus": "CURRENT", "balanceAmount": -25, "scheduledPaymentAmount": 25}]]))
    body = documented_shape(case.read().json())
    assert [(account["number"], account["accountStatus"], account["disputed"]) for account in body["performingAccounts"]] == [
        (1, "Current", True), (2, "ACTIVE", False), (3, "ACCOUNT ACTIVE", False), (4, "PAID UP", False), (5, "SETTLED", False), (6, "CURRENT", False)]
    assert [(account["number"], account["accountStatus"]) for account in body["nonPerformingAccounts"]] == [(1, "Default"), (2, None), (3, "WRITTEN OFF")]
    missing = ["scheduledPayments", "arrearsAmount", "daysInArrears"]  # some of them lack each
    assert body["reportSummary"]["totalsByCurrency"] == [{"currency": "ZMW", **money(5, 160.3, 2089.26, 90, 200, missing), "nonPerforming": money(1, 0, 70, 70, 200, ["scheduledPayments"])}]


def test_amounts_in_different_currencies_are_never_added(case):
    accounts = [
        owed(300, 30, currency="USD"), owed(40.5, 4.25, currency="EUR"), owed(1000, 100),
        owed(200, 20, currency="USD", accountStatus="WRITTEN OFF", arrearAmount=200.0, arrearDays=90), owed(2000, 150, accountStatus="DEFAULT", arrearAmount=500.0, arrearDays=45),
        owed(0.0, 999, currency="GBP"),  # nothing owed in pounds
        owed(5, 1, currency=" usd ")]
    case.answer(bureau(accounts))
    body = documented_shape(case.read().json())
    lines = body["reportSummary"]["totalsByCurrency"]
    assert lines == [
        {"currency": "ZMW", **money(2, 250, 3000, 500, 45), "nonPerforming": money(1, 150, 2000, 500, 45)},
        {"currency": "EUR", **money(1, 4.25, 40.5, 0, 0), "nonPerforming": NOTHING},
        {"currency": "USD", **money(3, 51, 505, 200, 90), "nonPerforming": money(1, 20, 200, 200, 90)}]
    # The figures outside the lines are the kwacha line's, and each account keeps the bureau's amount and currency.
    assert {key: body["reportSummary"][key] for key in lines[0]} == lines[0] and body["reportSummary"]["otherCurrencies"] is True
    listed = [*body["performingAccounts"], *body["nonPerformingAccounts"]]
    assert sorted((account["currency"], account["balanceAmount"], account["scheduledPayments"]) for account in listed) == sorted(
        (account["currency"].strip(), account["balanceAmount"], account["scheduledPaymentAmount"]) for account in accounts)


def test_debts_in_a_foreign_currency_only_are_not_shown_as_kwacha(case):
    closed_kwacha_loan = BUREAU["reportData"]["accountList"][0]
    assert totals_of(case, [closed_kwacha_loan, owed(75, 5, currency="USD"), owed(25, 3, currency="USD")]) == [{"currency": "USD", **money(2, 8, 100, 0, 0), "nonPerforming": NOTHING}]
    summary = case.read().json()["reportSummary"]
    assert {key: summary[key] for key in ("currency", *NOTHING)} == {"currency": "ZMW", **NOTHING} and summary["otherCurrencies"] is True


def test_an_account_without_a_currency_is_not_taken_for_kwacha(case):
    case.answer(bureau([owed(10, 1, currency=None), owed(1000, 100), owed(20, 2, currency="N/A")]))
    body = documented_shape(case.read().json())
    assert [account["currency"] for account in body["performingAccounts"]] == [None, "ZMW", None]
    # Nor are the two added to each other: they may not be in the same currency.
    assert [(line["currency"], line["accounts"], line["monthlyCommitments"], line["outstandingBalance"]) for line in body["reportSummary"]["totalsByCurrency"]] == [("ZMW", 1, 100, 1000), (None, 1, 1, 10), (None, 1, 2, 20)]
    assert (body["reportSummary"]["outstandingBalance"], body["reportSummary"]["otherCurrencies"]) == (1000, True)


def test_a_word_that_is_not_a_currency_code_is_kept_and_never_added(case):
    case.answer(bureau([owed(10, 1, currency="K"), owed(20, 2, currency="K"), owed(30, 3, currency="XXX"), owed(40, 4, currency="Zambian Kwacha"), owed(50, 5, currency="ZMK"), owed(60, 6, currency="ZMK", accountStatus="DEFAULT"), owed(1000, 100)]))
    body = documented_shape(case.read().json())
    assert [(line["currency"], line["accounts"], line["monthlyCommitments"], line["outstandingBalance"]) for line in body["reportSummary"]["totalsByCurrency"]] == [
        ("ZMW", 1, 100, 1000), ("ZMK", 2, 11, 110), ("K", 1, 1, 10), ("K", 1, 2, 20), ("XXX", 1, 3, 30), ("Zambian Kwacha", 1, 4, 40)]  # ZMK is the kwacha of before 2013
    assert [account["currency"] for account in body["performingAccounts"]] == ["K", "K", "XXX", "Zambian Kwacha", "ZMK", "ZMW"]


@pytest.mark.parametrize("status", ["CURRENT", "ACCOUNT CLOSED", "WRITTEN OFF", "DISPUTED", "EARLY SETTLEMENT", "Something new", None])
@pytest.mark.parametrize("disputed", ["false", "true"])
def test_only_the_balance_decides_whether_an_account_is_counted(case, status, disputed):
    account = owed(0.01, 138, accountStatus=status, disputed=disputed, arrearAmount=5.0, arrearDays=12)
    [line] = totals_of(case, [account])
    assert {key: line[key] for key in NOTHING} == money(1, 138, 0.01, 5, 12)
    for day, balance in enumerate((0.0, -0.01, -500), 11):
        assert totals_of(case, [{**account, "balanceAmount": balance}], at=f"2026-12-{day}T08:00:00Z") == []
    body = case.read().json()
    [listed] = [*body["performingAccounts"], *body["nonPerformingAccounts"]]
    assert (listed["accountStatus"], listed["disputed"], listed["balanceAmount"], listed["scheduledPayments"]) == (status, disputed == "true", -500, 138)


def test_a_closed_accounts_old_instalment_is_not_a_commitment(case):
    bank_loan, written_off, *rest = BUREAU["reportData"]["accountList"]
    assert (bank_loan["scheduledPaymentAmount"], bank_loan["balanceAmount"]) == (138, 0)
    assert totals_of(case, [bank_loan, *rest]) == []  # the sample without its one debt
    [line] = totals_of(case, [{**bank_loan, "balanceAmount": 0.01}, written_off, *rest], at="2026-12-11T08:00:00Z")  # a closed account that is still owed on
    assert (line["monthlyCommitments"], line["outstandingBalance"]) == (1983, 7388.01)


def test_a_balance_is_never_taken_for_an_instalment(case):
    no_instalment = {key: value for key, value in owed(4000.5).items() if key != "scheduledPaymentAmount"}
    [line] = totals_of(case, [no_instalment, owed(100, 250)])
    assert (line["monthlyCommitments"], line["outstandingBalance"]) == (250, 4100.5)
    [line] = totals_of(case, [no_instalment], at="2026-12-11T08:00:00Z")
    assert (line["monthlyCommitments"], line["outstandingBalance"]) == (0, 4000.5)


def test_a_figure_the_bureau_left_out_is_not_passed_off_as_zero(case):
    paid_this_month = owed(100, 0.0)  # a zero the bureau sent
    bare = {"currency": "ZMW", "accountStatus": "CURRENT", "balanceAmount": 50, "scheduledPaymentAmount": "N/A", "accountNo": "bare"}
    case.answer(bureau([paid_this_month, bare, {"currency": "ZMW", "accountStatus": "CURRENT", "scheduledPaymentAmount": 70, "accountNo": "no balance"}]))
    body = documented_shape(case.read().json())
    assert [(account["scheduledPayments"], account["notReported"]) for account in body["performingAccounts"]] == [
        (0, []), (0, ["principalAmount", "daysInArrears", "scheduledPayments", "arrearsAmount", "worstArrear"]), (70, ["principalAmount", "balanceAmount", "daysInArrears", "arrearsAmount", "worstArrear"])]
    # The last has no balance to count. The total says that it lacks the second one's instalment.
    assert body["reportSummary"]["totalsByCurrency"] == [{"currency": "ZMW", **money(2, 0, 150, 0, 0, ["scheduledPayments", "arrearsAmount", "daysInArrears"]), "nonPerforming": NOTHING}]
    [line] = totals_of(case, [paid_this_month], at="2026-12-11T08:00:00Z")
    assert (line["monthlyCommitments"], line["notReported"]) == (0, [])


def test_a_repeated_account_is_counted_once(case):
    accounts = BUREAU["reportData"]["accountList"]
    reordered = [dict(reversed(account.items())) for account in accounts]
    [line] = totals_of(case, [*accounts, *reordered])
    assert (line["accounts"], line["monthlyCommitments"], line["outstandingBalance"], line["nonPerforming"]["accounts"]) == (1, 1845, 7388, 1)
    # Another loan behind the same masked reference is another debt.
    [line] = totals_of(case, [*accounts, {**accounts[1], "createdDate": at("2025-10-01 09:00"), "balanceAmount": 12, "scheduledPaymentAmount": 5}], at="2026-12-11T08:00:00Z")
    assert (line["accounts"], line["monthlyCommitments"], line["outstandingBalance"], line["nonPerforming"]["accounts"]) == (2, 1850, 7400, 2)


def test_accounts_without_a_reference_are_told_apart_by_everything_else(case):
    nameless = {key: value for key, value in owed(100, 10).items() if key != "tradeSector"}  # nor an accountNo
    lines = totals_of(case, [nameless, dict(nameless), {**nameless, "accountNo": "N/A"}, {**nameless, "principalAmount": "9001"}, {**nameless, "accountNo": "104XXXX112"}])
    # The second is the first again. The third has a reference field, if an empty one, so it isn't an exact copy.
    assert [(line["accounts"], line["monthlyCommitments"], line["outstandingBalance"]) for line in lines] == [(4, 40, 400)]


def test_every_total_can_be_worked_out_again_from_the_accounts_listed(case):
    case.answer(bureau([owed(300, 30, currency="USD"), owed(1000.1, 100, disputed="true"), owed(0.0, 138, accountStatus="ACCOUNT CLOSED"), owed(70.2, 7, accountStatus="ACCOUNT CLOSED"),
                        owed(200, 20, accountStatus="WRITTEN OFF", arrearAmount=200.0, arrearDays=90), owed(-5, 1), owed(40, 4, currency="USD", accountStatus="DEFAULT", arrearAmount=12.5, arrearDays=31)]))
    body = documented_shape(case.read().json())
    def again(accounts, currency):
        counted = [account for account in accounts if account["balanceAmount"] > 0 and account["currency"] == currency]
        column = lambda name: [account[name] for account in counted]  # noqa: E731
        return money(len(counted), sum(column("scheduledPayments")), round(sum(column("balanceAmount")), 2), sum(column("arrearsAmount")), max([0, *column("daysInArrears")]))
    bad = body["nonPerformingAccounts"]
    assert body["reportSummary"]["totalsByCurrency"] == [{"currency": currency, **again([*body["performingAccounts"], *bad], currency), "nonPerforming": again(bad, currency)} for currency in ("ZMW", "USD")]
    assert (body["reportSummary"]["monthlyCommitments"], body["reportSummary"]["outstandingBalance"]) == (127, 1270.3)


def test_the_totals_leave_the_bureaus_data_as_it_was(case):
    case.answer(BUREAU)
    stored = lambda: fetch_all("SELECT * FROM crb_reports WHERE application_id = %s", [case.id])  # noqa: E731
    before = stored()
    body = case.read().json()
    assert stored() == before and before[0]["report"] == json.loads(dumps(build_stored_report(BUREAU, {"nrc": NRC})["report"]))
    # Each account is listed with the bureau's own figures, counted or not.
    listed = [*body["performingAccounts"], *body["nonPerformingAccounts"]]
    assert sorted((account["accountRef"], account["scheduledPayments"], account["balanceAmount"]) for account in listed) == sorted(
        (account["accountNo"], account["scheduledPaymentAmount"], account["balanceAmount"]) for account in BUREAU["reportData"]["accountList"])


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
    body = documented_shape(case.read().json())
    assert body["identity"] == {"requestedNrc": NRC, "reportedNrc": "111111/11/1", "mismatch": True, "testIdentity": NRC}
    assert (body["found"], body["outcome"]) == (True, "identity_mismatch")


def test_a_sample_report_and_an_unknown_person_have_no_tables(case):
    sample = demo_report({"nrc": NRC})
    case.store(sample["report"], sample["score"], provider="demo", at="2026-12-10T08:00:00Z")
    body = documented_shape(case.read().json())
    assert (body["sample"], body["found"], body["header"]["bureau"], body["bureauScore"]["score"], body["personalProfile"]["bureauScore"]) == (True, True, None, sample["score"], str(sample["score"]))
    case.answer({"responseCode": 404, "reportData": {}}, at="2026-12-11T08:00:00Z")
    unknown = documented_shape(case.read().json())
    assert (unknown["sample"], unknown["found"], unknown["personalProfile"]["bureauScore"], unknown["reportSummary"]["creditScore"]) == (False, None, None, None)
    assert (body["outcome"], body["responseCode"], unknown["outcome"], unknown["responseCode"]) == ("report", None, "unconfirmed", 404)
    assert body["reportSummary"]["totalsByCurrency"] == unknown["reportSummary"]["totalsByCurrency"] == []
    for report in (body, unknown):
        assert {tuple(report[name]) for name in ("physicalAddresses", "phones", "directorships", "shareholdings", "summary", "performingAccounts", "nonPerformingAccounts")} == {()}


def test_an_answer_without_a_report_is_not_proof_of_no_record(case, monkeypatch):
    # What the bureau answered about its own test person, with no explanation.
    case.answer({"responseCode": 109})
    read = lambda: tuple(documented_shape(case.read().json())[key] for key in ("found", "outcome", "responseCode"))  # noqa: E731
    assert read() == (None, "unconfirmed", 109)
    # If the bureau confirms a code to mean that it has no record, only that code says so.
    monkeypatch.setattr("applications.crb_outcome.NO_RECORD_CODES", (777,))
    outcomes = []
    for day, raw in enumerate([{"responseCode": 777}, {"responseCode": 109}, {"responseCode": -1}, {}, {"reportData": {}}, {**BUREAU, "responseCode": 777}, {**BUREAU, "responseCode": 109}], 11):
        case.answer(raw, at=f"2026-12-{day}T08:00:00Z")
        outcomes.append(read())
    assert outcomes == [(False, "no_record", 777), (None, "unconfirmed", 109), (None, "unconfirmed", -1), (None, "empty", None), (None, "empty", None), (True, "report", 777), (True, "report", 109)]


def test_a_report_that_does_not_say_whose_it_is_is_incomplete(case):
    raw = copy.deepcopy(BUREAU)
    del raw["reportData"]["personalProfile"]
    case.answer(raw)
    body = documented_shape(case.read().json())
    assert (body["found"], body["outcome"], body["identity"]["reportedNrc"], body["identity"]["mismatch"], body["reportSummary"]["outstandingBalance"]) == (True, "incomplete", None, False, 7388)


class Bureau:
    """A bureau whose next answer is `answer`, or which fails with it."""
    name, sample = "product109", False

    def __init__(self, answer):
        self.answer = answer

    def fetch_report(self, identity):
        if isinstance(self.answer, CrbError):
            raise self.answer
        return build_stored_report(self.answer, identity)


@pytest.fixture
def pull(case, monkeypatch):
    """Runs a credit check on the case, as a member of staff does, with a bureau that answers this."""
    data = {"personalInfo": {"firstName": "Ada", "surname": "Banda", "nrc": NRC}, "employmentInfo": {"nationality": "Zambia"}}
    execute("UPDATE applications SET data = %s::jsonb WHERE id = %s", [dumps(data), case.id])
    execute("INSERT INTO consents (application_id, type, granted, notice_version, method) VALUES (%s, 'crb', true, 'unit', 'applicant_checkbox')", [case.id])
    monkeypatch.setattr(credit_pull, "run_prescreen", lambda *args, **kwargs: None)

    def run(answer):
        monkeypatch.setattr(credit_pull, "get_crb", lambda: Bureau(answer))
        return case.person().post(case.path, content_type="application/json")
    return run


@pytest.mark.parametrize("code", ["crb_auth_failed", "crb_fault", "crb_server_error", "crb_malformed_response", "crb_timeout"])
def test_a_request_that_failed_is_an_error_and_not_an_answer(case, pull, code):
    r = pull(CrbError("The bureau did not answer as it should.", code=code))
    assert (r.status_code, r.json()["code"]) == (502, code)
    assert fetch_all("SELECT id FROM crb_reports WHERE application_id = %s", [case.id]) == []
    assert case.read().json()["code"] == "no_credit_report"
    assert [event["message"] for event in fetch_all("SELECT message FROM application_events WHERE application_id = %s", [case.id])] == ["Credit bureau check failed: The bureau did not answer as it should."]
    [audit] = fetch_all("SELECT detail FROM audit_log WHERE entity_id = %s AND action = 'application.crb_failed'", [case.id])
    assert audit["detail"]["code"] == code


def test_an_unexplained_answer_is_kept_with_its_code(case, pull):
    r = pull({"responseCode": 109})
    assert r.status_code == 200
    [row] = fetch_all("SELECT score, report FROM crb_reports WHERE application_id = %s", [case.id])
    assert (row["score"], row["report"]["responseCode"], row["report"]["product"]) == (None, 109, "109")
    body = documented_shape(case.read().json())
    assert (body["found"], body["outcome"], body["responseCode"], body["reportSummary"]["totalsByCurrency"]) == (None, "unconfirmed", 109, [])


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
