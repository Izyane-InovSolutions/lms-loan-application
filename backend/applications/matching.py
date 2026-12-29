"""Product qualification using server-owned draft analyses (api/_lib/matching.js)."""
from core.contract import documented
from core.http import body, fail
from core.kv import kv
from core.security._js import js_truthy
from core.settings_store import get_setting
from staff.inputs import text
from staff.views.users import js_to_number
from integrations.effective import today
from .document_checks import find_form_mismatches
from .eligibility import affordability_error
from .facts import compute_facts, expected_for
from .product_eligibility import INCOME_FACTS, check_rules, income_for, match_products, only_document_issues, with_income
from .products import build_loan_types, defaults, obj
from .rulesets import eligibility_rules, get_published_ruleset


def draft_documents(email, form):
    slots = [entry["slot"] for entry in defaults()["documentCatalogue"][form]] + (["passportCopy"] if form == "personal" else [])
    rows = []
    for slot in slots:
        kept = obj(kv.get(f"aiAnalysis:{email}:{slot}"))
        if js_truthy(kept.get("analysis")):
            rows.append({"slot": slot, "docType": kept.get("docType") or obj(kept["analysis"]).get("docType") or slot, "aiAnalysis": kept["analysis"]})
    return rows


def document_problems(form, data, documents):
    labels = {entry["slot"]: entry["label"] for entry in defaults()["documentCatalogue"][form]}
    if form == "personal":
        labels["passportCopy"] = "Passport copy"
    problems = [{"slot": document["slot"], "label": labels.get(document["slot"], document["slot"]), "problems": find_form_mismatches(document.get("aiAnalysis"), expected_for(form, data, document["slot"]))} for document in documents]
    return [entry for entry in problems if entry["problems"]]


def eligibility_facts(form, data, documents, catalog=None):
    return compute_facts({"loanType": form, "data": data, "checks": {}, "amount": None, "tenure": None, "monthlyInstalment": None}, documents, catalog=catalog)


def match_draft(email, loan_type_key, data, stated=None):
    loan_type = next((entry for entry in build_loan_types(get_setting("loanTypes")) if entry["key"] == loan_type_key), None)
    if not loan_type:
        return None
    stated = obj(stated)
    number = js_to_number(stated.get("commitments"))
    if number < 0:
        # Approved fix #12: Node lets a negative figure raise the budget; submission already refuses it.
        fail(400, "Commitments must be a non-negative amount.", "invalid_amount")
    configuration = today()
    products = [product for product in configuration.products if not product["deleted"] and product["enabled"] and product["loanType"] == loan_type["key"]]
    documents = draft_documents(email, loan_type["form"]) if email else []
    facts = eligibility_facts(loan_type["form"], data, documents, configuration.valuing_drafts())
    rules = eligibility_rules(get_published_ruleset())
    return {**match_products(products, rules, facts, form=loan_type["form"], stated_income=stated.get("income"), commitments=number if js_truthy(number) else 0), "documentProblems": document_problems(loan_type["form"], data, documents)}


def check_submission(product, *, route, data, documents, stated, amount, tenure, accept_document_issues=False, catalog=None):
    facts = eligibility_facts(product["form"], data, documents, catalog)
    rules = eligibility_rules(get_published_ruleset())
    income = income_for(product["form"], facts, stated.get("income"))
    document_income = facts.get(INCOME_FACTS[product["form"]])
    checked = check_rules(product, rules, with_income(product["form"], facts, income["income"]) if route == "match" else facts)
    error = None
    typed = js_to_number(stated.get("income"))
    typed = typed if js_truthy(typed) else None
    if route != "match":
        income_rules = [rule for rule in rules if rule.get("fact") == INCOME_FACTS[product["form"]]]
        on_stated = check_rules(product, income_rules, with_income(product["form"], {}, typed))
        if on_stated["failed"]:
            error = on_stated["failed"][0]["message"]
    accepted = route == "match" and accept_document_issues and only_document_issues(checked["failed"])
    if route == "match":
        if checked["failed"] and not accepted:
            error = next((entry["message"] for entry in checked["failed"] if not entry["document"]), checked["failed"][0]["message"])
        else:
            error = affordability_error(product, {"income": income["income"], "commitments": stated.get("commitments")}, amount, tenure)
    return {"route": route, "incomeSource": income["source"] if route == "match" else "stated", "documentIncome": document_income, "income": income["income"] if route == "match" else typed, "failed": checked["failed"], "unchecked": [entry["requirement"] for entry in checked["unchecked"]], "documentIssuesAccepted": accepted, "error": error}


@documented("POST", "/api/v1/match")
def match(request):
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else None
    email = kv.get(f"draftToken:{token}") if token else None
    if token and not email:
        fail(401, "Your session has expired. Save your application again.", "invalid_token")
    value = body(request)
    data = value.get("data") if isinstance(value.get("data"), (dict, list)) else {}
    result = match_draft(email, text(value.get("loanType"), 40), data, {"income": value.get("income"), "commitments": value.get("commitments")})
    if result is None:
        fail(404, "That loan type isn’t offered.", "not_found")
    return result


ROUTES = [("POST", "/match", match)]
