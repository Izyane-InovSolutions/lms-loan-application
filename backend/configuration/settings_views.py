"""Settings writes ported in batch 1. Further validators are added with their modules."""
import re
import os

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.rbac import require_user
from core.roles import list_roles
from core.security._js import js_string, js_trim
from core.settings_store import get_public_setting, get_setting, set_setting, setting_keys
from staff.inputs import email, text
from .branding import normalise_theme
from .kyc_settings import validate as validate_kyc
from .documents import validate_kinds
from .connection_validators import VALIDATORS as CONNECTION_VALIDATORS
from .connection_validators import MISSING, number
from .stages import validate as validate_stages
from .catalogue_validators import VALIDATORS as CATALOGUE_VALIDATORS
from core.security._js import js_truthy
from .legal import get_published_legal, is_placeholder
from applications.loan_policy import SETTING as LOAN_PURPOSES, save_draft as save_loan_policy
from integrations.sources import check_settings
from staff.integrations import describe_ai, describe_crb, describe_lms, sms_configured


@documented("GET", "/api/v1/settings")
def read(request):
    require_user(request, permission="settings.manage")
    zra = get_setting("zra")
    stored = bool(zra.get("enabled"))
    zra_values = [zra.get(key) for key in ("baseUrl", "apiKey", "username", "password")] if stored else [os.environ.get(key, "").strip() if key in ("ZRA_BASE_URL", "ZRA_USERNAME") else os.environ.get(key, "") for key in ("ZRA_BASE_URL", "ZRA_API_KEY", "ZRA_USERNAME", "ZRA_PASSWORD")]
    return {"settings": {key: get_public_setting(key) for key in setting_keys()},
            "integrations": {
                "lms": describe_lms(), "zra": {"source": "database" if stored else "environment", "configured": all(zra_values)},
                "crb": describe_crb(), "ai": describe_ai(), "geocoder": os.environ.get("GEOCODER", "").strip() or None,
                "sms": sms_configured(), "email": bool(os.environ.get("EMAIL_HOST") and os.environ.get("EMAIL_HOST_USER")),
                "secretsKey": bool(os.environ.get("LOS_SECRETS_KEY", "").strip()), "virusScan": bool(os.environ.get("CLAMAV_HOST", "").strip()),
            }, "legalPlaceholders": {kind: is_placeholder(get_published_legal(kind)) for kind in ("terms", "privacy")}}


@documented("GET", "/api/v1/stages")
def stages_for_staff(request):
    require_user(request, staff=True)
    return {"stages": get_setting("stages"), "requireAcceptance": get_setting("offers")["requireAcceptance"]}


def security(value):
    known = {role["key"] for role in list_roles()}
    entries = value.get("requireTwoFactorRoles")
    # Repetitions are deliberately preserved, as in Node (owner decision pending).
    return {"requireTwoFactorRoles": [role for role in entries if isinstance(role, str) and role in known] if isinstance(entries, list) else []}


def branding(value):
    result = {}
    if "name" in value:
        result["name"] = re.sub(r"\s+", " ", text(value["name"], 60))
        if len(result["name"].encode("utf-16-le", errors="surrogatepass")) // 2 < 2:
            raise ValueError("Give the product a name of at least two characters.")
    if "email" in value:
        result["email"] = text(value["email"], 120)
        if result["email"] and not email(result["email"]):
            raise ValueError("The letterhead email address doesn’t look right.")
    for key, limit in (("address", 200), ("phone", 40), ("website", 120)):
        if key in value:
            result[key] = text(value[key], limit)
    if "colour" in value and not re.fullmatch(r"#[0-9a-f]{6}", js_trim(js_string(value["colour"])), re.I):
        raise ValueError("Give the accent colour as a hex value, like #1b4f72.")
    theme = normalise_theme({**value, "colour": js_trim(js_string(value["colour"]))} if "colour" in value else value)
    result.update({key: theme[key] for key in ("colour", "sidebar", "radius", "font") if key in value})
    return result


def customer_options(value):
    return {key: value.get(key) is not False for key in ("helpWithFinishing", "verifyAtStart", "prefillFromLastLoan", "assistedConsentCode")}


