"""The latest bureau report, arranged as the printed report is: the same sections, in the same order
(GET /applications/:id/crb, Django only: contract/openapi.django.yaml).

crb_reports keeps the bureau's own fields (crb_normalize.py); nothing here asks the bureau. The names are
those of product109 in its public schema (https://secure3.crbafrica.com/crbws_zm/zm?wsdl=1), and the
others the printed report's page also accepted. A field it didn't send is null, but for an account's
amounts and days and an address's duration, which are 0 as printed. The printed report's adverse-action
lines are fixed text on its page, the same for everyone; here they are the reasons the bureau gave for
this person."""
import datetime as dt
import re
from zoneinfo import ZoneInfo

from core.contract import documented
from core.http import fail
from core.rbac import require_user
from core.security._js import js_string
from staff.db import fetch_one
from .cases import record_view
from .crb_normalize import coalesce, ensure_list, format_nrc, is_disputed, is_empty, safe_int, safe_number, safe_str, stable_stringify
from .eligibility import round2
from .products import obj
from .records import application_row, find_visible_application

# A status on neither list is non-performing. These are the printed report's lists, and the last of each,
# which it leaves out and so prints as non-performing.
OPEN = ("CURRENT", "ACTIVE", "PERFORMING", "ACCOUNT ACTIVE")
SETTLED = ("ACCOUNT CLOSED", "ACCOUNT CLOSED STATUS", "CLOSED", "SETTLED", "EARLY SETTLEMENT", "PAID UP")
# The printed report's index.
SCORE_BANDS = [("AA", 624, None), ("BB", 615, 623), ("CC", 608, 614), ("DD", 601, 607), ("EE", 596, 600),
               ("FF", 584, 595), ("GG", 567, 583), ("HH", 548, 566), ("II", 529, 547), ("JJ", 0, 528)]
RISKS = {"AA": "Lowest risk", "JJ": "Highest risk"}


def entries(report_data, name):
    return [entry for entry in ensure_list(report_data.get(name)) if isinstance(entry, dict)]


def first(source, *names):
    return next((value for value in (safe_str(source.get(name)) for name in names) if value), None)


def unique(rows, key):
    seen = {}
    for row in rows:
        seen.setdefault(key(row), row)
    return list(seen.values())


