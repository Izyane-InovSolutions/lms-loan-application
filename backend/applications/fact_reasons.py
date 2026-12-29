"""Why facts are unknown and where figures came from (api/_lib/prescreen/reasons.js)."""
from core.security._js import js_string, js_truthy
from .applicant_rules import CRB_NOT_APPLICABLE, crb_applies, is_salaried
from .facts import parse_date
from .policy import unknown
from .products import obj

FROM_DOCUMENT = {
    "net_monthly_pay": {"docType": "payslips", "field": "netPay", "manual": "netPay", "document": "payslip", "figure": "net (take-home) pay"},
    "average_monthly_credits": {"docType": "bankStatements", "field": "averageMonthlyCredits", "manual": "averageMonthlyCredits", "document": "bank statement", "figure": "average monthly money paid in"},
    "annual_turnover": {"docType": "latestTaxComplianceReturn", "field": "turnover", "manual": "annualTurnover", "document": "tax return", "figure": "turnover"},
    "order_value": {"docType": "orderOrInvoice", "field": "amount", "manual": "orderValue", "document": "order or invoice", "figure": "order value", "optional": True},
}
RATIOS = {
    "debt_to_income": {"needs": "net_monthly_pay", "what": "The instalment can’t be compared with take-home pay"},
    "instalment_to_credits": {"needs": "average_monthly_credits", "what": "The instalment can’t be compared with money paid into the account"},
    "loan_to_turnover": {"needs": "annual_turnover", "what": "The loan can’t be compared with turnover"},
    "loan_to_order": {"needs": "order_value", "what": "The loan can’t be compared with the order it finances"},
}
MANUAL_FIGURES = {"personal": {"netPay": "net_monthly_pay", "averageMonthlyCredits": "average_monthly_credits"}, "business": {"averageMonthlyCredits": "average_monthly_credits", "annualTurnover": "annual_turnover", "orderValue": "order_value"}}


def lower_first(text):
    return text[:1].lower() + text[1:]


def reason(why, fix="", action=None):
    return {"why": why, "fix": fix, "action": action}


def reason_text(detail):
    return f"{detail['why']} {detail['fix']}" if detail.get("fix") else detail["why"]


def document_reason(spec, documents, *, ai_on, submitted_at, application):
    uploads = [document for document in documents if document.get("docType") == spec["docType"]]
    fix = f"Enter the {spec['figure']} under “Figures from documents”."
    if not uploads and spec["docType"] == "payslips" and not is_salaried(application.get("data")):
        occupation = obj(obj(application.get("data")).get("employmentInfo")).get("occupation") or "not employed"
        return reason(f"The applicant isn’t paid a salary ({occupation.lower()}), so there are no payslips.", f"Use the bank statements, or {lower_first(fix)}", "enter_figure")
    if not uploads:
        return reason(f"No {spec['document']} was uploaded" + (" (it’s optional)." if spec.get("optional") else "."), f"Ask the applicant for one, or {lower_first(fix)}", "ask_applicant")
    read = next((document for document in uploads if js_truthy(document.get("aiAnalysis"))), None)
    if read is None:
        if not ai_on:
            return reason(f"The {spec['document']} wasn’t read: AI document checks are switched off or no AI model is connected (Settings → AI document checks).", fix, "enter_figure")
        def after(document):
            created, submitted = parse_date(document.get("createdAt")), parse_date(submitted_at)
            if not created or not submitted:
                return False
            import datetime as dt
            created = created.replace(tzinfo=dt.timezone.utc) if created.tzinfo is None else created
            submitted = submitted.replace(tzinfo=dt.timezone.utc) if submitted.tzinfo is None else submitted
            return (created - submitted).total_seconds() > 60
        if all(after(document) for document in uploads):
            return reason(f"The {spec['document']} was added after submission and couldn’t be read automatically.", fix, "enter_figure")
        return reason(f"The AI didn’t finish reading the {spec['document']} before the application was submitted, or couldn’t reach the AI service.", fix, "enter_figure")
    analysis = read["aiAnalysis"]
    if analysis.get("matchesExpectedType") is False:
        detected = analysis.get("detectedType")
        article = "an" if js_string(detected)[:1].lower() in "aeiou" else "a"
        return reason(f"The file uploaded as the {spec['document']} doesn’t look like one" + (f" (it looks like {article} {detected})" if detected else "") + ".", f"Ask the applicant for the right document, or {lower_first(fix)}", "ask_applicant")
    if analysis.get("legibility") == "illegible":
        return reason(f"The {spec['document']} is too hard to read for the {spec['figure']} to be found.", f"Ask for a clearer copy, or {lower_first(fix)}", "ask_applicant")
    return reason(f"The AI read the {spec['document']} but couldn’t find the {spec['figure']} on it.", fix, "enter_figure")


