"""The credit department's rules for buyouts, consolidation and non-performing accounts, and their versions
(docs/loan-buyouts.md).

The rules in force are one setting, `loanPurposes`. Its defaults live here, not with Node's exported ones, and
GET /settings doesn't list it: Node has no such setting. Nobody puts rules in force alone: saving makes a draft, and
somebody else approves it. Switching the feature on is a third, separate step (activation.py).

A case keeps the version it was filed under (`application_purposes.policy_version`), so a change of rules never
alters a case already being worked. OPERATIONAL sections are the exception: how the LMS is reached, who is reminded
and what a message says are about running the system, not about credit, and always come from the rules in force."""
import copy
import math
import re

from django.db import transaction

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.json import camelize, dumps
from core.rbac import require_user
from core.roles import list_roles
from core.security._js import js_truthy
from core.settings_store import get_setting, merge_deep, set_setting
from staff.db import execute, fetch_all, fetch_one, now
from staff.inputs import text
from staff.views.users import js_to_number
from integrations.effective import products_in_force
from .products import obj

SETTING = "loanPurposes"
NORMAL, CLEARANCE, NPA_BUYOUT, TOP_UP = "NORMAL_LOAN", "NON_PERFORMING_ACCOUNT_CLEARANCE", "NON_PERFORMING_ACCOUNT_BUYOUT", "BUYOUT_WITH_TOPUP"
INTERNAL, EXTERNAL, CONSOLIDATION = "INTERNAL_LOAN_BUYOUT", "EXTERNAL_LOAN_BUYOUT", "LOAN_CONSOLIDATION"
PURPOSE_KEYS = (INTERNAL, EXTERNAL, TOP_UP, CONSOLIDATION, CLEARANCE, NPA_BUYOUT)
PURPOSES = {
    NORMAL: {"label": "New loan", "description": "A loan paid to the applicant."},
    INTERNAL: {"label": "Settle a loan you have with us", "description": "The new loan settles one or more loans you already have with us."},
    EXTERNAL: {"label": "Settle a loan you have elsewhere", "description": "The new loan settles loans at other institutions. We pay the institution, not you."},
    TOP_UP: {"label": "Settle loans and borrow more", "description": "The new loan settles the loans you choose first. What is left after that and any charges is paid to you."},
    CONSOLIDATION: {"label": "Combine several loans into one", "description": "The new loan settles several loans, with us or elsewhere, and leaves one loan to repay."},
    CLEARANCE: {"label": "Apply with a clearance letter", "description": "For someone whose credit report still shows an account they have settled. The letter is checked with the institution that issued it."},
    NPA_BUYOUT: {"label": "Settle a non-performing account", "description": "The new loan settles an account your credit report shows as non-performing. It needs an extra risk assessment."},
}
CATEGORIES = ("delinquent", "non_performing", "written_off", "restructured")
# What a reported account means for the case: not followed at all, shown to the officer, cleared by a letter or an
# officer's assessment, cleared by a letter alone, or a bar to approval. None of them rejects anybody by itself.
TREATMENTS = ("ignore", "flag", "clear", "letter", "refuse")
FILE_TYPES = ("application/pdf", "image/jpeg", "image/png")
UPLOAD_LIMIT_KB = 4608  # configuration/upload.py's own limit, which a policy can lower but not raise
OPERATIONAL = ("enabled", "suspended", "lms", "notices", "reminders")
# What the applicant is told, and what can be put into each: (label, headline, message, placeholders).
NOTICES = {
    "quotationVerified": ("Quotation verified", "Your settlement quotation is verified", "We confirmed the settlement amount with {institution}. Your application continues as usual.", ("institution",)),
    "quotationRejected": ("Quotation rejected", "We couldn’t accept your settlement quotation", "Send us a new settlement quotation from {institution}.", ("institution",)),
    "quotationMoreInformation": ("More needed on a quotation", "We need more about your settlement quotation", "Send us a clearer or more complete settlement quotation from {institution}.", ("institution",)),
    "quotationExpired": ("Quotation expired", "Your settlement quotation has expired", "Send us an up-to-date settlement quotation from {institution}.", ("institution",)),
    "letterVerified": ("Clearance letter verified", "Your clearance letter is verified", "We confirmed your clearance letter for {institution}. Your application continues as usual: this isn’t an approval.", ("institution",)),
    "letterRejected": ("Clearance letter rejected", "We couldn’t accept your clearance letter", "Send us a new clearance letter for {institution}.", ("institution",)),
    "letterMoreInformation": ("More needed on a letter", "We need more about your clearance letter", "Send us a clearer or more complete clearance letter for {institution}.", ("institution",)),
    "letterExpired": ("Clearance letter too old", "Your clearance letter is too old", "Send us a recent clearance letter for {institution}.", ("institution",)),
    "accountsFound": ("Accounts on the credit report", "Your credit report needs a clearance letter", "It shows accounts that aren’t up to date: {accounts}. If you have settled them, send us the clearance letters. Your application stays open meanwhile.", ("accounts",)),
    "settlementStarted": ("Settlement started", "We are settling your loan", "We have started paying {institution} to settle your loan. We will tell you once they confirm it.", ("institution", "amount")),
    "settlementConfirmed": ("Settlement confirmed", "Your loan has been settled", "{institution} has received {amount} for your loan.", ("institution", "amount")),
    "paymentProblem": ("Payment failed or came back", "A payment for your loan is delayed", "The payment to {institution} didn’t go through. We are following it up and will tell you when it is done.", ("institution",)),
    "topUpPaid": ("Top-up paid", "Your top-up has been paid", "We have paid you {amount}, what was left of your loan after settling the loans you chose and any charges.", ("amount",)),
    "answerNeeded": ("Your answer is needed", "The amount you will receive has changed", "A settlement amount changed after your loan was approved, so you would now receive {amount} instead of {before}. Sign in to accept or refuse this. Nothing is paid until you answer.", ("amount", "before")),
    "reminder": ("Reminder", "We are still waiting for something from you", "{needed}", ("needed",)),
}
# Each is a starting point for the credit department to confirm: docs/LOAN_BUYOUT_OUTSTANDING_DECISIONS.md lists them.
DEFAULTS = {
    "enabled": False,
    "purposes": {key: {"enabled": True, "products": [], "approverRoles": [], "documents": []} for key in PURPOSE_KEYS},
    "buyouts": {"maximumLoans": 5, "maximumInternalLoans": None, "maximumExternalLoans": None, "quotationDays": 30, "verificationDays": 30, "surplusAllowance": 100, "maximumTopUp": None, "maximumTopUpShare": None,
        "requireCreditorConfirmation": True},
    "consolidation": {"minimumLoans": 2, "allowTopUp": False},
    "affordability": {"provisionalTreatment": "none", "commitmentsFrom": "stated"},
    "nonPerforming": {"treatment": {"delinquent": "ignore", "non_performing": "clear", "written_off": "clear", "restructured": "clear"}, "products": {}, "minimumBalance": 0, "delinquentAfterDays": 30, "assessBuyouts": True,
        "automaticDecline": "manual_review"},
    "clearanceLetters": {"validityDays": 90, "requireIssuerConfirmation": True, "maximumFileKb": UPLOAD_LIMIT_KB, "fileTypes": list(FILE_TYPES)},
    "settlements": {"startWithinDays": 10, "confirmWithinDays": 5, "separateReconciler": False, "reapprovalRoles": []},
    "lms": {"loansMethod": "", "balanceMethod": "", "sendSplit": False, "bookBeforeTopUp": "when_connected", "manualBooking": True},
    "notices": {key: {"enabled": True, "headline": headline, "body": words} for key, (_, headline, words, _) in NOTICES.items()},
    "reminders": {"applicantEveryDays": None, "applicantMost": 3, "staffAfterDays": None, "escalateAfterDays": None, "escalateToRoles": []},
}


