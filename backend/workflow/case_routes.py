"""Case verification, factual inputs, visits and screening operations."""
import math
import re
import uuid

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.json import dumps
from core.rbac import can, require_user
from core.roles import roles_with
from core.security._js import iso_string, js_string, js_truthy
from core.settings_store import get_setting
from staff.db import execute, fetch_all, fetch_one, is_uuid, now
from staff.inputs import text
from staff.views.users import js_to_number
from applications.appraisal import required_documents_for
from applications.cases import load_case
from applications.collateral import collateral_items, item_label
from applications.credit_pull import CreditPullError, pull_credit_report
from applications.credit_report import get_credit_report
from applications.eligibility import amount_of, format_number
from applications.fact_reasons import MANUAL_FIGURES
from applications.facts import compute_facts
from applications.preapproval import assert_not_held
from applications.prescreen import load_fact_inputs, run_prescreen
from applications.products import build_collateral_catalog, build_products, obj, product_for
from applications.records import add_event, application_row, find_visible_application
from .action_helpers import stage_assignees, step_name
from .runtime import claiming_branch

VERIFICATION_STATUSES = {"verified": "Verified", "issue": "Raised an issue with", "clear": "Cleared the legal check on"}
FIGURE_LABELS = {"netPay": "Net monthly pay", "averageMonthlyCredits": "Average monthly bank credits", "annualTurnover": "Annual turnover", "orderValue": "Order or invoice value"}


def verification_target(application, value):
    target, id = value.get("target"), value.get("id")
    if target == "collateral":
        items, index = collateral_items(application.get("data")), js_to_number(id) if "id" in value else math.nan
        if not math.isfinite(index) or not index.is_integer() or index < 0 or index >= len(items):
            fail(404, "That collateral item isn’t on this application.", "not_found")
        index = int(index)
        return {"group": "collateral", "key": str(index), "label": f"collateral item {index + 1} ({item_label(items[index], build_collateral_catalog(get_setting('collateral')))})"}
    if target == "document":
        document_id = js_string(id if js_truthy(id) else "")
        document = fetch_one("SELECT id,label FROM application_documents WHERE id=%s AND application_id=%s LIMIT 1", [document_id, application["id"]]) if re.fullmatch(r"[0-9a-f-]{36}", document_id, re.I) else None
        if not document:
            fail(404, "That document isn’t on this application.", "not_found")
        return {"group": "documents", "key": document["id"], "label": "the " + document["label"].lower()}
    fail(400, "Choose a collateral item or a document.", "invalid_input")


@documented("POST", "/api/v1/applications/{id}/verifications")
def verify(request, id):
    viewer = require_user(request, any_permission=["legal.verify", "cases.work"])
    application = find_visible_application(viewer, id, change=True)
    assert_not_held(viewer, application)
    value = body(request)
    status, note = value.get("status"), text(value.get("note"), 500)
    if status not in VERIFICATION_STATUSES:
        fail(400, "Choose verified, issue or clear.", "invalid_input")
    if status == "issue" and len(note.encode("utf-16-le")) // 2 < 3:
        fail(400, "Say what the issue is.", "note_required")
    target = verification_target(application, value)
    group, key, label = (target[key] for key in ("group", "key", "label"))
    if not can(viewer, "legal.verify"):
        documents = [application_row(row) for row in fetch_all("SELECT * FROM application_documents WHERE application_id=%s", [id])]
        product = product_for(application, build_products(get_setting("products")))
        required = group == "documents" and any(document["id"] == key for document in required_documents_for(application, documents, product))
        if not required:
            fail(403, "Your role does not have access to this.", "forbidden")
    check = {"status": status, "note": note or None, "by": viewer["id"], "byName": viewer["name"], "at": iso_string(now())}
    if status == "clear":
        execute("UPDATE applications SET verifications=verifications #- %s::text[],updated_at=%s WHERE id=%s", [[group, key], now(), id])
    else:
        execute("UPDATE applications SET verifications=jsonb_set(verifications || jsonb_build_object(%s::text,coalesce(verifications->%s,'{}'::jsonb)),%s::text[],%s::jsonb),updated_at=%s WHERE id=%s", [group, group, [group, key], dumps(check), now(), id])
    add_event(application_id=id, actor=viewer, type="verification", message=f"{VERIFICATION_STATUSES[status]} {label}" + (f": {note}" if note else ""), detail={"target": value.get("target"), "key": key, "status": status})
    record_audit(request=request, actor=viewer, action=f"application.verification_{status}", entity_type="application", entity_id=id, detail={"reference": application["reference"], "target": value.get("target"), "key": key})
    return load_case(id, viewer)


@documented("POST", "/api/v1/applications/{id}/verifications/comments")
def comment(request, id):
    viewer = require_user(request, any_permission=["legal.verify", "cases.work"])
    application = find_visible_application(viewer, id, change=True, hold=False)
    value = body(request)
    message = text(value.get("text"), 1000)
    if len(message.encode("utf-16-le")) // 2 < 2:
        fail(400, "Write the comment first.", "invalid_input")
    target = verification_target(application, value)
    group, key, label = (target[key] for key in ("group", "key", "label"))
    thread = ("collateral" if group == "collateral" else "document") + ":" + key
    entry = {"id": str(uuid.uuid4()), "text": message, "by": viewer["id"], "byName": viewer["name"], "at": iso_string(now())}
    execute("""UPDATE applications SET verifications=jsonb_set(verifications || jsonb_build_object('comments',coalesce(verifications->'comments','{}'::jsonb)),
        %s::text[],coalesce(verifications->'comments'->%s,'[]'::jsonb) || %s::jsonb),updated_at=%s WHERE id=%s""", [["comments", thread], thread, dumps([entry]), now(), id])
    add_event(application_id=id, actor=viewer, type="note", message=f"On {label}: {message}", detail={"target": value.get("target"), "key": key})
    return load_case(id, viewer)