def fact_reason_details(application, documents, facts, context=None):
    context, reasons = obj(context), {}
    def missing(fact):
        return unknown(facts.get(fact))
    for fact, spec in FROM_DOCUMENT.items():
        if missing(fact):
            reasons[fact] = document_reason(spec, documents, ai_on=js_truthy(context.get("aiOn")), submitted_at=application.get("submittedAt"), application=application)
    for fact, spec in RATIOS.items():
        if missing(fact):
            under = reasons.get(spec["needs"])
            reasons[fact] = reason(f"{spec['what']}: {lower_first(under['why'])}", under["fix"], under["action"]) if under else reason(spec["what"] + ".")
    birth = "the applicant" if application.get("loanType") == "personal" else "the applying director"
    ask = "Ask the applicant to correct it."
    if missing("applicant_age"):
        reasons["applicant_age"] = reason(f"There’s no valid date of birth for {birth} on the application.", ask, "ask_applicant")
    if missing("age_at_maturity"):
        reasons["age_at_maturity"] = reason(f"There’s no valid date of birth for {birth}, so their age when the loan ends can’t be worked out.", ask, "ask_applicant")
    if missing("business_age_months"):
        reasons["business_age_months"] = reason("There’s no valid date the business was established on the application.", ask, "ask_applicant")
    if missing("directors_count"):
        reasons["directors_count"] = reason("No directors are listed on the application.", ask, "ask_applicant")
    distance = obj(context.get("distance"))
    located = reason(distance["why"], distance.get("fix") or "", distance.get("action")) if js_truthy(distance.get("why")) else None
    if missing("location_distance_km"):
        reasons["location_distance_km"] = located or reason(distance.get("reason") or "The distance couldn’t be worked out.")
    if missing("address_found"):
        reasons["address_found"] = located or reason(distance.get("reason") or "The home address wasn’t looked up on the map.")
    if missing("crb_score"):
        reasons["crb_score"] = reason("There is no credit bureau score: " + lower_first(CRB_NOT_APPLICABLE)) if not crb_applies(application.get("loanType"), application.get("data")) else reason("No credit bureau report has been pulled yet.", "Run a credit check on this case.", "run_crb") if js_truthy(context.get("crbProvider")) else reason("No credit bureau is connected, so there is no score.", "Connect one under Settings → Credit bureau.", "settings")
    if missing("kyc_confirmed_on_record"):
        reasons["kyc_confirmed_on_record"] = reason("The applicant wasn’t found on the customer records." if js_truthy(application.get("kyc")) else "The applicant wasn’t looked up on the customer records.")
    if missing("id_contact_mismatch"):
        reasons["id_contact_mismatch"] = reason("The application was made before IDs and contact details were checked against earlier applications.")
    if missing("stated_income"):
        reasons["stated_income"] = reason("The application was made before applicants stated their income to qualify.")
    if missing("income_vs_stated"):
        reasons["income_vs_stated"] = reason("The applicant didn’t state their income when qualifying.") if "stated_income" in facts and facts["stated_income"] is None else reason("The " + ("net pay couldn’t be read from the payslips" if application.get("loanType") == "personal" else "monthly credits couldn’t be read from the bank statements") + ", so there is nothing to compare with what was stated.", "Enter the figure from the documents on the case.", "enter_figure")
    for fact, why in {"collateral_value": "The applicant didn’t pledge any collateral.", "collateral_cover": "The applicant didn’t pledge any collateral, so there is nothing to compare with the loan.", "collateral_unvalued": "The applicant didn’t pledge any collateral, so there is nothing to value.", "collateral_lending_value": "The applicant didn’t pledge any collateral.", "collateral_lending_cover": "The applicant didn’t pledge any collateral, so there is nothing to compare with the loan."}.items():
        if missing(fact):
            reasons[fact] = reason(why)
    return reasons


def fact_reasons(application, documents, facts, context=None):
    return {fact: reason_text(detail) for fact, detail in fact_reason_details(application, documents, facts, context).items()}


def fact_sources(application, facts):
    figures, sources = obj(obj(application.get("checks")).get("figures")), {}
    for fact, spec in FROM_DOCUMENT.items():
        if unknown(facts.get(fact)):
            continue
        entry = figures.get(spec["manual"])
        sources[fact] = f"Entered by {obj(entry).get('byName', 'undefined')}" if js_truthy(entry) else f"Read by AI from the {spec['document']}"
    for fact, spec in RATIOS.items():
        if not unknown(facts.get(fact)) and sources.get(spec["needs"]):
            sources[fact] = sources[spec["needs"]]
    return sources
