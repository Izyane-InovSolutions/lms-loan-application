"""Versioned credit policy on existing tables (api/_lib/prescreen/rulesets.js).

Published reads are read-only. The legacy product-minimum upgrade runs at setup (#3).
"""
import copy

from django.db import connection, transaction

from core.json import dumps
from core.security._js import js_string
from core.settings_store import merge_deep, setting_default
from staff.db import execute, fetch_all, fetch_one, now
from .eligibility import format_number
from .policy import count_policy_rules, flatten_policies, is_eligibility_rule, rules_to_policies, vocabulary
from .product_eligibility import policy_eligibility_rules, ruleset_eligibility
from .products import build_products, obj

COLUMNS = '''id, version, status, rules, note, created_by AS "createdBy", published_by AS "publishedBy",
    published_at AS "publishedAt", created_at AS "createdAt", updated_at AS "updatedAt"'''


def get_published_ruleset():
    row = fetch_one(f"SELECT {COLUMNS} FROM rulesets WHERE status = 'published' ORDER BY version DESC LIMIT 1")
    if row is None:
        raise RuntimeError("Credit policy defaults are missing. Run manage.py migrate or ensure_defaults.")
    return row


def eligibility_rules(ruleset):
    stored = obj(ruleset).get("rules")
    return ruleset_eligibility(stored) + policy_eligibility_rules(rules_to_policies(stored))


def flat_rules(ruleset):
    return flatten_policies(rules_to_policies(obj(ruleset).get("rules")))


def get_draft_ruleset():
    return fetch_one(f"SELECT {COLUMNS} FROM rulesets WHERE status = 'draft' LIMIT 1")


def save_draft_ruleset(rules, note, actor):
    draft = get_draft_ruleset()
    if draft:
        return fetch_one(f"UPDATE rulesets SET rules = %s::jsonb, note = %s, updated_at = %s WHERE id = %s RETURNING {COLUMNS}", [dumps(rules), note, now(), draft["id"]])
    return fetch_one(f"INSERT INTO rulesets (status, rules, note, created_by) VALUES ('draft', %s::jsonb, %s, %s) RETURNING {COLUMNS}", [dumps(rules), note, actor["id"]])


def publish_draft_ruleset(actor, note):
    with transaction.atomic():
        execute("LOCK TABLE rulesets IN SHARE ROW EXCLUSIVE MODE")
        draft = get_draft_ruleset()
        if not draft:
            return None
        maximum = fetch_one("SELECT coalesce(max(version), 0)::int AS max FROM rulesets")["max"]
        stamp = now()
        execute("UPDATE rulesets SET status = 'archived', updated_at = %s WHERE status = 'published'", [stamp])
        return fetch_one(f'''UPDATE rulesets SET status = 'published', version = %s, note = %s, published_by = %s,
            published_at = %s, updated_at = %s WHERE id = %s RETURNING {COLUMNS}''', [maximum + 1, note or draft["note"], actor["id"], stamp, stamp, draft["id"]])


def list_history():
    rows = fetch_all('''SELECT version, status, note, published_at AS "publishedAt", published_by AS "publishedBy", rules
        FROM rulesets WHERE status <> 'draft' ORDER BY version DESC LIMIT 30''')
    return [{**{key: value for key, value in row.items() if key != "rules"}, "policyCount": len(rules_to_policies(row["rules"])), "ruleCount": count_policy_rules(rules_to_policies(row["rules"])), "eligibilityCount": len(ruleset_eligibility(row["rules"]))} for row in rows]


def prepare_rulesets(db=None):
    db = db if db is not None else connection
    with transaction.atomic(using=db.alias):
        execute("LOCK TABLE rulesets IN SHARE ROW EXCLUSIVE MODE", db=db)
        published = fetch_one(f"SELECT {COLUMNS} FROM rulesets WHERE status = 'published' ORDER BY version DESC LIMIT 1", db=db)
        if not published:
            from configuration.defaults import default_rows
            default = default_rows()["ruleset"]
            published = fetch_one(f"INSERT INTO rulesets (version, status, rules, note, published_at) VALUES (1, 'published', %s::jsonb, %s, %s) RETURNING {COLUMNS}", [dumps(default["rules"]), default["note"], now()], db=db)
        saved = fetch_one("SELECT value FROM settings WHERE key = 'products'", db=db)
        stored = merge_deep(setting_default("products"), saved["value"] if saved else {})
        products = [product for product in build_products(stored) if not product["deleted"]]
        policies = rules_to_policies(published["rules"])
        named = {id for rule in flatten_policies(policies) if is_eligibility_rule(rule) for id in rule.get("products") or []}
        minimums, cleared = [], []
        for product in products:
            raw_minimum = obj(product.get("eligibility")).get("minIncome")
            from staff.views.users import js_to_number
            minimum = js_to_number(raw_minimum)
            own = obj(obj(stored.get(product["id"])).get("eligibility"))
            if not minimum and "minIncome" not in own:
                minimum = vocabulary()["formerMinimums"].get(product["id"], 0)
            if minimum > 0 and product["id"] not in named:
                minimums.append((product, minimum))
            if js_to_number(raw_minimum) > 0:
                cleared.append(product)
        if not minimums and not cleared:
            return published
        if minimums:
            bands = {}
            for product, minimum in minimums:
                bands.setdefault((product["form"], minimum), []).append(product["id"])
            updated = copy.deepcopy(policies)
            for (form, minimum), ids in sorted(bands.items(), key=lambda pair: pair[0][1]):
                policy = next((entry for entry in updated if entry.get("product") == form), None)
                if policy is None:
                    policy = {"id": form, "name": "Personal Policy" if form == "personal" else "Business Policy", "product": form, "enabled": True, "rules": []}
                    updated.append(policy)
                policy["rules"].append({"id": f"{policy['id']}min{js_string(minimum)}", "fact": "net_monthly_pay" if form == "personal" else "average_monthly_credits", "operator": "lt", "value": minimum, "outcome": "not_eligible", "products": ids, "message": f"Needs {'net pay of at least' if form == 'personal' else 'monthly revenue of at least'} K{format_number(minimum)} a month.", "enabled": True})
            maximum = fetch_one("SELECT coalesce(max(version), 0)::int AS max FROM rulesets", db=db)["max"]
            stamp = now()
            execute("UPDATE rulesets SET status = 'archived', updated_at = %s WHERE status = 'published'", [stamp], db=db)
            rules = {**(published["rules"] if isinstance(published["rules"], dict) else {}), "policies": updated, "eligibility": ruleset_eligibility(published["rules"])}
            published = fetch_one(f"INSERT INTO rulesets (version, status, rules, note, published_at) VALUES (%s, 'published', %s::jsonb, %s, %s) RETURNING {COLUMNS}", [maximum + 1, dumps(rules), 'Each loan product’s minimum net pay (or monthly revenue) moved into the policies as “Not eligible for…” rules.', stamp], db=db)
        changes = {product["id"]: {"eligibility": {"minIncome": None}} for product in cleared + [product for product, _ in minimums]}
        next_value = merge_deep(stored, changes)
        execute("INSERT INTO settings (key, value, updated_by, updated_at) VALUES ('products', %s::jsonb, NULL, %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_by = NULL, updated_at = EXCLUDED.updated_at", [dumps(next_value), now()], db=db)
        return published
