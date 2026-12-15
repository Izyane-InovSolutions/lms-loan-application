"""Credit policy evaluation, descriptions and validation (src/domain/creditRules.js)."""
import copy
from decimal import Decimal, ROUND_HALF_UP
import functools
import json
import math
from pathlib import Path
import re

from core.security._js import js_string, js_trim, js_truthy
from staff.views.users import js_to_number
from .products import obj

PRODUCTS = {"personal": "Personal", "business": "Business", "both": "Both"}


@functools.lru_cache(maxsize=1)
def vocabulary():
    return json.loads(Path(__file__).with_name("policy-vocabulary.json").read_text(encoding="utf-8"))


def is_eligibility_rule(entry):
    return js_truthy(vocabulary()["outcomes"].get(obj(entry).get("outcome"), {}).get("eligibility"))


def strict_equal(left, right):
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return left is right if isinstance(left, (dict, list)) or isinstance(right, (dict, list)) else type(left) is type(right) and left == right


def compare(operator, actual, expected):
    if operator in ("eq", "neq"):
        equal = strict_equal(actual, expected)
        return equal if operator == "eq" else not equal
    left, right = (actual, expected) if isinstance(actual, str) and isinstance(expected, str) else (js_to_number(actual), js_to_number(expected))
    if operator == "gt":
        return left > right
    if operator == "gte":
        return left >= right
    if operator == "lt":
        return left < right
    if operator == "lte":
        return left <= right
    return False


def unknown(value):
    return value is None or isinstance(value, float) and math.isnan(value)


def evaluate_rules(rules, facts, loan_type):
    results = []
    for entry in rules or []:
        if not js_truthy(entry.get("enabled")) or is_eligibility_rule(entry) or entry.get("loanTypes") and loan_type not in entry["loanTypes"]:
            continue
        actual = facts.get(entry.get("fact"))
        missing = unknown(actual)
        state = ("fired" if missing else "passed") if entry.get("operator") == "missing" else "not_evaluated" if missing else "fired" if compare(entry.get("operator"), actual, entry.get("value")) else "passed"
        results.append({**{key: entry[key] for key in ("id", "fact", "operator", "value", "outcome", "message") if key in entry}, "actual": None if missing else actual, "state": state})
    fired = [entry for entry in results if entry["state"] == "fired"]
    return {"outcome": "decline" if any(entry["outcome"] == "decline" for entry in fired) else "refer" if any(entry["outcome"] == "refer" for entry in fired) else "pass", "results": results}


def fixed(value, digits):
    number = js_to_number(value)
    if not math.isfinite(number):
        return js_string(number)
    return format(Decimal.from_float(float(number)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP), f".{digits}f")


def format_fact(fact, value):
    if value is None:
        return "unknown"
    unit = vocabulary()["facts"].get(fact, {}).get("unit")
    if unit == "boolean":
        return "yes" if js_truthy(value) else "no"
    if unit == "kwacha":
        number = js_to_number(value)
        if not math.isfinite(number):
            return "K" + ("NaN" if math.isnan(number) else "∞" if number > 0 else "-∞")
        return "K" + format(Decimal(str(number)).quantize(Decimal("1"), rounding=ROUND_HALF_UP), ",.0f")
    if unit == "ratio":
        return fixed(value, 2)
    if unit in ("months", "years"):
        return f"{js_string(value)} {unit}"
    if unit == "km":
        return fixed(value, 0) + " km"
    return js_string(value)


def describe_condition(entry):
    fact, operator = vocabulary()["facts"].get(entry.get("fact")), vocabulary()["operators"].get(entry.get("operator"))
    if not fact or not operator:
        return "Incomplete rule"
    if operator.get("noValue"):
        return f"{fact['label']} {operator['label']}"
    if fact["unit"] == "boolean" and fact.get("yes") and entry.get("operator") in ("eq", "neq"):
        return fact["yes"] if (entry["operator"] == "eq") == js_truthy(entry.get("value")) else fact["no"]
    return f"{fact['label']} {operator['label']} {format_fact(entry['fact'], entry.get('value'))}"


def product_to_loan_types(product):
    return ["personal", "business"] if product == "both" else [product]


def facts_for_product(product):
    needed = product_to_loan_types(product)
    return {key: value for key, value in vocabulary()["facts"].items() if all(form in value["loanTypes"] for form in needed)}


def rules_to_policies(stored):
    if isinstance(stored, dict) and isinstance(stored.get("policies"), list):
        return stored["policies"]
    groups = {key: [] for key in PRODUCTS}
    for rule in stored if isinstance(stored, list) else []:
        types = rule.get("loanTypes") or []
        product = "both" if "personal" in types and "business" in types else "business" if "business" in types else "personal"
        groups[product].append({key: value for key, value in rule.items() if key != "loanTypes"})
    return [{"id": "general" if key == "both" else key, "name": "General Policy" if key == "both" else f"{PRODUCTS[key]} Policy", "product": key, "enabled": True, "rules": rules} for key, rules in groups.items() if rules]


def flatten_policies(policies):
    return [{**rule, "loanTypes": product_to_loan_types(policy.get("product")), "enabled": policy.get("enabled") is not False and rule.get("enabled") is not False} for policy in policies or [] for rule in policy.get("rules") or []]


