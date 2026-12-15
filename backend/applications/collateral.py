"""Pledged security, validation and appraisal (src/domain/collateral.js)."""
import math

from core.security._js import js_string, js_trim, js_truthy
from staff.views.users import js_to_number
from .eligibility import kwacha, round2
from .products import active_catalog, build_collateral_catalog, obj

MAX_COLLATERAL_ITEMS = 5
REQUIREMENTS = {"none": "Not needed", "optional": "Optional", "required": "Required", "amount": "By loan amount"}


def catalog_or_default(catalog):
    return build_collateral_catalog() if catalog is None else catalog


def collateral_requirement(product, amount):
    rules = obj(obj(product).get("collateral"))
    if rules.get("requirement") == "amount":
        threshold = js_to_number(rules.get("requiredFrom"))
        return "required" if threshold > 0 and js_to_number(amount) >= threshold else "none"
    return rules["requirement"] if rules.get("requirement") in ("optional", "required") else "none"


def asks_for_collateral(product):
    return obj(obj(product).get("collateral")).get("requirement") in ("optional", "required", "amount")


def describe_requirement(product):
    rules = obj(obj(product).get("collateral"))
    return f"Required from {kwacha(rules.get('requiredFrom'))}" if rules.get("requirement") == "amount" else REQUIREMENTS.get(rules.get("requirement"), "Not needed")


def accepted_items(product, catalog=None):
    items = active_catalog(catalog_or_default(catalog))["items"]
    named = obj(obj(product).get("collateral")).get("types") or []
    return [item for item in items if item["type"] in named] if named else items


def type_label(key, catalog=None):
    return next((entry.get("label") for entry in catalog_or_default(catalog)["types"] if entry.get("key") == key), None) or key or "Collateral"


def item_label(pledge, catalog=None):
    pledge, catalog = obj(pledge), catalog_or_default(catalog)
    return pledge.get("name") or next((item.get("name") for item in catalog["items"] if item.get("code") == pledge.get("code")), None) or type_label(pledge.get("type"), catalog)


def pledge_terms(pledge, catalog=None):
    pledge, catalog = obj(pledge), catalog_or_default(catalog)
    key = next((item.get("type") for item in catalog["items"] if item.get("code") == pledge.get("code")), None) or pledge.get("type")
    kind = next((entry for entry in catalog["types"] if entry.get("key") == key), {})
    def fraction(value, fallback):
        number = js_to_number(value)
        return number if value is not None and value != "" and math.isfinite(number) else fallback
    return {"haircut": fraction(pledge.get("haircut"), kind.get("haircut", 0)), "ltv": fraction(pledge.get("ltv"), kind.get("ltv", 1))}


def lending_value(pledge, catalog=None):
    pledge = obj(pledge)
    value = js_to_number(pledge.get("value"))
    terms = pledge_terms(pledge, catalog)
    return round2((value if value > 0 else 0) * (1 - terms["haircut"]) * terms["ltv"])


def describe_terms(terms):
    return f"{js_string(round2(terms['haircut'] * 100))}% haircut · {js_string(round2(terms['ltv'] * 100))}% LTV"


def collateral_items(data):
    items = obj(obj(data).get("collateral")).get("items")
    return [item for item in items if js_truthy(item) and (js_truthy(obj(item).get("code")) or js_truthy(obj(item).get("type")) or js_trim(js_string(obj(item).get("description") or "")) or js_to_number(obj(item).get("value")) > 0)] if isinstance(items, list) else []


def appraised_pledge(pledge, valuation):
    market = js_to_number(obj(valuation).get("marketValue"))
    return {**pledge, "statedValue": pledge.get("value"), **({"value": market} if market > 0 else {}), "valued": market > 0}


def appraised_items(data, valuations):
    def at(index):
        if isinstance(valuations, list):
            return valuations[index] if index < len(valuations) else None
        return obj(valuations).get(str(index), obj(valuations).get(index))
    return [appraised_pledge(item, at(index)) for index, item in enumerate(collateral_items(data))]


def collateral_value(items):
    return sum(value if value > 0 else 0 for value in (js_to_number(item.get("value")) for item in items))


def collateral_lending_value(items, catalog=None):
    return round2(sum(lending_value(item, catalog) for item in items))


def collateral_errors(product, data, amount, catalog=None):
    errors = {}
    requirement = collateral_requirement(product, amount)
    if requirement == "none":
        return errors
    catalog = catalog_or_default(catalog)
    items = collateral_items(data)
    accepted = [entry["code"] for entry in accepted_items(product, catalog)]
    if requirement == "required" and not items:
        errors["collateral"] = "This loan needs collateral. Add at least one item you are pledging."
    if len(items) > MAX_COLLATERAL_ITEMS:
        errors["collateral"] = f"Pledge at most {MAX_COLLATERAL_ITEMS} items."
    for index, item in enumerate(items):
        at = f"collateral.items.{index}."
        if item.get("code") not in accepted:
            errors[at + "code"] = "Choose what you are pledging."
        if len(js_trim(js_string(item.get("description") or ""))) < 3:
            errors[at + "description"] = "Describe the item, e.g. make and registration, or plot number."
        if not js_to_number(item.get("value")) > 0:
            errors[at + "value"] = "Enter its estimated value in kwacha."
    if requirement == "required" and js_truthy(obj(product.get("collateral")).get("mustCover")) and items and js_to_number(amount) > 0 and "collateral" not in errors:
        lending = collateral_lending_value(items, catalog)
        if lending < js_to_number(amount):
            errors["collateral"] = f"The collateral’s lending value must reach the loan amount, {kwacha(amount)}. After haircuts and loan-to-value it comes to {kwacha(lending)}."
    return errors


def stamp_collateral(data, catalog):
    result = []
    for pledge in collateral_items(data):
        item = next(entry for entry in catalog["items"] if entry["code"] == pledge.get("code"))
        result.append({"code": pledge["code"], "type": item["type"], "name": item["name"], "description": js_trim(js_string(pledge.get("description") or "")), "value": js_to_number(pledge.get("value")), **pledge_terms({"code": pledge["code"]}, catalog)})
    return result


def describe_collateral(data, catalog=None):
    return "; ".join(f"{item_label(item, catalog)}: {js_trim(js_string(item.get('description') or ''))}" + (f" ({kwacha(item['value'])})" if js_to_number(item.get("value")) > 0 else "") for item in collateral_items(data))
