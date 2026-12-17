"""Public applicant product catalogue (api/_handlers/applications.js listProducts)."""
from accounts.kyc_lib import kyc_availability
from core.contract import documented
from core.security._js import js_truthy
from core.settings_store import get_setting
from staff.integrations import describe_crb, sms_configured
from .products import active_catalog, build_collateral_catalog, build_loan_types, build_products


@documented("GET", "/api/v1/products")
def list_products(request):
    products = [product for product in build_products(get_setting("products")) if product["enabled"]]
    partners = get_setting("partners").get("list") or []
    for product in products:
        pre_approval = product.get("preApproval") or {}
        if js_truthy(pre_approval.get("enabled")):
            partner = next((entry for entry in partners if entry.get("id") == pre_approval.get("partnerId")), {})
            product["preApproval"] = {**pre_approval, "partnerName": partner.get("name") or None}
    crb = describe_crb()
    options = get_setting("customerOptions")
    return {"products": products, "loanTypes": build_loan_types(get_setting("loanTypes")),
            "collateralCatalog": active_catalog(build_collateral_catalog(get_setting("collateral"))),
            "creditCheck": {"bureau": bool(crb["kind"]), "askConsent": js_truthy(get_setting("crb").get("askConsent"))},
            "applicantVerification": {"required": options.get("verifyAtStart") is not False, "sms": sms_configured()},
            "kyc": kyc_availability(), "branches": [{key: entry[key] for key in ("id", "name", "town") if key in entry} for entry in get_setting("branches").get("list", []) if entry.get("active") is not False],
            "assistedConsentCode": options.get("assistedConsentCode") is not False}


ROUTES = [("GET", "/products", list_products)]