def day_of(value):
    """The day, in Lusaka as printed, of a time the bureau sent (kept in UTC), or None for anything else."""
    if not isinstance(value, str) or not re.match(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        at = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    return (at.astimezone(ZoneInfo("Africa/Lusaka")) if at.tzinfo else at).date().isoformat()


def summary_row(name, value, currency=None):
    """One line of the Summary table. A figure the bureau didn't send, or sent in a shape this doesn't
    know, is null where the printed report shows 0.00: a zero would say there is nothing. Where both
    sectors have a date, the printed report shows only the first, so each is here too."""
    mine, other = (value.get("mySector"), value.get("otherSectors")) if isinstance(value, dict) else (value, None)
    my_day, other_day = day_of(mine), day_of(other)
    if my_day or other_day:
        mine = other = None
    known = lambda sent: None if isinstance(sent, (dict, list)) else safe_number(sent, None)  # noqa: E731
    return {"name": name, "yourSector": known(mine), "otherSectors": known(other), "date": my_day or other_day,
            "yourSectorDate": my_day, "otherSectorsDate": other_day, "currency": currency}


def summary_rows(summary):
    """Alphabetical, as printed (jsonb doesn't keep the bureau's order), without the lines it left empty.
    The total values are a list, with a line here for each currency; the printed report shows 0.00."""
    rows = []
    for name in sorted(key for key, value in obj(summary).items() if not is_empty(value)):
        value = summary[name]
        parts = value if isinstance(value, list) and value and all(isinstance(part, dict) for part in value) else [value]
        rows += [summary_row(name, part, safe_str(obj(part).get("currency"))) for part in parts]
    return rows


def account_row(account):
    """One account. The bureau has no listed amount: the label is on the printed report, always blank."""
    amount = lambda *names: round2(safe_number(next((account[name] for name in names if account.get(name) is not None), None)))  # noqa: E731
    return {
        "tradeSector": first(account, "tradeSector"), "currency": first(account, "currency") or "ZMW",
        "principalAmount": amount("principalAmount"), "balanceAmount": amount("balanceAmount", "outstandingBalance"),
        "accountType": first(account, "accountType"), "lastPayment": first(account, "lastPaymentDate"), "disputed": is_disputed(account),
        "repaymentTerms": first(account, "repaymentTerm"), "listingDate": first(account, "createdDate", "accountOpeningDate"),
        "accountStatus": first(account, "accountStatus"), "daysInArrears": safe_int(account.get("arrearDays"), 0),
        "scheduledPayments": amount("scheduledPaymentAmount", "monthlyInstalment"), "arrearsAmount": amount("arrearAmount"),
        "listedAmount": None, "worstArrear": safe_int(account.get("worstArrear"), 0),
        "ownership": first(account, "accountOwner"), "accountRef": first(account, "accountNo", "accountNumber"),
    }


def numbered(accounts):
    return [{"number": index, **account} for index, account in enumerate(accounts, 1)]


def totals(accounts):
    return {"monthlyCommitments": round2(sum(account["scheduledPayments"] for account in accounts)),
            "outstandingBalance": round2(sum(account["balanceAmount"] for account in accounts)),
            "totalArrears": round2(sum(account["arrearsAmount"] for account in accounts)),
            "maxDaysInArrears": max([0, *[account["daysInArrears"] for account in accounts]])}


def printed_report(row):
    """A crb_reports row in the printed report's layout."""
    report = obj(row.get("report"))
    data = obj(report.get("reportData"))
    header, profile = obj(data.get("header")), obj(data.get("personalProfile"))
    score, grade = row.get("score"), report.get("grade")
    printed_score = "-".join(js_string(part) for part in (score, grade) if part is not None) or None
    # The bureau can repeat an account. Only an identical one is dropped: references are masked, so two
    # accounts can share one.
    accounts = [account_row(account) for account in unique(entries(data, "accountList"), stable_stringify)]
    status = lambda account: (account["accountStatus"] or "").upper()  # noqa: E731
    performing = [account for account in accounts if status(account) in OPEN + SETTLED]
    non_performing = [account for account in accounts if status(account) not in OPEN + SETTLED]
    current = [account for account in performing if status(account) in OPEN]
    addresses = [{"address": first(entry, "address", "physicalAddress", "line1", "line"), "city": first(entry, "city", "town"),
                  "durationMonths": safe_int(coalesce(entry, "durationInMonths", "durationMonths"), 0), "durationYears": safe_int(coalesce(entry, "durationInYears", "durationYears"), 0)} for entry in entries(data, "addressList")]
    phones = [{"phoneNumber": first(entry, "phoneNo", "phoneNumber"), "phoneType": first(entry, "phoneType")} for entry in entries(data, "phoneList")]
    company = lambda entry: {"companyCrn": first(entry, "companyCrn", "companyCRN"), "companyName": first(entry, "companyName")}  # noqa: E731
    directorships = [{**company(entry), "title": first(entry, "title", "position")} for entry in entries(data, "directorshipList")]
    shareholdings = [{**company(entry), "numberOfShares": safe_number(entry.get("numberOfShares"), None), "value": safe_number(entry.get("shareValue"), None)} for entry in entries(data, "shareholdingList")]
    return {
        "id": row["id"], "applicationId": row["applicationId"], "provider": row["provider"], "pulledAt": row["createdAt"],
        "sample": bool(report.get("sample")), "found": report.get("found") is not False,
        "identity": {"requestedNrc": obj(report.get("identity")).get("requestedNrc"), "reportedNrc": obj(report.get("identity")).get("reportedNrc"),
                     "mismatch": bool(obj(report.get("identity")).get("mismatch")), "testIdentity": obj(report.get("testIdentity")).get("nrc")},
        "header": {"bureau": first(header, "crbName"), "requester": first(header, "requester"), "product": first(header, "productDisplayName"),
                   "reportDate": report.get("reportDate"), "requestNo": report.get("requestNo")},
        "personalProfile": {
            "crn": first(profile, "crn", "CRN"),
            "names": first(profile, "fullName") or " ".join(part for part in (first(profile, "surname"), first(profile, "otherNames")) if part) or None,
            "id": format_nrc(first(profile, "nationalID", "nationalId")) or None, "gender": first(profile, "gender"), "bureauScore": printed_score},
        "physicalAddresses": unique([entry for entry in addresses if entry["address"]], lambda entry: (entry["address"].upper(), (entry["city"] or "").upper())),
        # The bureau sends amounts among the phone numbers ("55628606.15"); the printed report drops them.
        "phones": unique([entry for entry in phones if entry["phoneNumber"] and "." not in entry["phoneNumber"]], lambda entry: "".join(c for c in entry["phoneNumber"] if c.isdigit())),
        "directorships": unique([entry for entry in directorships if entry["companyCrn"] or entry["companyName"]], lambda entry: tuple(entry.values())),
        "shareholdings": unique([entry for entry in shareholdings if entry["companyCrn"] or entry["companyName"]], lambda entry: tuple(entry.values())),
        "summary": summary_rows(data.get("summary")),
        "performingAccounts": numbered(performing),
        "nonPerformingAccounts": numbered(non_performing),
        "creditScoreBands": [{"band": band, "from": low, "to": high, "risk": RISKS.get(band)} for band, low, high in SCORE_BANDS],
        "bureauScore": {"score": score, "grade": grade, "printed": printed_score, "probabilityOfDefault": report.get("probabilityOfDefault"),
                        "adverseActionReasons": ensure_list(report.get("reasonCodes"))},
        # As printed, the first figures count open accounts only, so a written-off debt isn't in them:
        # nonPerforming says what they leave out.
        "reportSummary": {**totals(current), "creditScore": score, "grade": grade, "nonPerforming": {"accounts": len(non_performing), **totals(non_performing)}},
    }


@documented("GET", "/api/v1/applications/{id}/crb")
def get_credit_report(request, id):
    viewer = require_user(request, permission="cases.work")
    application = find_visible_application(viewer, id)
    row = application_row(fetch_one("SELECT * FROM crb_reports WHERE application_id=%s ORDER BY created_at DESC LIMIT 1", [application["id"]]))
    if not row:
        fail(404, "No credit report has been pulled for this application.", "no_credit_report")
    record_view(request, viewer, application, id)
    return printed_report(row)
