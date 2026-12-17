"""What a loan is for, and the purposes open to each product (docs/loan-buyouts.md).

The rules are in loan_policy.py. While the feature is off nothing new can be started and every application is taken
exactly as before. What was started while it was on keeps its checks if it is switched off again: they hang on the
case's own rows, not on the switch."""
from core.contract import documented
from core.json import dumps
from core.settings_store import get_setting
from db.models import LOAN_PURPOSES
from staff.db import execute, fetch_one, now
from .loan_policy import CLEARANCE, CONSOLIDATION, EXTERNAL, INTERNAL, NORMAL, NPA_BUYOUT, PURPOSES, SETTING, TOP_UP, current_version, get_policy, switched_on  # noqa: F401 - re-exported
from .products import build_products, obj

# The kinds of loan each purpose settles. One that settles nothing isn't here.
SETTLES = {INTERNAL: ("internal",), EXTERNAL: ("external",), TOP_UP: ("internal", "external"), CONSOLIDATION: ("internal", "external"), NPA_BUYOUT: ("non_performing",)}


def allows_top_up(purpose, policy):
    return purpose == TOP_UP or purpose == CONSOLIDATION and policy["consolidation"]["allowTopUp"]


def purposes_for(product, policy):
    """The purposes open to this product, a normal loan first."""
    if not switched_on(policy):
        return [NORMAL]
    return [key for key in LOAN_PURPOSES if key == NORMAL or obj(policy["purposes"].get(key)).get("enabled") is not False
        and (not policy["purposes"][key].get("products") or product["id"] in policy["purposes"][key]["products"])]


def purpose_row(application_id):
    """What was chosen for this application, or None for one that is simply a normal loan."""
    return fetch_one('SELECT purpose, stated, policy_version AS "policyVersion", set_by AS "setBy", set_by_name AS "setByName", created_at AS "createdAt", updated_at AS "updatedAt" FROM application_purposes WHERE application_id=%s', [application_id])


def purpose_of(application_id):
    return (purpose_row(application_id) or {}).get("purpose") or NORMAL


def save_purpose(application_id, purpose, *, stated=None, actor=None):
    """What the case is for. The rules in force when it is first saved stay with the case (loan_policy.policy_of)."""
    execute("""INSERT INTO application_purposes (application_id, purpose, stated, policy_version, set_by, set_by_name) VALUES (%s, %s, %s::jsonb, %s, %s, %s)
        ON CONFLICT (application_id) DO UPDATE SET purpose=EXCLUDED.purpose, set_by=EXCLUDED.set_by, set_by_name=EXCLUDED.set_by_name, updated_at=%s""",
        [application_id, purpose, dumps(stated or {}), current_version(), obj(actor).get("id"), obj(actor).get("name"), now()])


def keep_policy(application_id):
    """A normal loan with a reported account is judged by the rules in force when the account was found."""
    if not purpose_row(application_id):
        save_purpose(application_id, NORMAL)


@documented("GET", "/api/v1/loan-purposes")
def list_purposes(request):
    """The purposes an applicant can choose for each product, and what each asks for."""
    policy = get_policy()
    products = [product for product in build_products(get_setting("products")) if product["enabled"]]
    letters = policy["clearanceLetters"]
    return {"enabled": switched_on(policy),
        "purposes": [{"key": key, **PURPOSES[key], "settles": list(SETTLES.get(key, ())), "products": [product["id"] for product in products if key in purposes_for(product, policy)]}
            for key in LOAN_PURPOSES if any(key in purposes_for(product, policy) for product in products)],
        "maximumLoans": policy["buyouts"]["maximumLoans"], "minimumConsolidation": policy["consolidation"]["minimumLoans"],
        "topUp": [key for key in LOAN_PURPOSES if allows_top_up(key, policy)], "documents": {key: entry["documents"] for key, entry in policy["purposes"].items() if entry["documents"]},
        "clearanceLetters": {"maximumFileKb": letters["maximumFileKb"], "fileTypes": letters["fileTypes"], "validityDays": letters["validityDays"]}}


ROUTES = [("GET", "/loan-purposes", list_purposes)]
