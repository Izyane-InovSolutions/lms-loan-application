"""The latest bureau report, arranged as the printed report is: the same sections, in the same order
(GET /applications/:id/crb, Django only: contract/openapi.django.yaml).

crb_reports keeps the bureau's own fields (crb_normalize.py); nothing here asks the bureau. The names are
those of product109 in its public schema (https://secure3.crbafrica.com/crbws_zm/zm?wsdl=1), and the
others the printed report's page also accepted. A field it didn't send is null, but for an account's
amounts and days and an address's duration, which are 0 as printed; notReported names the account's. The
printed report's adverse-action lines are fixed text on its page, the same for everyone; here they are the
reasons the bureau gave for this person. Its totals count open accounts only, so it prints K0.00 for someone
whose one debt is written off, and add every currency together; see totals_by_currency for these."""
import datetime as dt
import math
import re
from zoneinfo import ZoneInfo

from core.contract import documented
from core.http import fail
from core.rbac import require_user
from core.security._js import js_string
from staff.db import fetch_one
from .cases import record_view
from .crb_normalize import coalesce, ensure_list, format_nrc, is_disputed, is_empty, safe_int, safe_number, safe_str, stable_stringify
from .crb_outcome import found_of, outcome_of
from .eligibility import round2
from .products import obj
from .records import application_row, find_visible_application

# Any other status is non-performing. This is the printed report's list, and the last two, which it leaves
# out and so prints as non-performing. It decides which table an account is in, not whether it is counted.
PERFORMING = ("CURRENT", "ACTIVE", "PERFORMING", "ACCOUNT CLOSED", "ACCOUNT CLOSED STATUS", "CLOSED", "SETTLED", "EARLY SETTLEMENT", "ACCOUNT ACTIVE", "PAID UP")
# An account's figures, and the bureau's names for them. Each is optional in its schema, so one it left out
# is not a zero it sent. It doesn't say that scheduledPaymentAmount is monthly: repaymentTerm is another field.
FIGURES = {"principalAmount": ("principalAmount",), "balanceAmount": ("balanceAmount", "outstandingBalance"), "daysInArrears": ("arrearDays",),
           "scheduledPayments": ("scheduledPaymentAmount", "monthlyInstalment"), "arrearsAmount": ("arrearAmount",), "worstArrear": ("worstArrear",)}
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
    sent = {figure: safe_number(next((account[name] for name in names if account.get(name) is not None), None), None) for figure, names in FIGURES.items()}
    amount = lambda figure: round2(sent[figure] or 0)  # noqa: E731
    days = lambda figure: math.trunc(sent[figure] or 0)  # noqa: E731
    return {
        "tradeSector": first(account, "tradeSector"), "currency": first(account, "currency"),
        "principalAmount": amount("principalAmount"), "balanceAmount": amount("balanceAmount"),
        "accountType": first(account, "accountType"), "lastPayment": first(account, "lastPaymentDate"), "disputed": is_disputed(account),
        "repaymentTerms": first(account, "repaymentTerm"), "listingDate": first(account, "createdDate", "accountOpeningDate"),
        "accountStatus": first(account, "accountStatus"), "daysInArrears": days("daysInArrears"),
        "scheduledPayments": amount("scheduledPayments"), "arrearsAmount": amount("arrearsAmount"),
        "listedAmount": None, "worstArrear": days("worstArrear"),
        "ownership": first(account, "accountOwner"), "accountRef": first(account, "accountNo", "accountNumber"),
        "notReported": [figure for figure, value in sent.items() if value is None],
    }


def numbered(accounts):
    return [{"number": index, **account} for index, account in enumerate(accounts, 1)]


def performs(account):
    return (account["accountStatus"] or "").upper() in PERFORMING


def totals(accounts):
    return {"accounts": len(accounts),
            "monthlyCommitments": round2(sum(account["scheduledPayments"] for account in accounts)),
            "outstandingBalance": round2(sum(account["balanceAmount"] for account in accounts)),
            "totalArrears": round2(sum(account["arrearsAmount"] for account in accounts)),
            "maxDaysInArrears": max([0, *[account["daysInArrears"] for account in accounts]]),
            "notReported": [figure for figure in ("scheduledPayments", "arrearsAmount", "daysInArrears") if any(figure in account["notReported"] for account in accounts)]}


