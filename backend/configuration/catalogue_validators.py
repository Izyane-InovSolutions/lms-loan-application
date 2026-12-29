"""Product, category, partner, branch and collateral settings, including in-use guards."""
import copy
import math
import re
from decimal import Decimal, ROUND_HALF_UP

from applications.products import build_products, build_loan_types, build_collateral_catalog, defaults
from core.json import dumps
from core.security._js import iso_string, js_string, js_truthy
from core.settings_store import get_setting
from staff.db import fetch_one, now
from staff.inputs import text
from staff.roles import js_length
from staff.views.users import js_to_number
from workflow.definition import array, obj, PROTOTYPE_KEYS
from .connection_validators import number, MISSING

ID = re.compile(r"[a-z][a-z0-9-]{1,39}\Z")
PARTNER_ID = re.compile(r"[a-z0-9][a-z0-9-]{1,39}\Z")


def partners(value):
    stored = get_setting("partners").get("list") or []
    products = build_products(get_setting("products"))
    ids, entries = set(), []
    for entry in array(value.get("list"))[:100]:
        entry = obj(entry)
        name = text(entry.get("name"), 80)
        if js_length(name) < 2:
            raise ValueError("Every partner needs a name.")
        id = text(entry.get("id"), 40) or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
        if not PARTNER_ID.fullmatch(id):
            raise ValueError(f"{name}: the partner id can only use lower-case letters, numbers and dashes.")
        if id in ids:
            raise ValueError(f'The partner "{name}" is listed twice.')
        ids.add(id)
        reference = text(entry.get("mouReference"), 60)
        if not reference:
            raise ValueError(f"{name}: give the MoU reference.")
        ends = text(entry.get("mouEndsOn"), 10)
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", ends) or not (1 <= int(ends[5:7]) <= 12 and 1 <= int(ends[8:]) <= 31):
            raise ValueError(f"{name}: give the date the MoU ends.")
        current = next((partner for partner in stored if partner["id"] == id), {})
        entries.append({"id": id, "name": name, "mouReference": reference, "mouEndsOn": ends, "active": entry.get("active") is not False,
                        "staffList": current.get("staffList") or {"version": 0, "uploadedAt": None, "uploadedByName": None, "count": 0}})
    for partner in stored:
        if partner["id"] in ids:
            continue
        using = next((product for product in products if not product["deleted"] and product["preApproval"].get("enabled") and product["preApproval"].get("partnerId") == partner["id"]), None)
        if using:
            raise ValueError(f'{partner["name"]} is still set on the loan product “{using["name"]}”. Turn its pre-approval off first.')
    return {"list": entries}


def branches(value):
    stored = get_setting("branches").get("list") or []
    ids, entries = set(), []
    for entry in array(value.get("list"))[:200]:
        entry = obj(entry)
        name = text(entry.get("name"), 80)
        if js_length(name) < 2:
            raise ValueError("Every branch needs a name.")
        id = text(entry.get("id"), 40) or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
        if not PARTNER_ID.fullmatch(id):
            raise ValueError(f"{name}: the branch id can only use lower-case letters, numbers and dashes.")
        if id == "none":
            raise ValueError(f'{name}: "none" is reserved. Choose another name or id.')
        if id in ids:
            raise ValueError(f'The branch "{name}" is listed twice.')
        ids.add(id)
        entries.append({"id": id, "name": name, "town": text(entry.get("town"), 80), "phone": text(entry.get("phone"), 30), "active": entry.get("active") is not False})
    removed = [branch["id"] for branch in stored if branch["id"] not in ids]
    if removed:
        staff = fetch_one("SELECT id FROM users WHERE branch_id = ANY(%s::text[]) AND status <> ALL(%s::text[]) LIMIT 1", [removed, ["disabled", "deleted"]])
        cases = fetch_one("SELECT id FROM applications WHERE branch_id = ANY(%s::text[]) LIMIT 1", [removed])
        if staff or cases:
            raise ValueError("A branch that staff or applications still use can’t be removed. Retire it instead.")
    return {"list": entries}


