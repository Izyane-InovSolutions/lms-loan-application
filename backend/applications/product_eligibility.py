"""Product requirements and matching (src/config/productEligibility.js)."""
import copy
import math

from core.security._js import js_string, js_truthy
from staff.views.users import js_to_number
from .eligibility import amount_of, eligibility_for
from .policy import compare, flatten_policies, format_fact, is_eligibility_rule, text, unique_id, unknown, vocabulary
from .products import obj

INCOME_FACTS = {"personal": "net_monthly_pay", "business": "average_monthly_credits"}
OPPOSITE = {"gt": "lte", "gte": "lt", "lt": "gte", "lte": "gt", "eq": "neq", "neq": "eq"}


def ruleset_eligibility(stored):
    return stored["eligibility"] if isinstance(stored, dict) and isinstance(stored.get("eligibility"), list) else copy.deepcopy(vocabulary()["eligibility"])


def rules_for_product(product, rules):
    return [rule for rule in rules or [] if rule.get("enabled") is not False and product["form"] in vocabulary()["facts"].get(rule.get("fact"), {}).get("loanTypes", []) and (not rule.get("products") and not rule.get("loanTypes") or product["id"] in (rule.get("products") or []) or product.get("loanType") in (rule.get("loanTypes") or []))]


def describe_eligibility_rule(rule):
    return f"{vocabulary()['facts'].get(rule.get('fact'), {}).get('label', rule.get('fact'))} {vocabulary()['operators'].get(rule.get('operator'), {}).get('label', '')} {format_fact(rule.get('fact'), rule.get('value'))}".strip()


def check_rules(product, rules, facts):
    failed, unchecked = [], []
    for rule in rules_for_product(product, rules):
        actual = obj(facts).get(rule["fact"])
        requirement = describe_eligibility_rule(rule)
        if unknown(actual):
            unchecked.append({"id": rule["id"], "requirement": requirement})
        elif not compare(rule.get("operator"), actual, rule.get("value")):
            failed.append({"id": rule["id"], "message": rule["message"], "requirement": requirement, "actual": format_fact(rule["fact"], actual), "document": rule["fact"] in vocabulary()["documentFacts"]})
    return {"failed": failed, "unchecked": unchecked}


def only_document_issues(failed):
    return bool(failed) and all(js_truthy(entry.get("document")) for entry in failed)


def policy_eligibility_rules(policies):
    return [{"id": f"policy:{entry['id']}", "fact": entry["fact"], "operator": OPPOSITE[entry["operator"]], "value": entry.get("value"), "message": entry["message"], "products": entry.get("products") or [], "loanTypes": [], "enabled": True} for entry in flatten_policies(policies) if is_eligibility_rule(entry) and js_truthy(entry.get("enabled")) and entry.get("operator") in OPPOSITE]


def with_income(form, facts, income):
    return {**facts, INCOME_FACTS[form]: income} if js_truthy(income) else facts


def income_for(form, facts, stated):
    found = obj(facts).get(INCOME_FACTS[form])
    if js_truthy(found):
        return {"income": found, "source": "documents"}
    typed = amount_of(stated)
    return {"income": typed, "source": "stated"} if typed and typed > 0 else {"income": None, "source": None}


def match_products(products, rules, facts, *, form, stated_income=None, commitments=None):
    income = income_for(form, facts, stated_income)
    qualifying = with_income(form, facts, income["income"])
    results = []
    for product in products:
        checked = check_rules(product, rules, qualifying)
        afford = eligibility_for(product, {"income": income["income"], "commitments": commitments}) if js_truthy(income["income"]) else {"status": "unknown"}
        reasons = [entry["message"] for entry in checked["failed"]] + ([afford["reason"]] if afford["status"] == "ineligible" else [])
        status = "ineligible" if reasons else "eligible" if afford["status"] == "eligible" else "unknown"
        results.append({"id": product["id"], "status": status, "canContinue": status == "ineligible" and afford["status"] == "eligible" and only_document_issues(checked["failed"]), "maxAmount": afford.get("maxAmount"), "budget": afford.get("budget"), "reasons": reasons, "unchecked": [entry["requirement"] for entry in checked["unchecked"]]})
    results.sort(key=lambda entry: (entry["status"] != "eligible", -(entry.get("maxAmount") or 0)))
    return {"income": {**income, "label": "Net monthly pay" if form == "personal" else "Average monthly revenue"}, "products": results}


def validate_eligibility_rules(rules, *, product_ids=None, loan_type_keys=None):
    if not isinstance(rules, list) or len(rules) > 100:
        raise ValueError("Eligibility rules must be a list of at most 100.")
    ids, result = set(), []
    for index, raw in enumerate(rules):
        entry, where = obj(raw), f"Eligibility rule {index + 1}"
        if entry.get("fact") not in vocabulary()["eligibilityFacts"]:
            raise ValueError(f"{where}: choose what it checks.")
        if entry.get("operator") not in OPPOSITE:
            raise ValueError(f"{where}: choose a comparison.")
        value = js_to_number(entry["value"]) if "value" in entry else math.nan
        if not math.isfinite(value) or entry.get("value") in ("", None):
            raise ValueError(f"{where}: enter a number to compare with.")
        message = text(entry.get("message"), 300)
        if not message:
            raise ValueError(f"{where}: say what the applicant needs, for when they don’t meet it.")
        def selected(key, allowed):
            values = list(dict.fromkeys(map(js_string, entry[key] if isinstance(entry.get(key), list) else [])))
            return [value for value in values if allowed is None or value in allowed]
        result.append({"id": unique_id(entry.get("id"), lambda: f"e{index + 1}", ids), "fact": entry["fact"], "operator": entry["operator"], "value": value, "message": message, "products": selected("products", product_ids), "loanTypes": selected("loanTypes", loan_type_keys), "enabled": entry.get("enabled") is not False})
    return result
