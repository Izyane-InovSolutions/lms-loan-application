"""Conditional applicant questions and documents (src/config/applicantRules.js)."""
import re

from core.security._js import js_string, js_trim, js_truthy
from .products import obj

EMPLOYERS = {"Employed": "employer", "Civil servant": "employer", "Self-employed": "business", "Business owner": "business", "Retired": None, "Unemployed": None, "Student": None}
STRUCTURES = {"Sole Proprietorship": {"one": "Owner", "many": "Owners", "max": 1}, "Partnership": {"one": "Partner", "many": "Partners", "max": 3}}
DIRECTORS = {"one": "Director", "many": "Directors", "max": 3}
PASSPORT_DOCUMENT = {"slot": "passportCopy", "label": "Passport copy", "docType": "passport", "description": "The page with your photo and details."}
CRB_NOT_APPLICABLE = "The applicant gave a passport, not an NRC: the credit bureau only checks NRC holders."


def employer_question(occupation):
    return EMPLOYERS.get(occupation, "employer") if isinstance(occupation, str) else "employer"


def employer_field(occupation):
    question = employer_question(occupation)
    return {"label": "Employer name", "hint": "The organisation that pays your salary."} if question == "employer" else {"label": "Business name", "hint": "The name your business trades under."} if question == "business" else None


def is_salaried(data):
    return employer_question(obj(obj(data).get("employmentInfo")).get("occupation")) == "employer"


def is_incorporated(business_type):
    return business_type not in STRUCTURES if isinstance(business_type, str) else True


def business_people(business_type):
    return dict(STRUCTURES.get(business_type, DIRECTORS)) if isinstance(business_type, str) else dict(DIRECTORS)


def document_applies(slot, form, data):
    if slot == "payslips" and form == "personal":
        return is_salaried(data)
    if slot in ("form2", "boardResolution") and form == "business":
        return is_incorporated(obj(obj(data).get("businessInfo")).get("businessType"))
    return True


def document_skip_reason(slot, form):
    if slot == "payslips" and form == "personal":
        return "Not needed: you told us you aren’t paid a salary."
    if form == "business" and slot in ("form2", "boardResolution"):
        return "Not needed for a sole proprietorship or partnership."
    return ""


def is_zambian(nationality):
    return not js_truthy(nationality) or nationality == "Zambia"


def id_field(nationality, prefix=""):
    zambian = is_zambian(nationality)
    return {"key": prefix + ("Nrc" if zambian else "PassportNumber") if js_truthy(prefix) else "nrc" if zambian else "passportNumber", "label": "NRC" if zambian else "Passport number", "kind": "nrc" if zambian else "passport"}


def is_valid_passport_number(value):
    return bool(re.fullmatch(r"[A-Za-z0-9]{6,12}", re.sub(r"\s", "", js_string(value if js_truthy(value) else ""))))


def nationality_of(form, data):
    return obj(obj(data).get("employmentInfo")).get("nationality") if form == "personal" else obj(obj(data).get("directorInfo")).get("applicantNationality")


def crb_applies(form, data):
    return is_zambian(nationality_of(form, data))


def present_documents(product, data):
    result = []
    for document in product["documents"]:
        if document["slot"] == "nrcCopy" and not is_zambian(nationality_of(product["form"], data)):
            result.append({**PASSPORT_DOCUMENT, "required": document.get("required"), "skipped": ""})
        else:
            result.append({**document, "skipped": "" if document_applies(document["slot"], product["form"], data) else document_skip_reason(document["slot"], product["form"])})
    return result


def positions_for(business_type):
    return ["Owner", "Manager", "Other"] if business_type == "Sole Proprietorship" else ["Partner", "Manager", "Other"] if business_type == "Partnership" else ["Director", "Manager", "Other"]


def position_label(director_info):
    info = obj(director_info)
    return js_trim(js_string(info.get("applicantPositionOther") or "")) or "Other" if info.get("applicantPosition") == "Other" else info.get("applicantPosition") or ""
