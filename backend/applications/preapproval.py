"""Partner routing as a case arrives (api/_lib/preApproval.js)."""
from core.http import fail
from core.json import dumps
from core.roles import roles_with
from core.security._js import iso_string, js_truthy
from core.settings_store import get_setting
from staff.db import fetch_all, fetch_one, now
from staff.notify import notify_users
from workflow.runtime import case_workflow
from .applicant_rules import is_zambian
from .collateral import collateral_items
from .eligibility import format_number
from .partners import held_for_partner, held_reason, may_act_on_held_case, normalise_nrc, partner_inactive_reason
from .products import build_products, obj, product_for
from .records import add_event, application_row, find_application


def list_partners():
    return get_setting("partners").get("list") or []


def partner_by_id(id):
    return next((partner for partner in list_partners() if partner.get("id") == id), None)


def applicant_nrc(application):
    return normalise_nrc(obj(obj(application.get("data")).get("personalInfo")).get("nrc")) if is_zambian(obj(obj(application.get("data")).get("employmentInfo")).get("nationality")) else ""


def staff_match(partner, nrc):
    version = obj(obj(partner).get("staffList")).get("version") or 0
    blank = {"onList": False, "employeeNumber": None, "name": None, "listVersion": version}
    if not partner or not version or not nrc:
        return blank
    row = fetch_one('''SELECT employee_number AS "employeeNumber", name FROM partner_staff
        WHERE partner_id = %s AND list_version = %s AND nrc = %s LIMIT 1''', [partner["id"], version, normalise_nrc(nrc)])
    return {"onList": True, **row, "listVersion": version} if row else blank


def partner_staff_ids(partner_id):
    roles = roles_with("partner.confirm")
    return [row["id"] for row in fetch_all("SELECT id FROM users WHERE role = ANY(%s::text[]) AND status = 'active' AND partner_id = %s", [roles, partner_id])] if roles else []


def save_pre_approval(application, value, extra=None):
    changes = {"pre_approval": dumps(value), **(extra or {}), "version": application["version"] + 1, "updated_at": now()}
    sql = ", ".join(f"{column} = %s" + ("::jsonb" if column == "pre_approval" else "") for column in changes)
    row = fetch_one(f"UPDATE applications SET {sql} WHERE id = %s AND version = %s RETURNING *", [*changes.values(), application["id"], application["version"]])
    return application_row(row)


def initial_pre_approval(product):
    rules = obj(obj(product).get("preApproval"))
    if not js_truthy(rules.get("enabled")):
        return None
    partner = partner_by_id(rules.get("partnerId"))
    return {"stage": "prescreen", "partnerId": rules.get("partnerId"), "partnerName": obj(partner).get("name") or None, "mouReference": obj(partner).get("mouReference") or None, "enteredAt": iso_string(now())}


def enter_pre_approval(application_id, *, origin=None):
    application = find_application(application_id)
    if not application or application["status"] != "submitted":
        return None
    if js_truthy(application.get("preApproval")) and obj(application["preApproval"]).get("stage") != "prescreen":
        return None
    product = product_for(application, build_products(get_setting("products")))
    flow = case_workflow(application)["flow"]
    rules = obj(product.get("preApproval"))
    unavailable = "The product is no longer pre-approved." if not js_truthy(rules.get("enabled")) else "The case had already moved on." if application.get("state") != flow["definition"]["start"] else None
    if unavailable:
        if not js_truthy(application.get("preApproval")):
            return None
        updated = save_pre_approval(application, {**application["preApproval"], "stage": "review", "reason": unavailable, "at": iso_string(now())})
        if updated:
            add_event(application_id=application_id, type="status", message=f"Not pre-approved: {unavailable} It goes through the usual review.")
        return updated
    partner = partner_by_id(rules.get("partnerId"))
    about = {"partnerId": rules.get("partnerId"), "partnerName": obj(partner).get("name") or None, "mouReference": obj(partner).get("mouReference") or None}
    reason = partner_inactive_reason(partner) or ("Collateral was pledged, so it needs valuing." if collateral_items(application.get("data")) else None)
    over_limit = f"K{format_number(application['amount'])} was asked for, above the pre-approved limit of K{format_number(rules['maxAmount'])}." if js_truthy(rules.get("maxAmount")) and application["amount"] > rules["maxAmount"] else None
    if reason:
        updated = save_pre_approval(application, {**about, "stage": "review", "reason": reason, "at": iso_string(now())})
        if updated:
            add_event(application_id=application_id, type="status", message=f"Not pre-approved: {reason} It goes through the usual review.")
        return updated
    match = staff_match(partner, applicant_nrc(application))
    updated = save_pre_approval(application, {**about, "stage": "partner", "staffMatch": match, **({"overLimit": over_limit} if over_limit else {}), "enteredAt": iso_string(now())})
    if not updated:
        return None
    description = "on their staff list" + (f", employee no. {match['employeeNumber']}" if match.get("employeeNumber") else "") if match["onList"] else "not on their staff list"
    add_event(application_id=application_id, type="status", message=f"Pre-approved product: sent to {partner['name']} to confirm employment ({description})." + (f" {over_limit} Once confirmed, it goes through the usual review." if over_limit else ""))
    notify_users(partner_staff_ids(partner["id"]), type="partner_request", title=f"Please confirm {application['applicantName']} works at {partner['name']}", body=f"Pre-approved loan of K{format_number(application['amount'])}", application_id=application_id, origin=origin)
    return updated


def assert_not_held(viewer, application):
    if held_for_partner(application) and not may_act_on_held_case(viewer):
        fail(409, held_reason(application), "held_for_partner")


def off_route(application, reason, viewer):
    return {**obj(application.get("preApproval")), "stage": "review", "reason": reason, "movedBy": obj(viewer).get("name") or None, "at": iso_string(now())}