# ---------------------------------------------------------------------------
# The rules in force, and the ones a case keeps
# ---------------------------------------------------------------------------


def over_defaults(value):
    return merge_deep(copy.deepcopy(DEFAULTS), value)


def get_policy():
    return over_defaults(get_setting(SETTING))


def switched_on(policy=None):
    """Whether new applications can use any of this. A suspension (activation.py) counts as off."""
    policy = policy or get_policy()
    return js_truthy(policy.get("enabled")) and not policy.get("suspended")


def credit_rules(policy):
    return {key: policy[key] for key in DEFAULTS if key not in OPERATIONAL}


def saved_version(status):
    return camelize(fetch_one("SELECT * FROM loan_policy_versions WHERE status=%s", [status]))


def approved(version):
    """Whether one person wrote these rules and another approved them. The starting values were approved by nobody."""
    return bool(version and version["decidedBy"] and version["decidedBy"] != version["createdBy"])


def current_version(actor=None):
    """The number of the version in force. Rules put in the setting some other way (an import, or a database from
    before versions) are given one here, so a case never points at rules that weren't the ones used."""
    policy = get_policy()

    def in_force():
        found = saved_version("current")
        return found["version"] if found and credit_rules(over_defaults(found["policy"])) == credit_rules(policy) else None

    version = in_force()
    if version:
        return version
    rules = {key: policy[key] for key in DEFAULTS if key != "enabled"}
    with transaction.atomic():
        one_at_a_time()
        version = in_force()  # somebody else may have just given them one
        if version:
            return version
        execute("UPDATE loan_policy_versions SET status='replaced' WHERE status='current'")
        return fetch_one("INSERT INTO loan_policy_versions (status, policy, note, created_by, created_by_name) VALUES ('current', %s::jsonb, 'Found in force', %s, %s) RETURNING version",
            [dumps(rules), obj(actor).get("id"), obj(actor).get("name") or "System"])["version"]