@documented("POST", "/api/v1/applications/{id}/figures")
def set_figures(request, id):
    viewer = require_user(request, permission="cases.work")
    application = find_visible_application(viewer, id, change=True)
    assert_not_held(viewer, application)
    value, figures, changed = body(request), dict(obj(obj(application.get("checks")).get("figures"))), []
    note = text(value.get("note"), 300) or None
    for key in MANUAL_FIGURES.get(application["loanType"], {}):
        if key not in value:
            continue
        raw = value[key]
        if raw is None or raw == "":
            if js_truthy(figures.get(key)):
                changed.append(FIGURE_LABELS[key] + " cleared")
            figures.pop(key, None)
            continue
        amount = amount_of(raw)
        if amount is None or amount <= 0 or amount > 1e9:
            fail(400, f"{FIGURE_LABELS[key]} must be an amount in kwacha.", "invalid_figure")
        figures[key] = {"value": amount, "by": viewer["id"], "byName": viewer["name"], "at": iso_string(now()), "note": note}
        changed.append(f"{FIGURE_LABELS[key]} K{format_number(amount)}")
    if not changed:
        fail(400, "Enter at least one figure.", "nothing_to_save")
    execute("UPDATE applications SET checks=%s::jsonb,updated_at=%s WHERE id=%s", [dumps({**obj(application.get("checks")), "figures": figures}), now(), id])
    add_event(application_id=id, actor=viewer, type="note", message="Figures from documents entered: " + ", ".join(changed) + (f". {note}" if note else ""))
    record_audit(request=request, actor=viewer, action="application.figures_entered", entity_type="application", entity_id=id, detail={"reference": application["reference"], "figures": {key: entry["value"] for key, entry in figures.items()}})
    run_prescreen(id, actor=viewer)
    return load_case(id, viewer)


@documented("POST", "/api/v1/applications/{id}/prescreen")
def rerun_prescreen(request, id):
    viewer = require_user(request, permission="cases.work")
    application = find_visible_application(viewer, id, change=True)
    assert_not_held(viewer, application)
    run_prescreen(id, actor=viewer)
    record_audit(request=request, actor=viewer, action="application.prescreen_rerun", entity_type="application", entity_id=id)
    return load_case(id, viewer)


@documented("GET", "/api/v1/applications/{id}/facts")
def preview_facts(request, id):
    viewer = require_user(request, permission="cases.work")
    application = find_visible_application(viewer, id)
    inputs = load_fact_inputs(id)
    return {"facts": compute_facts(application, inputs["documents"], {"locations": inputs["points"], "crbScore": obj(inputs["crb"]).get("score")})}


@documented("POST", "/api/v1/applications/{id}/visits")
def log_visit(request, id):
    viewer = require_user(request, permission="applications.note")
    application = find_visible_application(viewer, id)
    value = body(request)
    latitude, longitude, accuracy = (js_to_number(value[key]) if key in value else math.nan for key in ("latitude", "longitude", "accuracy"))
    if not math.isfinite(latitude) or abs(latitude) > 90 or not math.isfinite(longitude) or abs(longitude) > 180:
        fail(400, "Your device did not provide a location.", "invalid_location")
    note = text(value.get("note"), 500)
    execute("INSERT INTO locations(application_id,source,latitude,longitude,accuracy_meters,note,captured_by,captured_by_name) VALUES (%s,'field_visit',%s,%s,%s,%s,%s,%s)", [id, latitude, longitude, math.floor(accuracy + .5) if math.isfinite(accuracy) else None, note or None, viewer["id"], viewer["name"]])
    add_event(application_id=id, actor=viewer, type="visit", message=f"Field visit: {note}" if note else "Field visit logged")
    record_audit(request=request, actor=viewer, action="application.visit_logged", entity_type="application", entity_id=id)
    return load_case(id, viewer)


@documented("POST", "/api/v1/applications/{id}/crb")
def run_credit_check(request, id):
    viewer = require_user(request, permission="cases.work")
    application = find_visible_application(viewer, id, change=True)
    assert_not_held(viewer, application)
    try:
        pull_credit_report(application, actor=viewer, request=request)
    except CreditPullError as error:
        fail(error.status, str(error), error.code)
    return load_case(id, viewer)


@documented("GET", "/api/v1/officers")
def list_officers(request):
    require_user(request, staff=True)
    return {"officers": [application_row(row) for row in fetch_all("SELECT id,name,role,approval_min,approval_max FROM users WHERE role=ANY(%s::text[]) AND status='active' ORDER BY name ASC", [roles_with("cases.work")])]}


@documented("GET", "/api/v1/applications/{id}/assignees")
def list_assignees(request, id):
    viewer = require_user(request, permission="cases.assign")
    application = find_visible_application(viewer, id)
    found = stage_assignees(application, branch_id=application.get("branchId") or claiming_branch(viewer, application, "assign"))
    return {"stage": step_name(found["state"]), "people": found["people"]}


ROUTES = [("POST", "/applications/:id/verifications", verify), ("POST", "/applications/:id/verifications/comments", comment),
    ("POST", "/applications/:id/figures", set_figures), ("POST", "/applications/:id/prescreen", rerun_prescreen), ("GET", "/applications/:id/facts", preview_facts),
    ("POST", "/applications/:id/visits", log_visit), ("POST", "/applications/:id/crb", run_credit_check), ("GET", "/applications/:id/crb", get_credit_report), ("GET", "/officers", list_officers), ("GET", "/applications/:id/assignees", list_assignees)]