def collateral_in_use(match):
    return bool(fetch_one("SELECT id FROM applications WHERE data -> 'collateral' -> 'items' @> %s::jsonb LIMIT 1", [dumps([match])]))


def share(value, label, minimum, maximum):
    parsed = math.nan if value is MISSING else js_to_number(value)
    if value is None or value == "" or not math.isfinite(parsed) or not minimum <= parsed <= maximum:
        raise ValueError(f"{label} must be from {math.floor(minimum * 100 + .5)}% to {math.floor(maximum * 100 + .5)}%.")
    return parsed


def collateral(value):
    stored = build_collateral_catalog(get_setting("collateral"))
    keys, types = set(), []
    for entry in array(value.get("types"))[:40]:
        entry = obj(entry)
        key = text(entry.get("key"), 40)
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", key):
            raise ValueError(f'"{key}" can’t be a collateral type key: use lower-case letters, numbers and underscores.')
        if key in keys:
            raise ValueError(f'The collateral type "{key}" is listed twice.')
        keys.add(key)
        label = text(entry.get("label"), 60)
        if js_length(label) < 2:
            raise ValueError("Every collateral type needs a name.")
        types.append({"key": key, "label": label, "haircut": share(entry.get("haircut", MISSING), label + ": the haircut", 0, .99),
                      "ltv": share(entry.get("ltv", MISSING), label + ": the loan-to-value ratio", .01, 1), "retired": js_truthy(entry.get("retired"))})
    for kind in stored["types"]:
        if kind["key"] not in keys and collateral_in_use({"type": kind["key"]}):
            types.append({**kind, "retired": True})
            keys.add(kind["key"])
    if not any(not kind["retired"] for kind in types):
        raise ValueError("Keep at least one collateral type active.")
    codes, items = set(), []
    source = value["items"] if isinstance(value.get("items"), list) else stored["items"]
    for entry in source[:200]:
        entry = obj(entry)
        code = text(entry.get("code"), 20).upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{1,19}", code):
            raise ValueError(f'"{code}" can’t be a collateral code: use 2 to 20 capital letters, numbers and dashes.')
        if code in codes:
            raise ValueError(f'The collateral code "{code}" is used twice.')
        codes.add(code)
        name = text(entry.get("name"), 80)
        if js_length(name) < 2:
            raise ValueError(f"Collateral {code} needs a name.")
        if entry.get("type") not in keys:
            deleted = next((kind for kind in stored["types"] if kind["key"] == entry.get("type")), None)
            raise ValueError(f'{code} still uses the type “{deleted["label"]}”. Move it to another type, or delete it, first.' if deleted else f"Choose a collateral type for {code}.")
        items.append({"code": code, "type": entry["type"], "name": name, "retired": js_truthy(entry.get("retired"))})
    for item in stored["items"]:
        if item["code"] not in codes and item["type"] in keys and collateral_in_use({"code": item["code"]}):
            items.append({**item, "retired": True})
    return {"types": types, "items": items}


def subcategory_of(product, loan_types):
    kind = next((kind for kind in loan_types if kind["key"] == product.get("loanType")), None)
    if kind is None:
        return None
    return next((sub for sub in kind["subcategories"] if sub["key"] == product.get("subcategory")), kind["subcategories"][0] if kind["subcategories"] else None)