def one_at_a_time():
    """Holds every other change of the versions until this transaction ends."""
    fetch_one("SELECT pg_advisory_xact_lock(hashtextextended('los:loan-policy', 0))::text AS held")


def policy_of(application_id):
    """The rules one case is judged by: the version it was filed under, with today's operational sections."""
    found, policy = fetch_one("SELECT v.policy FROM application_purposes p JOIN loan_policy_versions v ON v.version=p.policy_version WHERE p.application_id=%s", [application_id]), get_policy()
    return {**policy, **credit_rules(over_defaults(camelize(found)["policy"]))} if found else policy


def treatment_of_category(policy, product_id, category):
    """What an account of this category means for a loan of this product."""
    rules = policy["nonPerforming"]
    return obj(rules["products"].get(product_id)).get(category) or rules["treatment"].get(category, "ignore")


# ---------------------------------------------------------------------------
# Checking what is saved
# ---------------------------------------------------------------------------


def chosen(values, label, allowed, *, some=True):
    kept = [entry for entry in allowed if isinstance(values, list) and entry in values]
    if some and not kept or not isinstance(values, list) or len(kept) != len(set(map(str, values))):
        raise ValueError(f"{label}: choose from {', '.join(allowed)}.")
    return kept


def word(value, label, allowed):
    if value not in allowed:
        raise ValueError(f"{label}: choose {' or '.join(allowed)}.")
    return value


def check_purpose(key, entry, products, deciders):
    label, entry = PURPOSES[key]["label"], obj(entry)
    wanted, documents = (entry.get(name) if isinstance(entry.get(name), list) else [] for name in ("products", "documents"))
    if any(id not in products for id in wanted):
        raise ValueError(f"{label}: choose from this workspace’s loan products.")
    documents = [name for name in (text(name, 80) for name in documents) if name]
    if len(documents) > 5 or len(set(map(str.lower, documents))) < len(documents):
        raise ValueError(f"{label}: ask for up to five different documents.")
    return {"enabled": entry.get("enabled") is not False, "products": list(dict.fromkeys(wanted)), "approverRoles": chosen(entry.get("approverRoles") or [], f"{label}, who approves", deciders, some=False), "documents": documents}


def check_treatments(values, label):
    return {category: word(values[category], f"{label}, {category.replace('_', '-')} accounts", TREATMENTS) for category in CATEGORIES if values.get(category)}


def check_notice(key, entry):
    label, _, _, allowed = NOTICES[key]
    entry = obj(entry)
    written = {"headline": text(entry.get("headline"), 120), "body": text(entry.get("body"), 800)}
    if not all(written.values()):
        raise ValueError(f"{label}: write a headline and a message.")
    whole = " ".join(written.values())
    wrong = next((used for used in re.findall(r"\{([^{}]*)\}", whole) if used not in allowed), None)
    if wrong is not None:
        raise ValueError(f"{label}: {{{wrong}}} can’t be filled in. Use {', '.join('{' + name + '}' for name in allowed)}.")
    if re.search(r"[{}]", re.sub(r"\{[^{}]*\}", "", whole)):
        raise ValueError(f"{label}: a curly bracket is missing its pair.")
    return {"enabled": entry.get("enabled") is not False, **written}


