"""Verified-contact prefill, with every attachment removed."""
import datetime as dt
import functools
import logging
import math
import re

from core.contract import documented
from core.http import fail
from core.kv import kv
from core.security._js import js_string, js_truthy
from core.settings_store import get_setting
from staff.db import fetch_one
from .draft_public import resolve_token_auth
from .lms import get_lms
from .products import obj

log = logging.getLogger(__name__)
PERSONAL = {"firstName": "first_name", "middleName": "middle_name", "surname": "last_name", "phone": "phone", "email": "email", "nrc": "national_registration_card", "gender": "gender", "maritalStatus": "marital_status", "birthDate": "birth_date"}
EMPLOYMENT = {"residentialAddress": "residential_address", "occupation": "occupation", "employerName": "employer_name", "nationality": "nationality", "principalObjectiveOfLoan": "loan_purpose", "nextOfKinName": "next_of_kin_name", "nextOfKinPhone": "next_of_kin_phone", "nextOfKinEmail": "next_of_kin_email", "nextOfKinRelationship": "next_of_kin_relationship"}
BUSINESS = {"companyName": "company_name", "businessType": "type_of_business", "establishedDate": "established_date", "natureOfBusiness": "nature_of_business", "registeredOffice": "registered_office", "collateralPledged": "collateral_pledged", "purposeOfLoan": "purpose_of_loan"}
DIRECTOR = {"applicantFirstName": "applicant_first_name", "applicantMiddleName": "applicant_middle_name", "applicantLastName": "applicant_last_name", "applicantPhone": "applicant_phone", "applicantEmail": "applicant_email", "applicantNrc": "applicant_national_registration_card", "applicantGender": "applicant_gender", "applicantMaritalStatus": "applicant_marital_status", "applicantBirthDate": "applicant_birth_date", "applicantAddress": "applicant_address", "applicantPosition": "applicant_position", "applicantNationality": "applicant_nationality", "nextOfKinRelationship": "next_of_kin_relationship"}


def form_phone(value):
    digits = re.sub(r"[^0-9]", "", js_string(value if js_truthy(value) else ""))
    return digits[3:] if digits.startswith("260") else digits[1:] if digits.startswith("0") else digits


def map_to_form(application, loan_type):
    def blank(mapping):
        return {key: "" for key in mapping}
    personal = {"personalInfo": blank(PERSONAL), "employmentInfo": blank(EMPLOYMENT), "documents": {key: None for key in ("payslips", "bankStatements", "nrcCopy", "passportPhoto", "tpin")}}
    director_blank = {key: "" for key in ("name", "phone", "email", "nrc")}
    business = {"businessInfo": blank(BUSINESS), "directorInfo": {"directors": [director_blank], **blank(DIRECTOR)},
                "documents": {"form2": None, "latestTaxComplianceReturn": None, "orderOrInvoice": None, "directorUploads": [{"nrc": None, "passportPhoto": None}], **{key: None for key in ("pacraCertificate", "taxClearance", "bankStatements", "passportPhoto", "boardResolution")}}}
    def values(mapping):
        return {key: form_phone(application.get(source)) if key in ("phone", "nextOfKinPhone", "applicantPhone") else application[source] if application.get(source) is not None else "" for key, source in mapping.items()}
    if loan_type == "personal":
        personal["personalInfo"], personal["employmentInfo"] = values(PERSONAL), values(EMPLOYMENT)
    else:
        business["businessInfo"], business["directorInfo"] = values(BUSINESS), values(DIRECTOR)
        directors = [{"name": row.get("director_name") if row.get("director_name") is not None else "", "phone": form_phone(row.get("director_phone")), "email": row.get("director_email") if row.get("director_email") is not None else "", "nrc": row.get("national_registration_card") if row.get("national_registration_card") is not None else ""} for row in application.get("directors") or []]
        business["directorInfo"]["directors"] = directors or [director_blank]
        business["documents"]["directorUploads"] = [{"nrc": None, "passportPhoto": None} for _ in directors or [director_blank]]
    return {"loanData": {"amount": 4000, "tenure": 6}, "personalData": personal, "businessData": business}


def select_latest(applications, loan_type):
    kind = "Personal Loan" if loan_type == "personal" else "Business Loan"
    def timestamp(row):
        raw = row.get("modified") or row.get("creation") or row.get("application_date") or 0
        if isinstance(raw, (int, float)):
            return raw
        try:
            value = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return value.replace(tzinfo=value.tzinfo or dt.timezone.utc).timestamp() * 1000
        except (ValueError, AttributeError):
            return math.nan
    def compare(left, right):
        difference = timestamp(right) - timestamp(left)
        return 0 if math.isnan(difference) else (difference > 0) - (difference < 0)
    rows = sorted((row for row in applications or [] if row.get("application_type") == kind), key=functools.cmp_to_key(compare))
    return rows[0] if rows else None


def strip_attachments(value):
    if isinstance(value, list):
        return [strip_attachments(child) for child in value]
    if isinstance(value, dict):
        return None if "__draftFile__" in value else {key: strip_attachments(child) for key, child in value.items()}
    return value


@documented("GET", "/api/v1/prefill")
def prefill(request):
    kind = request.search_params.get("type")
    if kind not in ("personal", "business"):
        fail(400, "Choose a loan type.", "invalid_input")
    auth = resolve_token_auth(request)
    if not auth:
        fail(401, "Confirm it’s you first.", "invalid_token")
    if get_setting("customerOptions").get("prefillFromLastLoan") is False:
        return {"formState": None}
    verified = obj(kv.get(f"draft:{auth['email']}")).get("verified")
    if not verified:
        return {"formState": None}
    if verified["channel"] == "email":
        contact_sql, contact = "applicant_email=%s", verified["value"]
    else:
        contact_sql, contact = "right(regexp_replace(coalesce(applicant_phone,''),'[^0-9]','','g'),9)=%s", re.sub(r"[^0-9]", "", js_string(verified["value"]))[-9:]
    latest = fetch_one(f'SELECT data,reference,submitted_at AS "submittedAt" FROM applications WHERE ({contact_sql}) AND loan_type=%s ORDER BY submitted_at DESC LIMIT 1', [contact, kind])
    if latest:
        blank, data = map_to_form({}, kind), strip_attachments(latest["data"])
        return {"formState": {"loanData": {"amount": 4000, "tenure": 6}, "personalData": data if kind == "personal" else blank["personalData"], "businessData": data if kind == "business" else blank["businessData"]}, "from": {"reference": latest["reference"], "submittedAt": latest["submittedAt"]}}
    lms = get_lms() if verified["channel"] == "email" else None
    if not lms:
        return {"formState": None}
    try:
        found = select_latest(lms.list_by_email(verified["value"]), kind)
        return {"formState": map_to_form(found, kind) if found else None, "from": {"reference": None, "submittedAt": None} if found else None}
    except Exception:
        log.warning("[prefill] LMS lookup failed")
        return {"formState": None}


ROUTES = [("GET", "/prefill", prefill)]