def loan_types(value):
    stored = build_loan_types(get_setting("loanTypes"))
    products = [product for product in build_products(get_setting("products")) if not product["deleted"]]
    keys, types = set(), []
    for entry in array(value.get("types"))[:30]:
        entry = obj(entry)
        key = text(entry.get("key"), 40)
        if not ID.fullmatch(key):
            raise ValueError(f'"{key}" can’t be a loan category key: use lower-case letters, numbers and dashes.')
        if key in keys:
            raise ValueError(f'The loan category "{key}" is listed twice.')
        keys.add(key)
        label = text(entry.get("label"), 60)
        if js_length(label) < 2:
            raise ValueError("Every loan category needs a name.")
        existing = next((kind for kind in stored if kind["key"] == key), None)
        form = existing["form"] if existing else entry.get("form")
        if not isinstance(form, str) or form not in defaults()["forms"]:
            raise ValueError(f"Choose the application form “{label}” uses.")
        sub_keys, subcategories = set(), []
        given = entry.get("subcategories")
        if not isinstance(given, list):
            given = existing["subcategories"] if existing else build_loan_types({"types": [{"key": key, "label": label, "form": form}]})[0]["subcategories"]
        for sub in given[:20]:
            sub = obj(sub)
            sub_key = text(sub.get("key"), 40)
            if not ID.fullmatch(sub_key):
                raise ValueError(f'"{sub_key}" can’t be a sub category key: use lower-case letters, numbers and dashes.')
            if sub_key in sub_keys:
                raise ValueError(f'{label}: the sub category "{sub_key}" is listed twice.')
            sub_keys.add(sub_key)
            sub_label = text(sub.get("label"), 60)
            if js_length(sub_label) < 2:
                raise ValueError(f"{label}: every sub category needs a name.")
            subcategories.append({"key": sub_key, "label": sub_label, "description": text(sub.get("description"), 300)})
        if not subcategories:
            raise ValueError(f"{label}: keep at least one sub category.")
        if existing:
            for sub in existing["subcategories"]:
                if sub["key"] in sub_keys:
                    continue
                count = sum(product["loanType"] == key and obj(subcategory_of(product, stored)).get("key") == sub["key"] for product in products)
                if count:
                    raise ValueError(f'“{sub["label"]}” still has {count} {"product" if count == 1 else "products"}. Move {"it" if count == 1 else "them"} to another sub category first.')
        types.append({"key": key, "label": label, "description": text(entry.get("description"), 300), "form": form, "subcategories": subcategories})
    if not types:
        raise ValueError("Keep at least one loan category.")
    for kind in stored:
        if kind["key"] in keys:
            continue
        count = sum(product["loanType"] == kind["key"] for product in products)
        if count:
            raise ValueError(f'“{kind["label"]}” still has {count} {"product" if count == 1 else "products"}. Move {"it" if count == 1 else "them"} to another loan category first.')
    return {"types": types}


def pricing(value, label):
    result = {"enabled": js_truthy(value.get("enabled"))}
    for key, minimum, maximum, integer, suffix in (
        ("minAmount", 1, math.inf, False, "minimum amount"), ("maxAmount", 1, math.inf, False, "maximum amount"), ("exampleAmount", 1, math.inf, False, "example amount"),
        ("minTenure", 1, 360, True, "shortest tenure"), ("maxTenure", 1, 360, True, "longest tenure"), ("defaultTenure", 1, 360, True, "default tenure"),
        ("interestRate", 0, 1, False, "interest rate")):
        result[key] = number(value.get(key, MISSING), minimum=minimum, maximum=maximum, integer=integer, label=label + ": " + suffix)
    result["interestBasis"] = "month" if value.get("interestBasis") == "month" else "loan"
    result["facilityFee"] = number(value.get("facilityFee", MISSING), minimum=0, maximum=math.inf, integer=False, label=label + ": facility fee")
    result["facilityFeeType"] = "percent" if value.get("facilityFeeType") == "percent" else "fixed"
    for refused, message in (
        (result["minAmount"] > result["maxAmount"], "the minimum amount is above the maximum."),
        (result["minTenure"] > result["maxTenure"], "the shortest tenure is above the longest."),
        (not result["minTenure"] <= result["defaultTenure"] <= result["maxTenure"], "the default tenure must be within the tenure range."),
        (not result["minAmount"] <= result["exampleAmount"] <= result["maxAmount"], "the example amount must be within the amount range."),
        (result["facilityFeeType"] == "percent" and result["facilityFee"] > 1, "a percentage fee is a fraction, e.g. 0.02 for 2%.")):
        if refused:
            raise ValueError(f"{label}: {message}")
    return result


