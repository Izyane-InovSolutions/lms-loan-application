"""Staff actions and their post-commit Celery jobs under the existing endpoints."""
from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.json import dumps
from core.rbac import require_permission, require_user
from core.security.otp import check_otp, consume_otp
from core.settings_store import get_setting
from staff.db import execute
from staff.inputs import js_slice, text
from staff.links import app_origin
from applications.cases import load_case
from applications.conditions import open_conditions
from applications.crb_usable import UnusableCreditReport
from applications.lms import get_lms
from applications.lms_sync import queue_sync
from applications.obligation_notices import note_bureau_accounts
from applications.obligations import lms_hold
from applications.offer_documents import date_value
from applications.products import obj
from applications.records import add_event, find_visible_application
from applications.signing import discard_signature, parse_signature, sign_offer_documents
from core.after import enqueue
from core.task_payload import actor_ref, request_context
from applications.tasks import action_notifications, customer_update, generate_offer_documents, send_stage_documents, send_to_lms
from .actions import apply_action
from .runtime import case_workflow


def hand_to_lms(application, actor=None):
    conditions = open_conditions(application)
    if conditions:
        execute("UPDATE applications SET checks=%s::jsonb WHERE id=%s", [dumps({**obj(application.get("checks")), "lmsWaitsForConditions": True}), application["id"]])
        add_event(application_id=application["id"], type="lms", message="Booking in the LMS waits for the offer’s conditions: " + "; ".join(condition["text"] for condition in conditions))
        return
    waiting = lms_hold(application) if get_lms() else None
    if waiting:
        add_event(application_id=application["id"], type="lms", message=waiting)
        return
    if queue_sync(application):
        enqueue(send_to_lms, application["id"], actor_ref(actor))


def audit_blocked_offer(request, viewer, application, check):
    """A pre-approved offer refused for its credit report (crb_usable.py): the refusal rolled back, so it is recorded here."""
    record_audit(request=request, actor=viewer, action="application.pre_approval_blocked", entity_type="application", entity_id=application["id"],
        detail={"reference": application["reference"], "creditReport": check["refusal"], "creditReportId": check["reportId"], "message": check["message"]})


@documented("POST", "/api/v1/applications/{id}/actions")
def act(request, id):
    from staff.db import now
    from core.security._js import js_string, js_truthy
    viewer, input = require_user(request, staff=True), dict(body(request))
    selected = input.get("action")
    handing = selected == "assign" and js_truthy(input.get("officerId")) and input["officerId"] != viewer["id"]
    utility = selected in ("withdraw", "record_acceptance", "note") or handing
    application = find_visible_application(viewer, id, change=not utility, hold=False)
    require_signature = get_setting("offers")["requireSignature"]
    verified, signed = False, None
    if selected == "record_acceptance":
        require_permission(viewer, "offers.record", "Your role can’t record acceptances.")
        code = text(input.get("code"), 12)
        if not code:
            fail(400, "Enter the code the customer received by email.", "invalid_input")
        error = check_otp(email=application["applicantEmail"], code=code, purpose="offer", request=request)
        if error:
            fail(error["status"], error["message"].replace("The code entered", "The customer’s code"), "invalid_code")
        verified = True
        if require_signature:
            if case_workflow(application)["state"]["type"] != "offer":
                fail(409, "There is no offer waiting to be accepted.", "invalid_state")
            if application.get("offerExpiresAt") and date_value(application["offerExpiresAt"]) < now():
                fail(409, "This offer has expired.", "offer_expired")
            signed = sign_offer_documents(application=application, signature=parse_signature(input.get("signature")), request=request, captured_by=viewer)
            input["signatureId"] = signed["id"]
    try:
        outcome = apply_action(viewer, application["id"], input, {"codeVerified": verified})
    except Exception as error:
        discard_signature(signed)
        if isinstance(error, UnusableCreditReport):
            audit_blocked_offer(request, viewer, application, error.check)
        if getattr(error, "code", None) == "obligations_open":
            note_bureau_accounts(application, request)  # what the refusal found on the report rolled back with it
        raise
    updated, result = outcome["application"], outcome["result"]
    try:
        before = case_workflow(application)
    except Exception:
        before = None
    try:
        after = case_workflow(updated) if updated["state"] != application["state"] else None
    except Exception:
        after = None
    label = next((action["label"] for action in obj(obj(before).get("state")).get("actions") or [] if action["id"] == selected), None)
    detail = {"reference": application["reference"], "status": updated["status"], **({"actionLabel": label} if label else {}), **({"fromStage": before["state"]["label"]} if before and before["state"].get("label") else {}),
        **({"toStage": after["state"]["label"]} if after and after["state"].get("label") else {}), **({"verdict": js_slice(js_string(input["verdict"]), 20)} if js_truthy(input.get("verdict")) else {}), **result.get("auditDetail", {})}
    record_audit(request=request, actor=viewer, action=f"application.{selected}", entity_type="application", entity_id=application["id"], detail=detail)
    if result.get("consumeOtpFor"):
        consume_otp("offer", result["consumeOtpFor"])
    origin = app_origin(request)
    if result.get("approved"):
        enqueue(generate_offer_documents, updated["id"])
    if updated["state"] != application["state"]:
        enqueue(send_stage_documents, updated["id"], origin, actor_ref(viewer), request_context(request))
    enqueue(action_notifications, actor_ref(viewer), selected, {key: result.get(key) for key in ("recommended", "decided", "accepted")}, updated["id"], {"status": updated["status"], "assignedOfficer": updated.get("assignedOfficer")}, origin)
    if result.get("notify"):
        enqueue(customer_update, updated["id"], {"headline": result["notify"]["headline"], "body": result["notify"]["body"]}, origin)
    if result.get("handToLms"):
        hand_to_lms(updated, viewer)
    return load_case(application["id"], viewer)


ROUTES = [("POST", "/applications/:id/actions", act)]
