"""Applicant replies, offer acceptance and withdrawal under the customer session."""
from django.db import transaction

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.json import dumps
from core.rbac import require_user
from core.security._js import js_string
from core.security.client_ip import client_ip
from core.settings_store import get_setting
from staff.db import execute, fetch_one, now
from staff.inputs import text
from staff.links import app_origin
from staff.notify import credit_staff_ids, follower_ids
from applications.customer import vocabulary
from applications.obligations import require_no_payment
from applications.offer_documents import date_value
from applications.records import add_event, find_visible_application
from applications.signing import discard_signature, parse_signature, sign_offer_documents
from applications.stage_documents import is_offer_document
from core.after import enqueue
from core.task_payload import actor_ref, request_context
from applications.tasks import notify_staff, rescreen, send_stage_documents
from .action_routes import hand_to_lms
from .definition import state_documents
from .runtime import case_workflow, system_transition


def assert_awaiting_customer(application):
    if application["status"] != "info_requested":
        fail(409, "We are not waiting for anything from you on this application.", "invalid_state")


def offer_terms(application):
    amount = application.get("approvedAmount") if application.get("approvedAmount") is not None else application["amount"]
    tenure = application.get("approvedTenure") if application.get("approvedTenure") is not None else application["tenure"]
    return f"offer:K{js_string(amount)}x{js_string(tenure)}m:total K{js_string(application['totalRepayable'])}"


@documented("POST", "/api/v1/me/applications/{id}/respond")
def respond(request, id):
    viewer = require_user(request, roles=["customer"])
    application = find_visible_application(viewer, id)
    assert_awaiting_customer(application)
    message = text(body(request).get("message"), 2000)
    response = fetch_one("SELECT id FROM application_documents WHERE application_id=%s AND source='info_response' ORDER BY created_at DESC LIMIT 1", [id])
    if not message and not response:
        fail(400, "Write a reply or attach a document.", "invalid_input")
    located = case_workflow(application)
    status = located["flow"]["analysis"]["categories"][located["state"]["id"]]
    with transaction.atomic():
        updated = fetch_one("UPDATE applications SET status=%s,info_request=NULL,version=%s,updated_at=%s WHERE id=%s AND status=%s AND version=%s RETURNING id", [status, application["version"] + 1, now(), id, application["status"], application["version"]])
        if not updated:
            fail(409, "This application changed while you were replying. Refresh the page.", "stale")
        add_event(application_id=id, actor=viewer, type="info_response", from_status="info_requested", to_status=status, message=message or "Sent the requested documents", visible_to_customer=True)
    record_audit(request=request, actor=viewer, action="application.info_response", entity_type="application", entity_id=id)
    recipients = [application["assignedOfficer"]] if application.get("assignedOfficer") else credit_staff_ids(branch_id=application.get("branchId"))
    enqueue(notify_staff, recipients, {"type": "customer_replied", "title": f"The applicant replied on {application['reference']}", "body": message or "They sent the requested documents.", "application_id": id}, app_origin(request))
    enqueue(rescreen, id)
    return {"ok": True}


@documented("POST", "/api/v1/me/applications/{id}/accept")
def accept_offer(request, id):
    viewer = require_user(request, roles=["customer"])
    application = find_visible_application(viewer, id)
    located = case_workflow(application)
    state = located["state"]
    if state["type"] != "offer" or application["status"] != "approved":
        fail(409, "There is no offer waiting for you on this application.", "invalid_state")
    if not any(is_offer_document(entry["kind"]) for entry in state_documents(state, located["flow"]["definition"])):
        fail(409, "We’re finalising your offer: there’s nothing for you to accept here.", "invalid_state")
    if application.get("offerExpiresAt") and date_value(application["offerExpiresAt"]) < now():
        fail(409, "This offer has expired. You are welcome to apply again.", "offer_expired")
    signed = None
    value = body(request)
    if get_setting("offers")["requireSignature"]:
        if value.get("agreed") is not True:
            fail(400, "Confirm that you have read the offer letter.", "agreement_required")
        signed = sign_offer_documents(application=application, signature=parse_signature(value.get("signature")), request=request, confirmed_by="sign_in")
    try:
        with transaction.atomic():
            accepted = system_transition(application, state["offer"]["onAccept"], expect_state=state["id"], actor=viewer, changes={"accepted_at": now()}, event={"type": "status", "message": f"Offer accepted and signed by {signed['signerName']}" if signed else "Offer accepted", "visible_to_customer": True})
            if not accepted:
                fail(409, "This offer changed. Refresh the page.", "stale")
            execute("INSERT INTO consents(application_id,type,granted,notice_version,method,captured_by,ip) VALUES (%s,'offer',true,%s,%s,%s,%s)", [id, offer_terms(application) + (f":signature {signed['id']}" if signed else ""), "signature_and_code" if signed else "applicant_checkbox", viewer["id"], client_ip(request)])
    except Exception:
        discard_signature(signed)
        raise
    record_audit(request=request, actor=viewer, action="application.offer_accepted", entity_type="application", entity_id=id, detail={"reference": application["reference"], "signature": signed["id"] if signed else None})
    recipients = follower_ids(application) or credit_staff_ids(branch_id=application.get("branchId"))
    origin = app_origin(request)
    enqueue(notify_staff, recipients, {"type": "offer_accepted", "title": f"{application['reference']}: offer accepted", "body": "Ready for payout.", "application_id": id}, origin)
    enqueue(send_stage_documents, id, origin, actor_ref(viewer), request_context(request))
    if accepted["target"].get("handToLms"):
        hand_to_lms(accepted["application"])
    return {"ok": True}


@documented("POST", "/api/v1/me/applications/{id}/withdraw")
def withdraw(request, id):
    viewer = require_user(request, roles=["customer"])
    application = find_visible_application(viewer, id)
    if application["status"] not in vocabulary()["withdrawable"]:
        fail(409, "This application can no longer be withdrawn.", "invalid_state")
    why = text(body(request).get("reason"), 500) or ("Turned down the offer" if application["status"] == "approved" else "Withdrawn by the applicant")
    with transaction.atomic():
        require_no_payment(application)
        moved = system_transition(application, "withdrawn", actor=viewer, changes={"withdrawn_at": now(), "closed_reason": why}, event={"type": "status", "message": ("Offer turned down: " if application["status"] == "approved" else "Withdrawn: ") + why, "visible_to_customer": True})
    if not moved:
        fail(409, "This application changed a moment ago. Refresh the page to see where it stands.", "stale")
    record_audit(request=request, actor=viewer, action="application.withdrawn", entity_type="application", entity_id=id, detail={"reference": application["reference"]})
    return {"ok": True}


ROUTES = [("POST", "/me/applications/:id/respond", respond), ("POST", "/me/applications/:id/accept", accept_offer), ("POST", "/me/applications/:id/withdraw", withdraw)]