def product_documents(form, value, label):
    known = {entry["slot"]: entry for entry in defaults()["documentCatalogue"][form]}
    seen, documents = set(), []
    for entry in array(value)[:30]:
        entry = obj(entry)
        slot = text(entry.get("slot"), 50)
        current = known.get(slot)
        if not current and not re.fullmatch(r"custom\.[a-z0-9-]{2,40}", slot):
            raise ValueError(f'{label}: unknown document "{slot}".')
        if slot in seen:
            raise ValueError(f'{label}: "{current["label"] if current else slot}" is listed twice.')
        seen.add(slot)
        name = text(entry.get("label"), 80) or (current["label"] if current else None)
        if not name:
            raise ValueError(f"{label}: every document needs a name.")
        documents.append({"slot": slot, "label": name, "docType": current["docType"] if current else "custom", "description": text(entry.get("description"), 300), "required": js_truthy(entry.get("required"))})
    return documents


def locale_number(value):
    rounded = Decimal(str(value)).quantize(Decimal(".001"), rounding=ROUND_HALF_UP)
    return format(rounded, ",.3f").rstrip("0").rstrip(".")


def pre_approval(value, form, label, partners):
    input = obj(value.get("preApproval"))
    if not js_truthy(input.get("enabled")):
        return {"enabled": False, "partnerId": None, "maxAmount": None}
    if form != "personal":
        raise ValueError(f"{label}: only personal loans can be pre-approved for a partner's employees.")
    partner = next((entry for entry in partners if entry["id"] == input.get("partnerId")), None)
    if not partner:
        raise ValueError(f"{label}: choose the partner whose employees it is pre-approved for.")
    raw = input.get("maxAmount")
    maximum = None if raw is None or raw == "" else number(raw, minimum=1, maximum=math.inf, integer=False, label=label + ": the pre-approved limit")
    minimum, product_max = js_to_number(value.get("minAmount")), js_to_number(value.get("maxAmount"))
    if maximum is not None and not minimum <= maximum <= product_max:
        raise ValueError(f"{label}: the pre-approved limit must be between K{locale_number(minimum)} and K{locale_number(product_max)}.")
    return {"enabled": True, "partnerId": partner["id"], "maxAmount": maximum}


