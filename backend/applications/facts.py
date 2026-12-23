"""Server-computed credit facts (api/_lib/prescreen/facts.js)."""
import datetime as dt
import math
import re

from core.security._js import js_string, js_truthy
from staff.views.users import js_to_number
from .collateral import appraised_items, collateral_items, collateral_lending_value, collateral_value
from .document_checks import find_form_mismatches
from .eligibility import round2
from .policy import fixed
from .products import obj
from .terms import FREQUENCIES, summarize_terms

TPIN_SLOTS = ("taxClearance", "latestTaxComplianceReturn")


def parse_amount(value):
    raw = re.sub(r"[^0-9.\-]", "", js_string("" if value is None else value))
    match = re.match(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", raw)
    number = float(match[0]) if match else math.nan
    return number if math.isfinite(number) and number > 0 else None


def ratio(numerator, denominator):
    return float(fixed(js_to_number(numerator) / js_to_number(denominator), 3)) if js_truthy(numerator) and js_truthy(denominator) else None


def parse_date(value):
    if not js_truthy(value):
        return None
    if isinstance(value, dt.datetime):
        return value
    try:
        if isinstance(value, (int, float, bool)):
            return dt.datetime.fromtimestamp(value / 1000, dt.timezone.utc)
        # Date-only strings use UTC, as Node. Legacy slash dates are accepted too.
        raw = js_string(value)
        try:
            return dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return dt.datetime.strptime(raw, "%m/%d/%Y")
    except (ValueError, OverflowError, OSError):
        return None


def whole_years_since(value, now=None):
    date, now = parse_date(value), now or dt.datetime.now(dt.timezone.utc)
    return now.year - date.year - ((now.month, now.day) < (date.month, date.day)) if date else None


def months_since(value, now=None):
    date, now = parse_date(value), now or dt.datetime.now(dt.timezone.utc)
    return max(0, (now.year - date.year) * 12 + now.month - date.month) if date else None


def expected_for(loan_type, data, slot):
    data = obj(data)
    if loan_type == "personal":
        info = obj(data.get("personalInfo"))
        applicant = {"name": " ".join(js_string(info[key]) for key in ("firstName", "middleName", "surname") if js_truthy(info.get(key))), **({"nrc": info["nrc"]} if "nrc" in info else {})}
        if slot in ("payslips", "nrcCopy"):
            return applicant
        if slot == "passportCopy":
            return {"name": applicant["name"], **({"passport": info["passportNumber"]} if "passportNumber" in info else {})}
        if slot in ("bankStatements", "tpin"):
            return {"name": applicant["name"]}
        return {}
    director = re.fullmatch(r"director\.([0-9]+)\.nrc", slot)
    if director:
        people = obj(data.get("directorInfo")).get("directors") or []
        index = int(director[1])
        person = obj(people[index]) if isinstance(people, list) and index < len(people) else {}
        return {key: person[key] for key in ("name", "nrc") if key in person}
    if slot in ("orderOrInvoice", "passportPhoto") or slot.startswith("director."):
        return {}
    company = obj(data.get("businessInfo"))
    return {**({"companyName": company["companyName"]} if "companyName" in company else {}), "holderIsCompany": True, **({"tpin": company["tpin"]} if slot in TPIN_SLOTS and "tpin" in company else {})}


def figure(application, documents, manual_key, doc_type, field):
    entered = obj(obj(obj(application.get("checks")).get("figures")).get(manual_key)).get("value")
    if entered is not None:
        return parse_amount(entered)
    document = next((entry for entry in documents if entry.get("docType") == doc_type), {})
    return parse_amount(obj(obj(document.get("aiAnalysis")).get("extracted")).get(field))


def compute_facts(application, documents, extras=None, *, now=None, catalog=None):
    """`catalog` values pledges that weren't stamped with their terms at submission (a draft's); None is the built-in one."""
    extras, data = obj(extras), obj(application.get("data"))
    form = application.get("loanType")
    personal = form == "personal"
    terms = application.get("terms")
    monthly = round2(summarize_terms(terms)["instalment"] * FREQUENCIES.get(terms.get("frequency"), 12) / 12) if js_truthy(terms) else application.get("monthlyInstalment")
    facts = {key: application[key] for key in ("amount", "tenure") if key in application}
    if "monthlyInstalment" in application or js_truthy(terms):
        facts["monthly_instalment"] = monthly
    birth = obj(data.get("personalInfo" if personal else "directorInfo")).get("birthDate" if personal else "applicantBirthDate")
    facts["applicant_age"] = whole_years_since(birth, now)
    facts["average_monthly_credits"] = figure(application, documents, "averageMonthlyCredits", "bankStatements", "averageMonthlyCredits")
    facts["instalment_to_credits"] = ratio(monthly, facts["average_monthly_credits"])
    if personal:
        facts["age_at_maturity"] = None if facts["applicant_age"] is None else float(fixed(facts["applicant_age"] + js_to_number(application.get("tenure")) / 12, 1))
        facts["net_monthly_pay"] = figure(application, documents, "netPay", "payslips", "netPay")
        facts["debt_to_income"] = ratio(monthly, facts["net_monthly_pay"])
    else:
        facts["business_age_months"] = months_since(obj(data.get("businessInfo")).get("establishedDate"), now)
        facts["annual_turnover"] = figure(application, documents, "annualTurnover", "latestTaxComplianceReturn", "turnover")
        facts["loan_to_turnover"] = ratio(application.get("amount"), facts["annual_turnover"])
        facts["order_value"] = figure(application, documents, "orderValue", "orderOrInvoice", "amount")
        facts["loan_to_order"] = ratio(application.get("amount"), facts["order_value"])
        directors = obj(data.get("directorInfo")).get("directors")
        facts["directors_count"] = len(directors) if isinstance(directors, (str, list)) else None
    stated = js_to_number(obj(data.get("eligibility")).get("income"))
    facts["stated_income"] = stated if stated > 0 else None
    facts["income_vs_stated"] = ratio(facts["net_monthly_pay" if personal else "average_monthly_credits"], facts["stated_income"])
    pledged = collateral_items(data)
    facts["collateral_value"] = collateral_value(pledged) if pledged else None
    facts["collateral_cover"] = ratio(facts["collateral_value"], application.get("amount"))
    appraised = appraised_items(data, application.get("valuations"))
    facts["collateral_lending_value"] = collateral_lending_value(appraised, catalog) if pledged else None
    facts["collateral_unvalued"] = sum(not item["valued"] for item in appraised) if pledged else None
    facts["collateral_lending_cover"] = ratio(facts["collateral_lending_value"], application.get("amount"))
    analysed = [document for document in documents if js_truthy(document.get("aiAnalysis"))]
    facts["documents_wrong_type"] = sum(document["aiAnalysis"].get("matchesExpectedType") is False for document in analysed)
    facts["documents_illegible"] = sum(document["aiAnalysis"].get("legibility") in ("illegible", "partly_legible") for document in analysed)
    facts["documents_outdated"] = sum(any(issue.get("code") in ("expired", "outdated") for issue in document["aiAnalysis"].get("issues") or []) for document in analysed)
    facts["documents_unchecked"] = sum(document.get("docType") not in ("passportPhoto", "directorPassportPhoto") and not js_truthy(document.get("aiAnalysis")) for document in documents)
    facts["identity_mismatches"] = sum(len(find_form_mismatches(document["aiAnalysis"], expected_for(form, data, document.get("slot", "")))) for document in analysed)
    facts["authenticity_concerns"] = sum(len(document["aiAnalysis"].get("authenticityConcerns") or []) for document in analysed)
    facts.update({"location_provided": len(extras.get("locations") or []) > 0, "location_distance_km": extras.get("locationDistanceKm"), "address_found": extras.get("addressFound"), "crb_score": extras.get("crbScore")})
    kyc = obj(application.get("kyc"))
    facts["kyc_confirmed_on_record"] = kyc.get("contact") in ("record", "agent") if js_truthy(kyc.get("found")) else None
    flags = application.get("identityFlags")
    facts["id_contact_mismatch"] = bool(flags) if isinstance(flags, list) else None
    return facts
