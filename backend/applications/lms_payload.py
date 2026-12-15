"""Frappe field mapping (src/domain/loanPayloadMapper.js and lms/sync.js)."""
import datetime as dt
import math
import re
from zoneinfo import ZoneInfo

from core.json import OMIT
from core.security._js import js_string, js_trim, js_truthy
from staff.db import now
from staff.views.users import js_to_number
from .applicant_rules import position_label
from .collateral import appraised_items, describe_collateral, item_label, lending_value, pledge_terms, type_label
from .guarantors import guarantors_of
from .products import obj
from .terms import charge_amount, schedule_for, summarize_terms

PERSONAL_LABELS = {"payslips": "Salary Slip", "bankStatements": "Bank Statement", "nrcCopy": "NRC Copy", "passportPhoto": "Passport Photo", "tpin": "TPIN Certificate"}
BUSINESS_LABELS = {"pacraCertificate": "PACRA Certificate", "form2": "Form 2", "latestTaxComplianceReturn": "Latest Tax Compliance Return", "orderOrInvoice": "Order/Invoice", "taxClearance": "Tax Clearance Certificate", "bankStatements": "Bank Statements", "passportPhoto": "Passport Photo", "boardResolution": "Board Resolution"}


def lusaka_date():
    return now().astimezone(ZoneInfo("Africa/Lusaka")).date().isoformat()


def phone(value):
    if value is OMIT:
        return OMIT
    return "+260" + js_string(value) if js_truthy(value) else value


def build_payload(application, file_urls):
    data, personal = obj(application.get("data")), application["loanType"] == "personal"
    first = obj(data.get("personalInfo" if personal else "businessInfo"))
    second = obj(data.get("employmentInfo" if personal else "directorInfo"))
    def mapped(source, pairs):
        return {target: source.get(key, OMIT) for target, key in pairs.items()}
    payload = {"application_type": "Personal Loan" if personal else "Business Loan", "application_date": lusaka_date(),
               "amount": application.get("approvedAmount") if application.get("approvedAmount") is not None else application.get("amount", OMIT),
               "total_amount": application.get("totalRepayable", OMIT), "tenure": js_string(application.get("approvedTenure") if application.get("approvedTenure") is not None else application.get("tenure", OMIT))}
    if personal:
        payload.update(mapped(first, {"gender": "gender", "marital_status": "maritalStatus", "first_name": "firstName", "last_name": "surname", "email": "email", "national_registration_card": "nrc", "birth_date": "birthDate"}))
        payload.update(mapped(second, {"nationality": "nationality", "residential_address": "residentialAddress", "occupation": "occupation", "employer_name": "employerName", "next_of_kin_relationship": "nextOfKinRelationship", "next_of_kin_name": "nextOfKinName", "next_of_kin_email": "nextOfKinEmail", "loan_purpose": "principalObjectiveOfLoan"}))
        payload.update({"phone": phone(first.get("phone", OMIT)), "next_of_kin_phone": phone(second.get("nextOfKinPhone", OMIT)), "documents": [{"document_for": "Personal", "document_name": label, "file": file_urls[key]} for key, label in PERSONAL_LABELS.items() if js_truthy(file_urls.get(key))]})
        if js_truthy(first.get("passportNumber")) and not js_truthy(first.get("nrc")):
            payload["passport_number"] = first["passportNumber"]
    else:
        payload.update(mapped(first, {"company_name": "companyName", "type_of_business": "businessType", "established_date": "establishedDate", "nature_of_business": "natureOfBusiness", "registered_office": "registeredOffice", "collateral_pledged": "collateralPledged", "purpose_of_loan": "purposeOfLoan"}))
        payload.update(mapped(second, {"gender": "applicantGender", "marital_status": "applicantMaritalStatus", "nationality": "applicantNationality", "applicant_gender": "applicantGender", "applicant_marital_status": "applicantMaritalStatus", "applicant_nationality": "applicantNationality", "applicant_first_name": "applicantFirstName", "applicant_last_name": "applicantLastName", "applicant_national_registration_card": "applicantNrc", "applicant_email": "applicantEmail", "applicant_birth_date": "applicantBirthDate", "applicant_address": "applicantAddress", "applicant_middle_name": "applicantMiddleName"}))
        payload.update({"applicant_position": position_label(second), "applicant_phone": phone(second.get("applicantPhone", OMIT)),
            "directors": [{"director_name": row.get("name", OMIT), "director_phone": phone(row.get("phone", OMIT)), "director_email": row.get("email", OMIT), "national_registration_card": row.get("nrc", OMIT)} for row in second.get("directors") or []]})
        if js_truthy(second.get("applicantPassportNumber")) and not js_truthy(second.get("applicantNrc")):
            payload["applicant_passport_number"] = second["applicantPassportNumber"]
        documents = [{"document_for": "Applicant", "document_name": label, "file": file_urls[key]} for key, label in BUSINESS_LABELS.items() if js_truthy(file_urls.get(key))]
        directors = sorted({int(match[1]) for key in file_urls if (match := re.fullmatch(r"director\.([0-9]+)\.(nrc|passportPhoto)", key))})
        for index in directors:
            for slot, label in (("nrc", "NRC"), ("passportPhoto", "Passport Photo")):
                if js_truthy(file_urls.get(f"director.{index}.{slot}")):
                    documents.append({"document_for": "Director", "document_name": f"Director {index + 1} {label}", "file": file_urls[f"director.{index}.{slot}"]})
        payload["business_documents"] = documents
    terms = application.get("terms")
    if js_truthy(terms):
        summary = summarize_terms(terms)
        payload.update({"approvedAmount": terms["amount"], "interestRatePercentPerYear": terms["annualRate"], "interestType": terms.get("interestType", OMIT), "calculationMethod": terms["calculation"], "repaymentFrequency": terms["frequency"], "effectiveDate": terms["effectiveDate"],
            "charges": [{"name": charge.get("name", OMIT), "amount": charge_amount(charge, terms["amount"])} for charge in terms.get("charges") or []], "netDisbursed": summary["netDisbursed"], "scheduleBasis": "payout_date" if terms.get("paidOutOn") else "effective_date",
            "schedule": [{"number": row["number"], "dueDate": row["due"], **{key: row[key] for key in ("instalment", "principal", "interest", "balance")}} for row in schedule_for(terms, terms.get("paidOutOn") or terms["effectiveDate"])]})
    return payload


