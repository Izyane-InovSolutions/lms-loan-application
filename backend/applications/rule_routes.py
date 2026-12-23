"""Credit policy editor, simulation and publication (api/_handlers/workflow.js)."""
import math

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.kv import kv
from core.rbac import require_user
from core.settings_store import get_setting
from staff.db import execute, fetch_all, fetch_one
from staff.inputs import text
from staff.views.users import js_to_number
from integrations.effective import products_in_force
from .policy import evaluate_rules, flatten_policies, rules_to_policies, validate_policies, vocabulary
from .product_eligibility import ruleset_eligibility, validate_eligibility_rules
from .products import build_loan_types
from .rulesets import COLUMNS, get_draft_ruleset, get_published_ruleset, list_history, publish_draft_ruleset, save_draft_ruleset


def live_products():
    return [product for product in products_in_force() if not product["deleted"]]


def clean_eligibility(value):
    return validate_eligibility_rules(value, product_ids=[product["id"] for product in live_products()], loan_type_keys=[entry["key"] for entry in build_loan_types(get_setting("loanTypes"))])


def clean_policies(value):
    # Node's process-local generated-id sequence becomes a shared counter; each new id
    # remains unique across workers, and the isolated harness restores it with Redis.
    return validate_policies(value, next_id=lambda: f"p{kv.incr('los:rules:policy-seed')}")


def overview(row, *, published=False):
    result = {"policies": rules_to_policies(row["rules"]), "eligibility": ruleset_eligibility(row["rules"]), "note": row["note"]}
    return {"version": row["version"], **result, "publishedAt": row["publishedAt"]} if published else result


@documented("GET", "/api/v1/rules")
def get_rules(request):
    require_user(request, any_permission=["rules.view", "rules.manage"])
    published, draft = get_published_ruleset(), get_draft_ruleset()
    return {"published": overview(published, published=True), "draft": overview(draft) if draft else None, "history": list_history(),
            "facts": vocabulary()["facts"], "eligibilityFacts": {key: vocabulary()["facts"][key] for key in vocabulary()["eligibilityFacts"]},
            "products": [{key: product[key] for key in ("id", "name", "loanType", "form", "enabled")} for product in live_products()], "loanTypes": build_loan_types(get_setting("loanTypes"))}


@documented("PUT", "/api/v1/rules/draft")
def save_draft(request):
    actor = require_user(request, permission="rules.manage")
    data = body(request)
    try:
        policies = clean_policies(data.get("policies"))
        eligibility = clean_eligibility(data["eligibility"]) if "eligibility" in data else ruleset_eligibility((get_draft_ruleset() or get_published_ruleset())["rules"])
    except Exception as error:
        fail(400, str(error), "invalid_rules")
    draft = save_draft_ruleset({"policies": policies, "eligibility": eligibility}, text(data.get("note"), 300) or None, actor)
    record_audit(request=request, actor=actor, action="rules.draft_saved", entity_type="ruleset", entity_id=draft["id"], detail={"policies": len(policies), "eligibility": len(eligibility)})
    return {"draft": overview(draft)}


@documented("DELETE", "/api/v1/rules/draft")
def discard_draft(request):
    actor = require_user(request, permission="rules.manage")
    draft = get_draft_ruleset()
    if draft:
        execute("DELETE FROM rulesets WHERE id = %s", [draft["id"]])
        record_audit(request=request, actor=actor, action="rules.draft_discarded", entity_type="ruleset", entity_id=draft["id"])
    return {"ok": True}


@documented("GET", "/api/v1/rules/versions")
def list_versions(request):
    require_user(request, any_permission=["rules.view", "rules.manage"])
    rows = fetch_all(f"SELECT {COLUMNS} FROM rulesets WHERE status <> 'draft' ORDER BY version DESC LIMIT 30")
    return {"versions": [{"version": row["version"], "status": row["status"], "note": row["note"], "publishedAt": row["publishedAt"], "policies": rules_to_policies(row["rules"]), "eligibility": ruleset_eligibility(row["rules"])} for row in rows]}


@documented("POST", "/api/v1/rules/restore")
def restore(request):
    actor = require_user(request, permission="rules.manage")
    version = js_to_number(body(request).get("version"))
    if not math.isfinite(version) or not version.is_integer():
        fail(400, "Choose a version to restore.", "invalid_version")
    row = fetch_one(f"SELECT {COLUMNS} FROM rulesets WHERE version = %s LIMIT 1", [int(version)])
    if not row:
        fail(404, "That version does not exist.", "not_found")
    try:
        policies, eligibility = clean_policies(rules_to_policies(row["rules"])), clean_eligibility(ruleset_eligibility(row["rules"]))
    except Exception as error:
        fail(400, str(error), "invalid_rules")
    draft = save_draft_ruleset({"policies": policies, "eligibility": eligibility}, f"Restored from version {int(version)}", actor)
    record_audit(request=request, actor=actor, action="rules.version_restored", entity_type="ruleset", entity_id=draft["id"], detail={"fromVersion": int(version), "policies": len(policies)})
    return {"draft": overview(draft)}


@documented("POST", "/api/v1/rules/simulate")
def simulate(request):
    require_user(request, permission="rules.manage")
    try:
        rules = flatten_policies(clean_policies(body(request).get("policies")))
    except Exception as error:
        fail(400, str(error), "invalid_rules")
    rows = fetch_all('''SELECT a.id, a.reference, a.applicant_name AS "applicantName", a.loan_type AS "loanType", p.facts, p.outcome
        FROM prescreens p INNER JOIN applications a ON a.id = p.application_id ORDER BY a.submitted_at DESC LIMIT 300''')
    current, proposed, changed, firing = {"pass": 0, "refer": 0, "decline": 0}, {"pass": 0, "refer": 0, "decline": 0}, [], {}
    for row in rows:
        next_result = evaluate_rules(rules, row["facts"], row["loanType"])
        current[row["outcome"]] += 1
        proposed[next_result["outcome"]] += 1
        for result in next_result["results"]:
            if result["state"] == "fired":
                firing[result["id"]] = firing.get(result["id"], 0) + 1
        if next_result["outcome"] != row["outcome"]:
            changed.append({"id": row["id"], "reference": row["reference"], "applicantName": row["applicantName"], "from": row["outcome"], "to": next_result["outcome"]})
    return {"sample": len(rows), "current": current, "proposed": proposed, "changed": changed[:50], "changedCount": len(changed), "firing": firing}


@documented("POST", "/api/v1/rules/publish")
def publish(request):
    actor = require_user(request, permission="rules.manage")
    published = publish_draft_ruleset(actor, text(body(request).get("note"), 300) or None)
    if not published:
        fail(400, "There is no draft to publish.", "no_draft")
    record_audit(request=request, actor=actor, action="rules.published", entity_type="ruleset", entity_id=published["id"], detail={"version": published["version"]})
    return {"published": published}


ROUTES = [("GET", "/rules", get_rules), ("GET", "/rules/versions", list_versions), ("POST", "/rules/restore", restore),
          ("PUT", "/rules/draft", save_draft), ("DELETE", "/rules/draft", discard_draft), ("POST", "/rules/simulate", simulate), ("POST", "/rules/publish", publish)]