def lms(value):
    if value.get("syncOn") not in ("submit", "approval"):
        raise ValueError("Choose when to send applications to the LMS.")
    return {"syncOn": value["syncOn"], "sendPrescreen": js_truthy(value.get("sendPrescreen"))}


def workflow(value):
    return {"requireSecondApproval": js_truthy(value.get("requireSecondApproval")), "requireLegalReview": value.get("requireLegalReview") is not False,
            "requireValuation": value.get("requireValuation") is not False,
            "slaDays": number(value.get("slaDays", MISSING), minimum=1, maximum=60, label="The target days")}


def offers(value):
    return {"requireAcceptance": js_truthy(value.get("requireAcceptance")), "requireSignature": value.get("requireSignature") is not False,
            "expiryDays": number(value.get("expiryDays", MISSING), minimum=1, maximum=90, label="The offer period")}


VALIDATORS = {**CONNECTION_VALIDATORS, **CATALOGUE_VALIDATORS, "security": security, "branding": branding, "customerOptions": customer_options,
              "kyc": validate_kyc, "documents": validate_kinds, "workflow": workflow, "offers": offers, "lms": lms, "stages": validate_stages}


@documented("PUT", "/api/v1/settings/{key}")
def save(request, key):
    actor = require_user(request, permission="settings.manage")
    if key == LOAN_PURPOSES:  # a draft, which somebody else approves
        return save_loan_policy(request, actor, body(request))
    validate = VALIDATORS.get(key)
    from accounts.auth import features
    if validate is None or (key == "retention" and not features()["retentionSettings"]):
        fail(404, "Unknown setting.", "not_found")
    if key == "branches" and actor["role"] != "admin":
        fail(403, "Only an administrator can change the branches.", "forbidden")
    data = body(request)
    if key == "products" and isinstance(data, (str, list)):
        data = {str(index): entry for index, entry in enumerate(data)}
    try:
        value = validate(data if isinstance(data, dict) else {})
    except Exception as error:
        fail(400, str(error), "invalid_input")
    check_settings(key, value)
    before = get_public_setting(key)
    try:
        saved = set_setting(key, value, actor)
    except Exception as error:
        fail(400, str(error), "cannot_save")
    if key in ("workflow", "offers", "stages", "lms"):
        from workflow.versions import regenerate_legacy_workflow
        regenerate_legacy_workflow(actor)
    if key == "documents":
        from .templates import prepare_templates
        prepare_templates()
    record_audit(request=request, actor=actor, action="settings.updated", entity_type="setting", entity_id=key, detail={"before": before, "after": saved})
    return {key: saved}


@documented("DELETE", "/api/v1/settings/products/{id}")
def delete_product(request, id):
    from applications.products import build_products
    from staff.db import fetch_one
    actor = require_user(request, permission="settings.manage")
    stored = get_setting("products")
    product = next((entry for entry in build_products(stored) if not entry["deleted"] and entry["id"] == id), None)
    if not product:
        fail(404, "That loan product doesn’t exist.", "not_found")
    used = fetch_one("SELECT count(*)::int AS count FROM applications WHERE product_id = %s OR (product_id IS NULL AND loan_type = %s AND %s)", [id, id, id in ("personal", "business")])["count"]
    next_value = {**(stored.get(id) or {}), "deleted": True, "enabled": False} if used else None
    if not any(entry["enabled"] for entry in build_products({**stored, id: next_value})):
        fail(400, "Keep at least one loan product switched on. Switch another on before deleting this one.", "invalid_input")
    saved = set_setting("products", {id: next_value}, actor)
    record_audit(request=request, actor=actor, action="settings.product_deleted", entity_type="setting", entity_id="products", detail={"id": id, "name": product["name"], "applications": used, "kept": bool(used)})
    return {"products": saved, "kept": bool(used), "applications": used}


ROUTES = [("GET", "/settings", read), ("GET", "/stages", stages_for_staff), ("PUT", "/settings/:key", save), ("DELETE", "/settings/products/:id", delete_product)]