def security_lists(application, catalog):
    collateral = []
    for index, item in enumerate(appraised_items(application.get("data"), application.get("valuations"))):
        valuation = obj(obj(application.get("valuations")).get(str(index)))
        terms = pledge_terms(item, catalog)
        collateral.append({"collateral_code": item.get("code") or "", "collateral_type": type_label(item.get("type"), catalog), "collateral_name": item_label(item, catalog), "description": js_trim(js_string(item.get("description") or "")),
            "stated_value": js_to_number(item.get("statedValue")) or 0, "market_value": js_to_number(valuation.get("marketValue")) or None, "forced_sale_value": js_to_number(valuation.get("forcedSaleValue")) or None,
            "valuer": valuation.get("valuer") or "", "valued_on": valuation.get("valuedOn") or None, "inspected_on": valuation.get("inspectedOn") or None,
            "haircut_percent": math.floor(terms["haircut"] * 10000 + .5) / 100, "loan_to_value_percent": math.floor(terms["ltv"] * 10000 + .5) / 100, "lending_value": lending_value(item, catalog)})
    return {"collateral_items": collateral, "guarantors": [{"full_name": person.get("name", OMIT), "nrc": person.get("nrc", OMIT), "phone": person.get("phone", OMIT), "email": person.get("email") or "", "relationship": person.get("relationship", OMIT), "address": person.get("address", OMIT)} for person in guarantors_of(application.get("data"))]}


def add_product_extras(payload, application, documents, file_urls, catalog, *, send_security=False):
    personal = application["loanType"] == "personal"
    for document in documents:
        if re.match(r"^(custom|collateral)\.", document["slot"]) and js_truthy(file_urls.get(document["slot"])):
            payload["documents" if personal else "business_documents"].append({"document_for": "Personal" if personal else "Applicant", "document_name": document["label"], "file": file_urls[document["slot"]]})
    collateral = describe_collateral(application.get("data"), catalog)
    if collateral:
        payload["collateral_pledged"] = collateral
    if send_security:
        payload.update(security_lists(application, catalog))
    return payload
