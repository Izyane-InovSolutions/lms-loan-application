"""Product 109 report normalization (api/_lib/crb/normalize.js)."""
import datetime as dt
import hashlib
import math
import re

from core.security._js import iso_string, js_string, js_trim, js_truthy, json_stringify
from staff.views.users import js_to_number
from .eligibility import format_number, round2
from .products import obj

EMPTY = {"", "N/A", "#N/A", "-", "--", " - ", "—", "NOT AVAILABLE", "UNSPECIFIED"}
ACTIVE = ("active", "current", "performing", "open", "normal", "good", "closed", "settled", "early settlement", "account closed", "account closed status")
SECTIONS = ("accountList", "bouncedChequeList", "phoneList", "addressList", "directorshipList", "shareholdingList", "postalAddressList", "recentEnquiryList")


def is_empty(value):
    return value is None or isinstance(value, str) and value in EMPTY


def ensure_list(value):
    return [] if not js_truthy(value) else value if isinstance(value, list) else [value]


def safe_str(value):
    if is_empty(value) or isinstance(value, (list, dict)):
        return None
    return js_trim(js_string(value)) or None


def safe_number(value, fallback=0):
    if is_empty(value):
        return fallback
    number = js_to_number(js_string(value).replace(",", "").strip())
    return number if math.isfinite(number) else fallback


def safe_int(value, fallback=None):
    number = safe_number(value, math.nan)
    return math.trunc(number) if math.isfinite(number) else fallback


def json_safe(value):
    if isinstance(value, list):
        return [json_safe(entry) for entry in value]
    if isinstance(value, (dt.datetime, dt.date)):
        return iso_string(value)
    if isinstance(value, dict):
        return {key: json_safe(entry) for key, entry in value.items() if key != "attributes"}
    return None if is_empty(value) else value


def format_nrc(nrc):
    if not js_truthy(nrc):
        return ""
    tidy = re.sub(r"\s+", " ", re.sub(r"\s*([/-])\s*", r"\1", js_string(nrc).strip()))
    match = re.fullmatch(r"([0-9]+)[/ -]([0-9]+)[/ -]([0-9])", tidy)
    return "/".join(match.groups()) if match else re.sub(r"\s+", "", tidy)


def normalize_report(raw):
    safe = json_safe(raw) or {}
    rd = safe["reportData"] if isinstance(obj(safe).get("reportData"), (dict, list)) else safe
    rd = obj(rd)
    result = {key: rd.get(key) if js_truthy(rd.get(key)) else {} for key in ("personalProfile", "scoreOutput", "summary", "header")}
    result.update({key: ensure_list(rd.get(key) if js_truthy(rd.get(key)) or key != "addressList" else rd.get("physicalAddressList")) for key in SECTIONS})
    return result


def is_disputed(account):
    value = obj(account).get("disputed")
    return value.strip().lower() == "true" if isinstance(value, str) else js_truthy(value)


def coalesce(source, first, second):
    return source.get(first) if source.get(first) is not None else source.get(second)


def extract_commitments(report_data, *, include_disputed=False):
    commitments, outstanding, arrears, days = 0, 0, 0, 0
    for account in ensure_list(obj(report_data).get("accountList")):
        if not js_truthy(account) or is_disputed(account) and not include_disputed:
            continue
        status = js_string(account.get("accountStatus") or "").strip().lower()
        balance = safe_number(coalesce(account, "balanceAmount", "outstandingBalance"))
        active = any(keyword in status for keyword in ACTIVE) or balance > 100
        if "written off" in status:
            active = False
        if not active:
            continue
        commitments += safe_number(coalesce(account, "scheduledPaymentAmount", "monthlyInstalment"))
        outstanding += balance
        arrears += safe_number(account.get("arrearAmount"))
        days = max(days, safe_int(account.get("arrearDays"), 0))
    return {"commitments": round2(commitments), "outstanding": round2(outstanding), "arrears": round2(arrears), "arrearDays": days}


