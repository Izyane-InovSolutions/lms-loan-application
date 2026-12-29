"""Application reviews and non-identifying model inputs (api/_lib/ai/prescreen.js)."""
import datetime as dt
import math
from staff.db import now

from core.security._js import iso_string, js_string, js_truthy
from staff.views.users import js_to_number
from applications.applicant_rules import position_label
from applications.collateral import collateral_items, lending_value
from applications.eligibility import price_loan
from applications.facts import parse_amount, ratio
from applications.products import defaults, obj
from .content import clip, pretty_json, vocabulary
from .engine import generate_json


def pick_applicant(form, data):
    data = obj(data)
    if form == "personal":
        employment = obj(data.get("employmentInfo"))
        return {"occupation": clip(employment.get("occupation")), "employerName": clip(employment.get("employerName")), "loanPurpose": clip(employment.get("principalObjectiveOfLoan"))}
    business, director = obj(data.get("businessInfo")), obj(data.get("directorInfo"))
    return {**{key: clip(business.get(key)) for key in ("companyName", "businessType", "establishedDate", "natureOfBusiness", "collateralPledged")}, "loanPurpose": clip(business.get("purposeOfLoan")), "applicantPosition": clip(position_label(director)), "numberOfDirectors": len(director["directors"]) if isinstance(director.get("directors"), list) else 0}


def reviewable(documents):
    return [doc for doc in documents if obj(doc).get("docType") in vocabulary()["documents"]][:20] if isinstance(documents, list) else []


def pick_documents(documents):
    result = []
    for index, doc in enumerate(reviewable(documents)):
        analysis, kind = doc.get("analysis"), doc["docType"]
        picked = None
        if js_truthy(analysis):
            picked = {"detectedType": clip(analysis.get("detectedType")), "matchesExpectedType": js_truthy(analysis.get("matchesExpectedType")), "legibility": clip(analysis.get("legibility")),
                      "extracted": {key: clip(value) for key, value in obj(analysis.get("extracted")).items() if key in vocabulary()["documents"][kind]["fields"] and key not in ("holderName", "nrcNumber", "dateOfBirth", "tpinNumber")},
                      "issues": [clip(obj(issue).get("message")) for issue in (analysis.get("issues") or [])[:10]], "authenticityConcerns": [clip(entry) for entry in (analysis.get("authenticityConcerns") or [])[:10]]}
        result.append({"ref": f"D{index + 1}", "docType": kind, "slot": clip(doc.get("slot")), "required": js_truthy(doc.get("required")), "attached": js_truthy(doc.get("attached")), "analysis": picked, "formMismatches": [clip(entry) for entry in (doc.get("formMismatches") or [])[:5]]})
    return result


def compute_metrics(form, loan, documents):
    loan = obj(loan)
    def number(key, fallback):
        value = js_to_number(loan.get(key))
        return value if js_truthy(value) else fallback
    amount, tenure = number("amount", 0), number("tenure", 0)
    price = price_loan(amount, tenure, loan.get("pricing", defaults()["pricing"]["personal"]))
    monthly = number("monthlyInstalment", price["monthly"])
    def extracted(kind, field):
        document = next((doc for doc in documents if doc.get("docType") == kind), {})
        return parse_amount(obj(obj(document.get("analysis")).get("extracted")).get(field))
    credits = extracted("bankStatements", "averageMonthlyCredits")
    metrics = {"amount": amount, "tenureMonths": tenure, "monthlyRepayment": monthly, "totalRepayable": number("totalRepayable", price["total"]), "averageMonthlyCredits": credits, "repaymentToAverageMonthlyCredits": ratio(monthly, credits)}
    if form == "personal":
        pay = extracted("payslips", "netPay")
        return {**metrics, "netPay": pay, "repaymentToNetPay": ratio(monthly, pay)}
    order = extracted("orderOrInvoice", "amount")
    return {**metrics, "declaredTurnover": extracted("latestTaxComplianceReturn", "turnover"), "orderOrInvoiceAmount": order, "loanToOrderAmount": ratio(amount, order)}


def prescreen_application(*, loan_type, applicant, loan, documents, rule_results=None):
    picked, sent = pick_documents(documents), reviewable(documents)
    metrics = compute_metrics(loan_type, loan, picked)
    collateral = []
    for item in collateral_items(applicant)[:5]:
        value = js_to_number(item.get("value"))
        collateral.append({"type": clip(item.get("name") or item.get("type")), "statedValue": value if js_truthy(value) else None, "lendingValue": lending_value(item) if "haircut" in item else None})
    input = {"product": "Personal loan" if loan_type == "personal" else "Business loan", "applicant": pick_applicant(loan_type, applicant), "collateral": collateral, "metrics": metrics, "documents": picked,
             "policyChecks": [{"concern": clip(result.get("message")), **{key: result[key] for key in ("outcome", "state") if key in result}} for result in (rule_results or [])[:30]]}
    answer = generate_json(system=vocabulary()["prescreenSystem"], text=f"Today's date: {now().date().isoformat()}.\n\nApplication:\n{pretty_json(input)}", schema=vocabulary()["prescreenSchema"], schema_name="loan_prescreen")
    result = answer["result"]
    score = js_to_number(result["score"]) if "score" in result else math.nan
    findings = []
    for index, doc in enumerate(picked):
        analysis = obj(doc.get("analysis"))
        findings.append({"ref": doc["ref"], "documentId": sent[index].get("id"), "docType": doc["docType"], "slot": doc["slot"], "attached": doc["attached"],
                         **{key: analysis.get(key) for key in ("detectedType", "matchesExpectedType", "legibility")}, "issues": analysis.get("issues") or [], "authenticityConcerns": analysis.get("authenticityConcerns") or [], "formMismatches": doc["formMismatches"]})
    return {**{key: result[key] for key in ("recommendation", "riskLevel") if key in result}, "score": min(100, max(0, math.floor(score + .5))) if math.isfinite(score) else None, "summary": js_string(result.get("summary") or ""),
            "flags": [{**flag, "documents": [ref for ref in flag["documents"] if any(doc["ref"] == ref for doc in picked)] if isinstance(flag.get("documents"), list) else []} for flag in result["flags"]] if isinstance(result.get("flags"), list) else [],
            "missingInformation": result["missingInformation"] if isinstance(result.get("missingInformation"), list) else [], "applicantGuidance": result["applicantGuidance"][:6] if isinstance(result.get("applicantGuidance"), list) else [],
            "metrics": metrics, "documentFindings": findings, "provider": answer["provider"], "model": answer["model"], "generatedAt": iso_string(now())}