def validate(value):
    """The rules as saved: `value` over the ones in force, every field checked."""
    policy = get_policy()
    given = merge_deep(policy, value)
    buyouts, consolidation, affordability, accounts, letters, settlements, lms, notices, reminders = (obj(given.get(key)) for key in list(DEFAULTS)[2:])

    def number(section, key, label, low, high, *, whole=True, optional=False):
        raw = section.get(key)
        if optional and (raw is None or raw == ""):
            return None
        amount = js_to_number(raw) if raw is not None and raw != "" and not isinstance(raw, bool) else math.nan
        if not math.isfinite(amount) or not low <= amount <= high or whole and not float(amount).is_integer():
            raise ValueError(f"{label} must be {'a whole number ' if whole else ''}between {low} and {high}.")
        return int(amount) if whole else amount

    def method(key, label):
        path = text(lms.get(key), 200)
        if path and not re.fullmatch(r"/[^/\\\s][^\\\s]*", path):
            raise ValueError(f"{label} is a path on the LMS address, starting with /.")
        return path

    products, roles = {product["id"] for product in products_in_force()}, list_roles()
    deciders, staff = [role["key"] for role in roles if "cases.decide" in role["permissions"]], [role["key"] for role in roles if role["key"] != "customer"]
    sent = obj(obj(value).get("nonPerforming"))  # sent whole, so a product left out of it loses its own rules
    by_product = {id: obj(values) for id, values in obj((sent if "products" in sent else accounts).get("products")).items() if obj(values)}
    if any(id not in products for id in by_product):
        raise ValueError("Accounts by product: choose from this workspace’s loan products.")
    most, fewest = number(buyouts, "maximumLoans", "The most loans one application settles", 1, 20), number(consolidation, "minimumLoans", "The fewest loans a consolidation settles", 2, 20)
    if fewest > most:
        raise ValueError("A consolidation can’t need more loans than one application can settle.")
    return {
        "enabled": js_truthy(policy.get("enabled")),
        "purposes": {key: check_purpose(key, obj(given.get("purposes")).get(key), products, deciders) for key in PURPOSE_KEYS},
        "buyouts": {"maximumLoans": most, "maximumInternalLoans": number(buyouts, "maximumInternalLoans", "The most loans of our own", 1, 20, optional=True),
            "maximumExternalLoans": number(buyouts, "maximumExternalLoans", "The most loans at other institutions", 1, 20, optional=True),
            "quotationDays": number(buyouts, "quotationDays", "The days a quotation without an expiry date is good for", 1, 180),
            "verificationDays": number(buyouts, "verificationDays", "The days verified figures are good for", 1, 365, optional=True),
            "surplusAllowance": number(buyouts, "surplusAllowance", "The amount a buyout may leave over", 0, 10000, whole=False),
            "maximumTopUp": number(buyouts, "maximumTopUp", "The largest top-up", 1, 1e9, whole=False, optional=True),
            "maximumTopUpShare": number(buyouts, "maximumTopUpShare", "The largest top-up as a percentage of the loan", 1, 100, optional=True),
            "requireCreditorConfirmation": buyouts.get("requireCreditorConfirmation") is not False},
        "consolidation": {"minimumLoans": fewest, "allowTopUp": consolidation.get("allowTopUp") is True},
        "affordability": {"provisionalTreatment": word(affordability.get("provisionalTreatment"), "Commitments being settled", ("none", "after_verification")),
            "commitmentsFrom": word(affordability.get("commitmentsFrom"), "Where commitments come from", ("stated", "higher_of_stated_and_bureau"))},
        "nonPerforming": {"treatment": check_treatments(obj(accounts.get("treatment")), "Treatment"), "products": {id: check_treatments(values, f"Treatment for {id}") for id, values in by_product.items()},
            "minimumBalance": number(accounts, "minimumBalance", "The smallest balance that counts", 0, 1e9, whole=False),
            "delinquentAfterDays": number(accounts, "delinquentAfterDays", "The days in arrears that make an account delinquent", 1, 365),
            "assessBuyouts": accounts.get("assessBuyouts") is not False, "automaticDecline": word(accounts.get("automaticDecline"), "Automatic decline", ("manual_review", "as_usual"))},
        "clearanceLetters": {"validityDays": number(letters, "validityDays", "The days a clearance letter is good for", 1, 3650, optional=True), "requireIssuerConfirmation": letters.get("requireIssuerConfirmation") is not False,
            "maximumFileKb": number(letters, "maximumFileKb", "The largest clearance letter, in KB", 50, UPLOAD_LIMIT_KB), "fileTypes": chosen(letters.get("fileTypes"), "Clearance letter files", FILE_TYPES)},
        "settlements": {"startWithinDays": number(settlements, "startWithinDays", "The days to start paying a creditor", 1, 180), "confirmWithinDays": number(settlements, "confirmWithinDays", "The days to confirm a payment", 1, 180),
            "separateReconciler": settlements.get("separateReconciler") is True, "reapprovalRoles": chosen(settlements.get("reapprovalRoles") or [], "Who approves a changed split", deciders, some=False)},
        "lms": {"loansMethod": method("loansMethod", "The method that lists a borrower’s loans"), "balanceMethod": method("balanceMethod", "The method that gives a loan’s balance"), "sendSplit": lms.get("sendSplit") is True,
            "bookBeforeTopUp": word(lms.get("bookBeforeTopUp"), "Booking before the top-up", ("when_connected", "always", "never")), "manualBooking": lms.get("manualBooking") is not False},
        "notices": {key: check_notice(key, notices.get(key)) for key in NOTICES},
        "reminders": {"applicantEveryDays": number(reminders, "applicantEveryDays", "The days between reminders to the applicant", 1, 60, optional=True), "applicantMost": number(reminders, "applicantMost", "The most reminders to the applicant", 1, 20),
            "staffAfterDays": number(reminders, "staffAfterDays", "The days before staff are reminded", 1, 60, optional=True), "escalateAfterDays": number(reminders, "escalateAfterDays", "The days before a case is escalated", 1, 90, optional=True),
            "escalateToRoles": chosen(reminders.get("escalateToRoles") or [], "Who a case is escalated to", staff, some=False)},
    }