def count_policy_rules(policies):
    return sum(len(policy.get("rules") or []) for policy in policies or [])


def text(value, limit):
    return js_trim(js_string(value if js_truthy(value) else ""))[:limit]


def unique_id(raw, fallback, seen):
    value = js_string(raw if js_truthy(raw) else "")[:40] or fallback()
    while value in seen:
        value += "x"
    seen.add(value)
    return value


def cleaned_value(entry, fact, where):
    if vocabulary()["operators"][entry["operator"]].get("noValue"):
        return None
    if fact["unit"] == "boolean":
        if not isinstance(entry.get("value"), bool):
            raise ValueError(f"{where}: choose yes or no.")
        return entry["value"]
    value = js_to_number(entry["value"]) if "value" in entry else math.nan
    if not math.isfinite(value):
        raise ValueError(f"{where}: enter a number to compare with.")
    return value


def validate_rules(rules):
    if not isinstance(rules, list) or len(rules) > 100:
        raise ValueError("Rules must be a list of at most 100.")
    ids, result = set(), []
    for index, raw in enumerate(rules):
        entry, where = obj(raw), f"Rule {index + 1}"
        fact = vocabulary()["facts"].get(entry.get("fact"))
        if not fact:
            raise ValueError(f"{where}: choose what it checks.")
        if entry.get("operator") not in vocabulary()["operators"]:
            raise ValueError(f"{where}: choose a comparison.")
        if entry.get("outcome") not in vocabulary()["outcomes"]:
            raise ValueError(f"{where}: choose what happens when it applies.")
        value, message = cleaned_value(entry, fact, where), text(entry.get("message"), 300)
        if not message:
            raise ValueError(f"{where}: say what the concern is, for the officer.")
        types = [form for form in entry["loanTypes"] if form in fact["loanTypes"]] if isinstance(entry.get("loanTypes"), list) else fact["loanTypes"][:]
        if not types:
            raise ValueError(f'{where}: "{fact["label"]}" does not apply to the chosen products.')
        result.append({"id": unique_id(entry.get("id"), lambda: f"r{index + 1}", ids), "fact": entry["fact"], "operator": entry["operator"], "value": value, "outcome": entry["outcome"], "message": message, "loanTypes": types, "enabled": entry.get("enabled") is not False})
    return result


def validate_policies(policies, next_id=None):
    if not isinstance(policies, list) or len(policies) > 50:
        raise ValueError("Policies must be a list of at most 50.")
    policy_ids, names, result, seed = set(), set(), [], 0
    def fallback():
        nonlocal seed
        seed += 1
        return next_id() if next_id else f"p{seed}"
    for index, raw in enumerate(policies):
        policy, where = obj(raw), f"Policy {index + 1}"
        name = text(policy.get("name"), 100)
        if not name:
            raise ValueError(f"{where}: give the policy a name.")
        if name.lower() in names:
            raise ValueError(f"Two policies are named “{name}”. Give each a different name.")
        names.add(name.lower())
        product = policy.get("product") if policy.get("product") in PRODUCTS else "personal"
        id = unique_id(policy.get("id"), fallback, policy_ids)
        allowed, rule_ids, rules = facts_for_product(product), set(), []
        for rule_index, raw_entry in enumerate(policy["rules"] if isinstance(policy.get("rules"), list) else []):
            entry, rule_where = obj(raw_entry), f"{where}, rule {rule_index + 1}"
            fact = allowed.get(entry.get("fact"))
            if not fact:
                raise ValueError(f"{rule_where}: choose what it checks (it must apply to {PRODUCTS[product]}).")
            if entry.get("operator") not in vocabulary()["operators"]:
                raise ValueError(f"{rule_where}: choose a comparison.")
            if entry.get("outcome") not in vocabulary()["outcomes"]:
                raise ValueError(f"{rule_where}: choose what happens when it applies.")
            value = cleaned_value(entry, fact, rule_where)
            eligibility, message = is_eligibility_rule(entry), text(entry.get("message"), 300)
            if not message:
                raise ValueError(f"{rule_where}: say what the applicant needs, for when they don’t qualify." if eligibility else f"{rule_where}: say what the concern is, for the officer.")
            products = list(dict.fromkeys(key for key in map(js_string, entry["products"] if isinstance(entry.get("products"), list) else []) if re.fullmatch(r"[a-z][a-z0-9-]{1,39}", key)))[:50] if eligibility else None
            if eligibility and not products:
                raise ValueError(f"{rule_where}: choose the loans it rules out.")
            if eligibility and vocabulary()["operators"][entry["operator"]].get("noValue"):
                raise ValueError(f"{rule_where}: a figure that isn’t known can’t rule a loan out; compare it with a value.")
            rules.append({"id": unique_id(entry.get("id"), lambda: f"{id}r{rule_index + 1}", rule_ids), "fact": entry["fact"], "operator": entry["operator"], "value": value, "outcome": entry["outcome"], "message": message, **({"products": products} if eligibility else {}), "enabled": entry.get("enabled") is not False})
        result.append({"id": id, "name": name, "product": product, "enabled": policy.get("enabled") is not False, "rules": rules})
    return result
