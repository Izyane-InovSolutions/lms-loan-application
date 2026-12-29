"""Product/category/catalogue builders (src/config/loanProducts.js and collateral.js)."""
import copy
import functools
import json
import math
from pathlib import Path

from core.security._js import js_string, js_truthy
from staff.views.users import js_to_number
from workflow.definition import PROTOTYPE_KEYS


@functools.lru_cache(maxsize=1)
def defaults():
    return json.loads(Path(__file__).with_name("catalogue.json").read_text(encoding="utf-8"))


def obj(value):
    return value if isinstance(value, dict) else {}


def collateral_rules(value):
    if value is None:
        raise TypeError("Cannot destructure collateral rules from null")
    rules = {key: entry for key, entry in obj(value).items() if key != "minCoverage"}
    migrated = {"mustCover": True} if "mustCover" not in rules and js_to_number(obj(value).get("minCoverage")) > 0 else {}
    return {**defaults()["collateralRules"], **migrated, **rules}


def finish(product):
    form = product["form"]
    catalogue = defaults()["documentCatalogue"][form]
    documents = [{"description": "", **document, "required": js_truthy(document.get("required")),
                  "docType": next((entry["docType"] for entry in catalogue if entry["slot"] == document.get("slot")), "custom")}
                 for document in product.get("documents") or []]
    return {"purpose": None, "interestType": "fixed", **product, "loanType": product.get("loanType") or form,
            "subcategory": product.get("subcategory") or None, "preApproval": {**defaults()["preApproval"], **obj(product.get("preApproval"))},
            "guarantors": {"requirement": "none", **obj(product.get("guarantors"))}, "deleted": js_truthy(product.get("deleted")),
            "enabled": False if js_truthy(product.get("deleted")) else js_truthy(product.get("enabled")),
            "eligibility": {**defaults()["eligibility"][form], **obj(product.get("eligibility"))}, "documents": documents,
            "steps": copy.deepcopy(defaults()["forms"][form]["steps"]), "requiredDocuments": [entry.get("label") for entry in documents if entry["required"]]}


def build_products(stored=None):
    stored = obj(stored)
    built = [finish({**copy.deepcopy(product), **obj(stored.get(product["id"])), "id": product["id"], "form": product["id"]})
             for product in defaults()["builtIn"] if product["id"] not in stored or stored[product["id"]] is not None]
    standard = defaults()["standard"]
    added = []
    for id, value in {**standard, **stored}.items():
        if id in ("personal", "business") or id in PROTOTYPE_KEYS or not js_truthy(value):
            continue
        form = obj(value).get("form") or standard.get(id, {}).get("form")
        if form not in defaults()["forms"]:
            continue
        added.append((id, {**standard.get(id, {}), **obj(value)}))
    added.sort(key=lambda pair: js_string(pair[1].get("createdAt") or ""))
    for id, value in added:
        form = value["form"]
        built.append(finish({**copy.deepcopy(defaults()["formDefaults"][form]), **value, "id": id}))
    return [{**product, "collateral": collateral_rules(product["collateral"])} for product in built]


def build_loan_types(stored=None):
    source = obj(stored).get("types")
    source = source if isinstance(source, list) else defaults()["loanTypes"]
    result = []
    for entry in source:
        if not isinstance(entry, dict) or entry.get("form") not in defaults()["forms"]:
            continue
        subcategories = entry.get("subcategories")
        if isinstance(subcategories, list) and subcategories:
            subcategories = [{"key": sub.get("key"), "label": sub.get("label"), "description": sub.get("description") or ""} for sub in subcategories]
        else:
            subcategories = defaults()["subcategories"].get(entry.get("key")) or [{"key": "general", "label": entry.get("label"), "description": entry.get("description") or ""}]
        result.append({"key": entry.get("key"), "label": entry.get("label"), "description": entry.get("description") or "", "form": entry["form"], "subcategories": copy.deepcopy(subcategories)})
    return result


def build_collateral_catalog(stored=None):
    stored = obj(stored)
    base = defaults()["collateralCatalog"]

    def fraction(value, fallback):
        number = js_to_number(value)
        return number if value is not None and value != "" and math.isfinite(number) else fallback

    types = []
    for entry in stored.get("types") if isinstance(stored.get("types"), list) else base["types"]:
        known = next((kind for kind in base["types"] if kind["key"] == entry.get("key")), {})
        types.append({"key": entry.get("key"), "label": entry.get("label"), "haircut": fraction(entry.get("haircut"), known.get("haircut", 0)),
                      "ltv": fraction(entry.get("ltv"), known.get("ltv", 1)), "retired": js_truthy(entry.get("retired"))})
    source = stored.get("items") if isinstance(stored.get("items"), list) else base["items"]
    items = [{"code": entry.get("code"), "type": entry.get("type"), "name": entry.get("name"), "retired": js_truthy(entry.get("retired"))}
             for entry in source if any(kind["key"] == entry.get("type") for kind in types)]
    return {"types": types, "items": items}


def active_catalog(catalogue):
    types = [kind for kind in catalogue["types"] if not kind["retired"]]
    return {"types": types, "items": [entry for entry in catalogue["items"] if not entry["retired"] and any(kind["key"] == entry["type"] for kind in types)]}


def product_for(application, products=None):
    products = build_products() if products is None else products
    application = obj(application)
    return next((entry for entry in products if entry["id"] == application.get("productId")), None) or next((entry for entry in products if entry["id"] == application.get("loanType")), None) or build_products()[0]