def product(id, value, current, collateral_types, loan_types, partners):
    standard = defaults()["standard"].get(id, {})
    built_in = id in ("personal", "business")
    form = id if built_in else current.get("form") or standard.get("form") or value.get("form")
    if not isinstance(form, str) or form not in defaults()["forms"]:
        raise ValueError(f'Choose the application form "{text(value.get("name"), 80) or id}" uses.')
    name = text(value.get("name"), 80)
    if js_length(name) < 3:
        raise ValueError("Every loan product needs a name of at least 3 characters.")
    current_key = current.get("loanType") if current.get("loanType") is not None else standard.get("loanType", form)
    loan_key = value.get("loanType") if value.get("loanType") is not None else current_key
    loan = next((kind for kind in loan_types if kind["key"] == loan_key), None)
    if not loan:
        raise ValueError(f"{name}: choose the loan category it belongs to.")
    if loan["form"] != form:
        raise ValueError(f'{name} uses the {defaults()["forms"][form]["label"].lower()} form, so it can only belong to a loan category that uses that form.')
    moved = loan["key"] != current_key
    sub_key = value.get("subcategory")
    if sub_key is None and not moved:
        sub_key = current.get("subcategory") if current.get("subcategory") is not None else standard.get("subcategory")
    if js_truthy(value.get("subcategory")) and not moved and not any(sub["key"] == value["subcategory"] for sub in loan["subcategories"]):
        raise ValueError(f'{name}: choose one of the sub categories of {loan["label"]}.')
    subcategory = subcategory_of({"loanType": loan["key"], "subcategory": sub_key}, loan_types)["key"]
    collateral = obj(value.get("collateral"))
    requirement = collateral.get("requirement") if collateral.get("requirement") in ("none", "optional", "required", "amount") else "none"
    known = {kind["key"] for kind in collateral_types}
    result = {**pricing(value, name), "form": form, "loanType": loan["key"], "subcategory": subcategory, "name": name}
    if value.get("purpose") == "other":
        custom = text(value.get("customPurpose"), 60)
        if not custom:
            raise ValueError(f"{name}: say what the loan is for, or choose one of the listed purposes.")
        result.update(purpose="other", customPurpose=custom)
    else:
        result.update(purpose=value.get("purpose") if any(entry["key"] == value.get("purpose") for entry in defaults()["purposes"][form]) else None, customPurpose="")
    interest = value.get("interestType")
    guarantor = obj(value.get("guarantors")).get("requirement")
    result["interestType"] = interest if isinstance(interest, str) and (interest in ("fixed", "variable") or interest in PROTOTYPE_KEYS) else "fixed"
    result["preApproval"] = pre_approval(value, form, name, partners)
    result["guarantors"] = {"requirement": guarantor if isinstance(guarantor, str) and (guarantor in ("none", "optional", "required") or guarantor in PROTOTYPE_KEYS) else "none"}
    eligibility = obj(value.get("eligibility"))
    raw_income = eligibility.get("minIncome")
    income = None if raw_income is None or raw_income == "" else number(raw_income, minimum=0, maximum=math.inf, integer=False, label=f'{name}: the minimum {"net pay" if form == "personal" else "monthly revenue"}') or None
    share_value = eligibility.get("repaymentShare")
    result["eligibility"] = {"minIncome": income, "repaymentShare": number(share_value if share_value is not None else (.4 if form == "personal" else .3), minimum=.05, maximum=1, integer=False, label=name + ": the share of income for repayments")}
    result.update(tagline=text(value.get("tagline"), 120), description=text(value.get("description"), 600))
    default_documents = defaults()["formDefaults"][form]["documents"]
    result["documents"] = product_documents(form, value["documents"], name) if "documents" in value else current.get("documents") if js_truthy(current.get("documents")) else copy.deepcopy(default_documents)
    raw_types = array(collateral.get("types"))
    result["collateral"] = {"requirement": requirement, "types": [key for i, key in enumerate(raw_types) if isinstance(key, str) and key in known and key not in raw_types[:i]],
                            "requiredFrom": number(collateral.get("requiredFrom", MISSING), minimum=1, maximum=math.inf, integer=False, label=name + ": the amount collateral is required from") if requirement == "amount" else None,
                            "mustCover": requirement in ("required", "amount") and js_truthy(collateral.get("mustCover"))}
    if not built_in:
        result["createdAt"] = current.get("createdAt") or standard.get("createdAt") or iso_string(now())
    return result


def products(value):
    stored = get_setting("products")
    types = build_collateral_catalog(get_setting("collateral"))["types"]
    loans = build_loan_types(get_setting("loanTypes"))
    partners = get_setting("partners").get("list") or []
    result = {}
    for id, entry in value.items():
        if id not in ("personal", "business") and not ID.fullmatch(id):
            raise ValueError(f'"{id}" can’t be a product id: use lower-case letters, numbers and dashes.')
        if id.startswith("match-"):
            raise ValueError('Product ids can’t start with "match-": it is kept for “we’ll match you” applications.')
        current = obj(stored.get(id))
        if js_truthy(current.get("deleted")):
            raise ValueError(f'The product "{id}" was deleted. Give a new product another id.')
        result[id] = product(id, obj(entry), current, types, loans, partners)
    if not any(entry["enabled"] for entry in build_products({**stored, **result})):
        raise ValueError("Keep at least one loan product switched on.")
    return result


VALIDATORS = {"partners": partners, "branches": branches, "collateral": collateral, "loanTypes": loan_types, "products": products}
