"""Administrator branch reassignment and explicit LMS operations."""
from django.db import transaction

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.json import dumps
from core.rbac import require_user
from core.security._js import js_string, js_trim, js_truthy
from staff.db import execute, fetch_all, fetch_one, now
from staff.inputs import text
from workflow.runtime import sees_branch
from .booking import open_booking
from .cases import branch_label, load_case
from .conditions import open_conditions
from .draft_store import get_branches
from .lms import get_lms
from .lms_sync import sync_application
from .obligations import lms_hold, load_obligations, settles_loans
from .records import add_event, find_visible_application


@documented("PUT", "/api/v1/applications/{id}/branch")
def move_branch(request, id):
    viewer = require_user(request, staff=True)
    if viewer["role"] != "admin":
        fail(403, "Only an administrator can move a case to another branch.", "forbidden")
    application = find_visible_application(viewer, id)
    raw = body(request).get("branchId")
    to = None if raw is None or raw == "" else js_trim(js_string(raw))
    branches = get_branches()
    if to and not any(branch["id"] == to and branch.get("active") is not False for branch in branches):
        fail(400, "Choose one of the active branches.", "invalid_branch")
    previous, unassigned = application.get("branchId"), []
    if to != previous:
        ids = list(dict.fromkeys(application[key] for key in ("assignedOfficer", "stateAssignee", "assignedRm") if application.get(key)))
        people = fetch_all('SELECT id,name,role,branch_id AS "branchId" FROM users WHERE id=ANY(%s::uuid[])', [ids]) if ids else []
        blind = [person["id"] for person in people if not sees_branch(person, to)]
        cleared = {column: None for key, column in (("assignedOfficer", "assigned_officer"), ("stateAssignee", "state_assignee"), ("assignedRm", "assigned_rm")) if application.get(key) in blind}
        unassigned = [person["name"] for person in people if person["id"] in blind]
        moved = f"Moved to {branch_label(branches, to)} by {viewer['name']}" if to else f"Branch removed by {viewer['name']}"
        detail = {"from": previous, "to": to, **({"unassigned": blind} if unassigned else {})}
        with transaction.atomic():
            values = {"branch_id": to, **cleared, "version": application["version"] + 1, "updated_at": now()}
            updated = fetch_one(f"UPDATE applications SET {','.join(column + '=%s' for column in values)} WHERE id=%s AND version=%s RETURNING id", [*values.values(), id, application["version"]])
            if not updated:
                fail(409, "Someone else has updated this case. Refresh and try again.", "stale")
            add_event(application_id=id, actor=viewer, type="branch", message=moved + (". Unassigned " + " and ".join(unassigned) + ", who can’t see that branch’s cases" if unassigned else ""), detail=detail)
        record_audit(request=request, actor=viewer, action="application.branch", entity_type="application", entity_id=id, detail=detail)
    return {**load_case(id, viewer), "unassigned": unassigned}


@documented("POST", "/api/v1/applications/{id}/lms/send")
def send_to_lms(request, id):
    viewer = require_user(request, permission="cases.disburse")
    application = find_visible_application(viewer, id)
    if not get_lms():
        fail(400, "No LMS is connected to this workspace.", "lms_not_configured")
    conditions = open_conditions(application)
    if conditions:
        fail(409, "Tick off the offer’s conditions first: " + "; ".join(condition["text"] for condition in conditions) + ".", "conditions_open")
    waiting = lms_hold(application)
    if waiting:
        fail(409, waiting + ".", "settlement_incomplete")
    if application["lmsSyncStatus"] not in ("waiting", "pending", "failed"):
        fail(409, "Check the LMS and reconcile this case first." if application["lmsSyncStatus"] == "uncertain" else "This case is already in the LMS or on its way.", "lms_state")
    execute("UPDATE applications SET lms_sync_status='pending' WHERE id=%s", [id])
    record_audit(request=request, actor=viewer, action="application.lms_send", entity_type="application", entity_id=id)
    sync_application(id, actor=viewer)
    return load_case(id, viewer)


@documented("POST", "/api/v1/applications/{id}/lms/reconcile")
def reconcile_lms(request, id):
    viewer = require_user(request, permission="cases.disburse")
    application = find_visible_application(viewer, id)
    if application["lmsSyncStatus"] != "uncertain":
        fail(409, "Only an unconfirmed hand-off needs reconciling.", "lms_state")
    value = body(request)
    found, reference = js_truthy(value.get("found")), text(value.get("reference"), 100)
    if open_booking(id):
        fail(409, "A booking of this loan is waiting to be checked in the LMS. Confirm or reject that one.", "manual_booking_pending")
    if found and settles_loans(load_obligations(id)):
        # It releases the applicant's top-up, so one person's word isn't enough: a second one checks it, with evidence.
        fail(409, "This loan settles others, so record the booking with its evidence and have someone else check it.", "manual_booking_required")
    if found and not reference:
        fail(400, "Enter the loan reference from the LMS.", "invalid_input")
    if found:
        execute("UPDATE applications SET lms_sync_status='synced',lms_reference=%s,lms_synced_at=%s,lms_error=NULL WHERE id=%s", [reference, now(), id])
    else:
        execute("UPDATE applications SET lms_sync_status='failed',lms_error='Confirmed not in the LMS; ready to send again.' WHERE id=%s", [id])
    add_event(application_id=id, actor=viewer, type="lms", message=f"Confirmed in the LMS as {reference}" if found else "Confirmed not in the LMS")
    record_audit(request=request, actor=viewer, action="application.lms_reconciled", entity_type="application", entity_id=id, detail={"found": found, "reference": reference or None})
    return load_case(id, viewer)


ROUTES = [("PUT", "/applications/:id/branch", move_branch), ("POST", "/applications/:id/lms/send", send_to_lms), ("POST", "/applications/:id/lms/reconcile", reconcile_lms)]
