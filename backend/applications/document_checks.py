"""Deterministic document/form comparisons (src/domain/documentChecks.js)."""
import re

from core.security._js import js_string, js_truthy
from .products import obj


def string(value):
    return js_string(value if js_truthy(value) else "")


def digits(value):
    return re.sub(r"[^0-9]", "", string(value))


def name_tokens(value):
    return [token for token in re.sub(r"[^a-z\s]", " ", string(value).lower()).split() if len(token) > 1]


def names_match(left, right):
    left, right = set(name_tokens(left)), name_tokens(right)
    return not left or not right or sum(token in left for token in right) >= min(2, len(left), len(right))


def company_key(value):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(limited|ltd|plc|company|co|incorporated|inc|enterprises?)\b", " ", string(value).lower()))


def companies_match(left, right):
    left, right = company_key(left), company_key(right)
    return not left or not right or left in right or right in left


def find_form_mismatches(analysis, expected=None):
    extracted, expected, mismatches = obj(obj(analysis).get("extracted")), obj(expected), []
    if js_truthy(expected.get("nrc")) and js_truthy(extracted.get("nrcNumber")) and digits(expected["nrc"]) != digits(extracted["nrcNumber"]):
        mismatches.append(f"The NRC number on this document ({js_string(extracted['nrcNumber'])}) doesn't match the one you entered ({js_string(expected['nrc'])}).")
    def compact(value):
        return re.sub(r"[^a-zA-Z0-9]", "", string(value)).upper()
    if js_truthy(expected.get("passport")) and js_truthy(extracted.get("passportNumber")) and compact(expected["passport"]) != compact(extracted["passportNumber"]):
        mismatches.append(f"The passport number on this document ({js_string(extracted['passportNumber'])}) doesn't match the one you entered ({js_string(expected['passport'])}).")
    if js_truthy(expected.get("tpin")) and js_truthy(extracted.get("tpinNumber")) and digits(expected["tpin"]) != digits(extracted["tpinNumber"]):
        mismatches.append(f"The TPIN on this document ({js_string(extracted['tpinNumber'])}) doesn't match the one you entered ({js_string(expected['tpin'])}).")
    if js_truthy(expected.get("name")) and js_truthy(extracted.get("holderName")) and not names_match(expected["name"], extracted["holderName"]):
        mismatches.append(f"This document is in the name of {js_string(extracted['holderName'])}, but you entered {js_string(expected['name'])}.")
    if js_truthy(expected.get("companyName")):
        company = extracted.get("companyName") or (extracted.get("holderName") if js_truthy(expected.get("holderIsCompany")) else "")
        if js_truthy(company) and not companies_match(expected["companyName"], company):
            mismatches.append(f"This document is for {js_string(company)}, but the company name you entered is {js_string(expected['companyName'])}.")
    return mismatches


def document_notes(analysis, expected=None):
    if not js_truthy(analysis):
        return []
    notes = [issue.get("message") for issue in analysis["issues"]]
    if not js_truthy(analysis.get("matchesExpectedType")) and not any(issue.get("code") == "wrong_document" for issue in analysis["issues"]):
        notes.insert(0, f"This looks like a {js_string(analysis['detectedType'])}, not the document requested here." if js_truthy(analysis.get("detectedType")) else "This doesn't look like the document requested here.")
    return notes + find_form_mismatches(analysis, expected)