def totals_line(currency, accounts):
    """nonPerforming is part of the line, not more to add to it."""
    return {"currency": currency, **totals(accounts), "nonPerforming": totals([account for account in accounts if not performs(account)])}


def currency_code(account):
    """The currency to count the account under, or None if the bureau gave no currency code. XXX is the
    standard code for "no currency"."""
    code = (account["currency"] or "").upper()
    return code if re.fullmatch("[A-Z]{3}", code) and code != "XXX" else None


def totals_by_currency(accounts):
    """The totals of the accounts that still have a balance, whatever their status and even if disputed. One
    with nothing left to pay is out, although the bureau can still give its old instalment. Each currency
    has its own line, kwacha first: amounts are never converted, or added across currencies. An account
    without a currency code has a line to itself, with whatever the bureau sent, since two may differ."""
    owed = [account for account in accounts if account["balanceAmount"] > 0]
    known = sorted({currency_code(account) for account in owed} - {None}, key=lambda code: (code != "ZMW", code))
    return [*[totals_line(code, [account for account in owed if currency_code(account) == code]) for code in known],
            *[totals_line(account["currency"], [account]) for account in owed if not currency_code(account)]]


def report_summary(accounts):
    """The figures are the kwacha line's. They had no currency when this was first published; anything
    owed in another is in totalsByCurrency only, and otherCurrencies says when there is some."""
    lines = totals_by_currency(accounts)
    kwacha = next((line for line in lines if line["currency"] == "ZMW"), None) or totals_line("ZMW", [])
    return {**kwacha, "otherCurrencies": any(line["currency"] != "ZMW" for line in lines), "totalsByCurrency": lines}


def printed_report(row):
    """A crb_reports row in the printed report's layout."""
    report = obj(row.get("report"))
    data = obj(report.get("reportData"))
    header, profile = obj(data.get("header")), obj(data.get("personalProfile"))
    score, grade, outcome = row.get("score"), report.get("grade"), outcome_of(report)
    printed_score = "-".join(js_string(part) for part in (score, grade) if part is not None) or None
    # The bureau can repeat an account. Only an identical one is dropped: references are masked, so two
    # accounts can share one.
    accounts = [account_row(account) for account in unique(entries(data, "accountList"), stable_stringify)]
    addresses = [{"address": first(entry, "address", "physicalAddress", "line1", "line"), "city": first(entry, "city", "town"),
                  "durationMonths": safe_int(coalesce(entry, "durationInMonths", "durationMonths"), 0), "durationYears": safe_int(coalesce(entry, "durationInYears", "durationYears"), 0)} for entry in entries(data, "addressList")]
    phones = [{"phoneNumber": first(entry, "phoneNo", "phoneNumber"), "phoneType": first(entry, "phoneType")} for entry in entries(data, "phoneList")]
    company = lambda entry: {"companyCrn": first(entry, "companyCrn", "companyCRN"), "companyName": first(entry, "companyName")}  # noqa: E731
    directorships = [{**company(entry), "title": first(entry, "title", "position")} for entry in entries(data, "directorshipList")]
    shareholdings = [{**company(entry), "numberOfShares": safe_number(entry.get("numberOfShares"), None), "value": safe_number(entry.get("shareValue"), None)} for entry in entries(data, "shareholdingList")]
    return {
        "id": row["id"], "applicationId": row["applicationId"], "provider": row["provider"], "pulledAt": row["createdAt"],
        "sample": bool(report.get("sample")), "found": found_of(outcome), "outcome": outcome, "responseCode": report.get("responseCode"),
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
        "performingAccounts": numbered([account for account in accounts if performs(account)]),
        "nonPerformingAccounts": numbered([account for account in accounts if not performs(account)]),
        "creditScoreBands": [{"band": band, "from": low, "to": high, "risk": RISKS.get(band)} for band, low, high in SCORE_BANDS],
        "bureauScore": {"score": score, "grade": grade, "printed": printed_score, "probabilityOfDefault": report.get("probabilityOfDefault"),
                        "adverseActionReasons": ensure_list(report.get("reasonCodes"))},
        "reportSummary": {**report_summary(accounts), "creditScore": score, "grade": grade},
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