# ---------------------------------------------------------------------------
# Drafts and approval
# ---------------------------------------------------------------------------


def version_meta(row):
    return {key: row[key] for key in ("version", "status", "note", "createdBy", "createdByName", "createdAt", "decidedByName", "decidedAt", "decisionNote")}


def overview():
    """Everything the settings page shows: the rules in force, the draft waiting for approval and the history."""
    policy, draft = get_policy(), saved_version("draft")
    versions = [camelize(row) for row in fetch_all("SELECT * FROM loan_policy_versions ORDER BY version DESC LIMIT 50")]
    cases = fetch_all("""SELECT p.policy_version AS version, count(*)::int AS cases FROM application_purposes p JOIN applications a ON a.id=p.application_id
        WHERE a.status NOT IN ('declined','withdrawn','expired','disbursed') AND p.policy_version IS NOT NULL GROUP BY 1 ORDER BY 1""")
    return {SETTING: {key: policy[key] for key in DEFAULTS}, "enabled": switched_on(policy), "suspended": policy.get("suspended") or None, "current": next((version_meta(row) for row in versions if row["status"] == "current"), None),
        "draft": {**version_meta(draft), "policy": {**over_defaults(draft["policy"]), "enabled": policy["enabled"]}, "changes": changes_between(policy, draft["policy"])} if draft else None,
        "versions": [version_meta(row) for row in versions], "openCases": cases, "operational": ["lms", "notices", "reminders"],
        "noticeFields": {key: {"label": label, "placeholders": list(allowed)} for key, (label, _, _, allowed) in NOTICES.items()}}


def changes_between(before, after):
    """Each field that differs, by its path, for the audit trail and for whoever approves it."""
    found = {}

    def walk(old, new, path):
        if isinstance(old, dict) and isinstance(new, dict):
            for key in dict.fromkeys([*old, *new]):
                walk(old.get(key), new.get(key), f"{path}.{key}" if path else key)
        elif old != new:
            found[path] = {"from": old, "to": new}
    walk({key: before.get(key) for key in after}, after, "")
    return found