def stable_stringify(value):
    if isinstance(value, list):
        return "[" + ",".join(stable_stringify(entry) for entry in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(json_stringify(key) + ":" + stable_stringify(value[key]) for key in sorted(value, key=lambda key: key.encode("utf-16-be", errors="surrogatepass"))) + "}"
    return json_stringify(value)


def report_fingerprint(data):
    return hashlib.sha256(stable_stringify(data).encode("utf-8")).hexdigest()


def adverse_listings(accounts):
    counted = [account for account in accounts if js_truthy(account) and not is_disputed(account)]
    arrears = [account for account in counted if safe_number(account.get("arrearAmount")) > 0]
    return {"accountsInArrears": len(arrears), "arrearsOnRecord": round2(sum(safe_number(account.get("arrearAmount")) for account in arrears)), "worstArrearDays": max([0, *[safe_int(account.get("arrearDays"), 0) for account in arrears]]), "writtenOff": sum("written off" in js_string(account.get("accountStatus") or "").lower() for account in counted)}


def describe_record(accounts, adverse):
    parts = [f"{len(accounts)} {'account' if len(accounts) == 1 else 'accounts'} on record"]
    if adverse["writtenOff"]:
        parts.append(f"{adverse['writtenOff']} written off")
    parts.append(f"K{format_number(adverse['arrearsOnRecord'])} in arrears on {adverse['accountsInArrears']} (worst {adverse['worstArrearDays']} days)" if adverse["accountsInArrears"] else "none in arrears")
    return ", ".join(parts) + "."


def build_stored_report(raw, requested):
    rd, raw = normalize_report(raw), obj(raw)
    response_code = safe_int(raw.get("responseCode") if raw.get("responseCode") is not None else obj(raw.get("reportData")).get("responseCode"))
    enquiries = len(rd["recentEnquiryList"])
    rd["recentEnquiryList"] = sorted(rd["recentEnquiryList"], key=lambda entry: js_string(obj(entry).get("enquiryDate") or ""), reverse=True)[:100]
    score, profile = obj(rd["scoreOutput"]), obj(rd["personalProfile"])
    totals, adverse = extract_commitments(rd), adverse_listings(rd["accountList"])
    grade, band = safe_str(coalesce(score, "grade", "CreditGrade")), safe_str(score.get("scoreBand"))
    reported_nrc = format_nrc(safe_str(coalesce(profile, "nationalID", "nationalId")))
    found = bool(rd["personalProfile"] or rd["scoreOutput"] or rd["accountList"])
    name_parts = [safe_str(profile.get("otherNames")), safe_str(profile.get("surname"))]
    reported_name = safe_str(profile.get("fullName")) or " ".join(part for part in name_parts if part) or None
    return {"score": safe_int(coalesce(score, "positiveScore", "CreditScore")), "report": {
        "product": "109", "found": found, "band": band or (f"Grade {grade}" if grade else "No grade returned") if found else "No record at the bureau",
        "summary": describe_record(rd["accountList"], adverse) if found else "The bureau returned no credit report for this NRC" + (f" (bureau response code {response_code})" if response_code is not None else "") + ".",
        "responseCode": response_code, "grade": grade, "scoreBand": band, "probabilityOfDefault": safe_number(coalesce(score, "probability", "ProbabilityOfDefault"), None),
        "reasonCodes": [value for value in [safe_str(score.get(key)) for key in ("reasonCodeAARC1", "reasonCodeAARC2", "reasonCodeAARC3", "reasonCodeAARC4")] if value],
        **totals, **adverse, "recentEnquiries": enquiries, "bouncedCheques": len(rd["bouncedChequeList"]),
        "identity": {"requestedNrc": requested["nrc"], "reportedNrc": reported_nrc or None, "mismatch": bool(reported_nrc) and reported_nrc != requested["nrc"], "reportedName": reported_name},
        "reportDate": safe_str(obj(rd["header"]).get("reportDate")), "requestNo": safe_str(coalesce(obj(rd["header"]), "requestNo", "requestNumber")),
        "fingerprint": report_fingerprint(rd), "reportData": rd}}