@documented("GET", "/api/v1/settings/loanPurposes")
def read_policy(request):
    require_user(request, permission="settings.manage")
    return overview()


def save_draft(request, actor, value):
    """PUT /settings/loanPurposes (configuration/settings_views.py): a draft, which changes nothing yet."""
    policy = get_policy()
    if "enabled" in value and value["enabled"] is not js_truthy(policy.get("enabled")):
        fail(400, "Switch this on or off under Activation: it isn’t part of the rules.", "invalid_input")
    try:
        rules = validate({key: entry for key, entry in value.items() if key in DEFAULTS and key != "enabled"})
    except ValueError as error:
        fail(400, str(error), "invalid_input")
    rules.pop("enabled")
    changes = changes_between(policy, rules)
    if not changes and approved(saved_version("current")):  # until then, the starting values can be put forward as they are
        fail(400, "Nothing differs from the rules in force.", "unchanged")
    with transaction.atomic():
        one_at_a_time()
        current_version(actor)  # so the history says what this draft changes
        execute("UPDATE loan_policy_versions SET status='withdrawn', decided_by=%s, decided_by_name=%s, decided_at=%s, decision_note='Replaced by a newer draft' WHERE status='draft'", [actor["id"], actor["name"], now()])
        row = fetch_one("INSERT INTO loan_policy_versions (policy, note, created_by, created_by_name) VALUES (%s::jsonb, %s, %s, %s) RETURNING version", [dumps(rules), text(value.get("note"), 500) or None, actor["id"], actor["name"]])
        record_audit(request=request, actor=actor, action="settings.loan_policy_drafted", entity_type="setting", entity_id=SETTING, detail={"version": row["version"], "changes": changes})
    return overview()


@documented("POST", "/api/v1/settings/loanPurposes/versions/{version}/decision")
def decide_version(request, version):
    """Approves or rejects the draft. Its author can't approve it, whatever their role."""
    actor, value = require_user(request, permission="settings.manage"), body(request)
    decision, why = value.get("decision"), text(value.get("note"), 1000)
    if decision not in ("approve", "reject"):
        fail(400, "Choose approve or reject.", "invalid_input")
    if len(why) < 3:
        fail(400, "Say who authorised these rules, or why they are rejected.", "reason_required")
    with transaction.atomic():
        one_at_a_time()
        draft = camelize(fetch_one("SELECT * FROM loan_policy_versions WHERE version=%s AND status='draft' FOR UPDATE", [int(version)])) if re.fullmatch(r"[0-9]{1,9}", version) else None
        if not draft:
            fail(409, "That version isn’t waiting for approval. Refresh the page.", "stale")
        if decision == "approve" and draft["createdBy"] == actor["id"]:
            fail(403, "A different person must approve these rules: you wrote them.", "four_eyes")
        changes = {}
        if decision == "approve":
            try:
                rules = validate(draft["policy"])  # products and roles may have changed since it was written
            except ValueError as error:
                fail(409, f"This draft no longer fits the workspace. {error}", "invalid_input")
            policy = get_policy()
            changes = changes_between(policy, {key: entry for key, entry in rules.items() if key != "enabled"})
            execute("UPDATE loan_policy_versions SET status='replaced' WHERE status='current'")
            replace_setting({**rules, "suspended": policy.get("suspended")}, actor)
        execute("UPDATE loan_policy_versions SET status=%s, decided_by=%s, decided_by_name=%s, decided_at=%s, decision_note=%s WHERE version=%s", ["current" if decision == "approve" else "rejected", actor["id"], actor["name"], now(), why, draft["version"]])
        record_audit(request=request, actor=actor, action="settings.loan_policy_approved" if decision == "approve" else "settings.loan_policy_rejected", entity_type="setting", entity_id=SETTING,
            detail={"version": draft["version"], "note": why, "writtenBy": draft["createdByName"], **({"changes": changes} if changes else {})})
    return overview()


def replace_setting(value, actor):
    """The stored setting becomes exactly this. `set_setting` merges, which would keep a product taken out of a rule."""
    execute("DELETE FROM settings WHERE key=%s", [SETTING])
    set_setting(SETTING, value, actor)


ROUTES = [("GET", "/settings/loanPurposes", read_policy), ("POST", "/settings/loanPurposes/versions/:version/decision", decide_version)]
