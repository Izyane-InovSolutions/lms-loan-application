"""Pre-approved partner loans over HTTP (api/_handlers/partners.js).

* Settings → Partners (settings.manage): upload a partner's staff list, look up one NRC, page
  through the list (never handed back whole) and change one person by hand. The audit log
  keeps each look and change with counts and whether a search was made, never NRCs.
* Partner requests (partner.confirm): the partner's staff confirm or refuse applicants. While
  a request waits for them they can open it and its identity and payslip documents
  (PARTNER_DOCUMENT_SLOTS). Each opening is audited.
"""
import math

from configuration.blob import read_blob
from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.rbac import require_user
from core.security._js import js_string, js_trim
from staff.inputs import text
from staff.links import app_origin
from staff.views.users import js_to_number
from .files import send_file
from .partners import STAFF_LIST_MAX_ROWS, is_nrc, parse_staff_csv
from .preapproval import (
    add_staff_member, decide_request, list_partners, partner_by_id, partner_request_detail, partner_request_document,
    partner_requests, remove_staff_member, replace_staff_list, staff_list_page, staff_match, update_staff_member,
)
from .products import obj


def _number_or(raw, default):
    """`Number(raw) || default`: 0 and NaN fall back."""
    value = js_to_number(raw)
    return default if value == 0 or math.isnan(value) else value


def _whole(value):
    return int(value) if isinstance(value, float) and value.is_integer() else value


@documented("POST", "/api/v1/admin/partners/{id}/staff")
def upload_staff_list(request, id):
    actor = require_user(request, permission="settings.manage")
    if not partner_by_id(id):
        fail(404, "Partner not found.", "not_found")
    raw = obj(body(request)).get("csv")
    csv = js_string("" if raw is None else raw)
    if not js_trim(csv):
        fail(400, "Choose the CSV file with the partner’s staff.", "invalid_input")
    parsed = parse_staff_csv(csv)
    rows, errors = parsed["rows"], parsed["errors"]
    if parsed["missingHeader"]:
        fail(400, "The first row must name the columns, with one called “nrc”.", "invalid_csv")
    if not rows:
        fail(400, "No row has a valid NRC (123456/78/9).", "invalid_csv")
    if len(rows) > STAFF_LIST_MAX_ROWS:
        fail(400, f"A staff list can have up to {STAFF_LIST_MAX_ROWS:,} people.", "too_large")
    staff_list = replace_staff_list(id, rows, actor)
    record_audit(request=request, actor=actor, action="partner.staff_list_uploaded", entity_type="partner", entity_id=id,
                 detail={"partnerName": obj(partner_by_id(id)).get("name") or None, "count": len(rows), "skipped": len(errors), "version": staff_list["version"]})
    return {"staffList": staff_list, "count": len(rows), "errors": errors[:50], "skipped": len(errors)}


@documented("GET", "/api/v1/admin/partners/{id}/staff")
def look_up_staff(request, id):
    actor = require_user(request, permission="settings.manage")
    partner = partner_by_id(id)
    if not partner:
        fail(404, "Partner not found.", "not_found")
    nrc = text(request.search_params.get("nrc"), 20)
    if not is_nrc(nrc):
        fail(400, "Enter an NRC as 123456/78/9.", "invalid_input")
    match = staff_match(partner, nrc)
    record_audit(request=request, actor=actor, action="partner.staff_looked_up", entity_type="partner", entity_id=id, detail={"partnerName": partner.get("name"), "found": match["onList"]})
    return {"found": match["onList"], "employeeNumber": match["employeeNumber"], "name": match["name"]}


@documented("GET", "/api/v1/admin/partners/{id}/staff/people")
def list_staff(request, id):
    """A page of the partner's staff list, searchable (?q=, ?page=, ?pageSize= up to 100)."""
    actor = require_user(request, permission="settings.manage")
    partner = partner_by_id(id)
    if not partner:
        fail(404, "Partner not found.", "not_found")
    q = text(request.search_params.get("q"), 60)
    page = _whole(max(1, _number_or(request.search_params.get("page"), 1)))
    page_size = _whole(min(100, max(1, _number_or(request.search_params.get("pageSize"), 25))))
    result = staff_list_page(partner, q=q, page=page, page_size=page_size)
    # A search that looks like an NRC isn't kept: only that one was made.
    record_audit(request=request, actor=actor, action="partner.staff_list_viewed", entity_type="partner", entity_id=id,
                 detail={"partnerName": partner.get("name"), "page": page, "shown": len(result["people"]), "total": result["total"], "searched": bool(q)})
    return result


def _partner_to_edit(request, id):
    actor = require_user(request, permission="settings.manage")
    partner = partner_by_id(id)
    if not partner:
        fail(404, "Partner not found.", "not_found")
    return actor, partner


# Each change by hand is audited with the new count, never the NRC.
@documented("POST", "/api/v1/admin/partners/{id}/staff/people")
def add_staff(request, id):
    actor, partner = _partner_to_edit(request, id)
    result = add_staff_member(partner, body(request), actor)
    record_audit(request=request, actor=actor, action="partner.staff_added", entity_type="partner", entity_id=partner["id"], detail={"partnerName": partner.get("name"), "count": result["staffList"]["count"]})
    return result


@documented("PATCH", "/api/v1/admin/partners/{id}/staff/people/{personId}")
def edit_staff(request, id, personId):
    actor, partner = _partner_to_edit(request, id)
    result = update_staff_member(partner, personId, body(request), actor)
    record_audit(request=request, actor=actor, action="partner.staff_edited", entity_type="partner", entity_id=partner["id"], detail={"partnerName": partner.get("name"), "count": result["staffList"]["count"]})
    return result


@documented("DELETE", "/api/v1/admin/partners/{id}/staff/people/{personId}")
def remove_staff(request, id, personId):
    actor, partner = _partner_to_edit(request, id)
    result = remove_staff_member(partner, personId, actor)
    record_audit(request=request, actor=actor, action="partner.staff_removed", entity_type="partner", entity_id=partner["id"], detail={"partnerName": partner.get("name"), "count": result["staffList"]["count"]})
    return result


@documented("GET", "/api/v1/partners")
def list_partner_names(request):
    """The partners by name, for choosing which one a partner's staff member belongs to (Team)."""
    require_user(request, any_permission=["users.manage", "settings.manage"])
    return {"partners": [{"id": partner.get("id"), "name": partner.get("name")} for partner in list_partners()]}


@documented("GET", "/api/v1/partner/requests")
def list_requests(request):
    viewer = require_user(request, permission="partner.confirm")
    return {"requests": partner_requests(viewer, "recent" if request.search_params.get("view") == "recent" else "pending")}


@documented("GET", "/api/v1/partner/requests/{id}")
def get_request(request, id):
    viewer = require_user(request, permission="partner.confirm")
    found = partner_request_detail(viewer, id)
    record_audit(request=request, actor=viewer, action="partner.request_viewed", entity_type="application", entity_id=id,
                 detail={"reference": found["reference"], "partner": found.get("partnerId"), "partnerName": found.get("partnerName")})
    return {"request": found}


@documented("GET", "/api/v1/partner/requests/{id}/documents/{documentId}")
def get_request_document(request, id, documentId):
    viewer = require_user(request, permission="partner.confirm")
    application, document = partner_request_document(viewer, id, documentId)
    stored = read_blob(document)
    if not stored:
        fail(410, "This file is no longer in storage.", "gone")
    record_audit(request=request, actor=viewer, action="partner.document_viewed", entity_type="application", entity_id=application["id"], detail={"reference": application["reference"], "document": document["label"]})
    return send_file(data=stored["data"], content_type=document.get("contentType") or stored["contentType"], filename=document.get("filename"))


@documented("POST", "/api/v1/partner/requests/{id}")
def answer_request(request, id):
    viewer = require_user(request, permission="partner.confirm")
    answered = decide_request(viewer, id, body(request), origin=app_origin(request))
    confirmed = obj(answered.get("partnerDecision")).get("confirmed")
    record_audit(request=request, actor=viewer, action="partner.employment_confirmed" if confirmed else "partner.employment_refused", entity_type="application", entity_id=id,
                 detail={"reference": answered["reference"], "partner": answered.get("partnerId"), "partnerName": answered.get("partnerName")})
    return {"request": answered}


ROUTES = [
    ("POST", "/admin/partners/:id/staff", upload_staff_list),
    ("GET", "/admin/partners/:id/staff", look_up_staff),
    ("GET", "/admin/partners/:id/staff/people", list_staff),
    ("POST", "/admin/partners/:id/staff/people", add_staff),
    ("PATCH", "/admin/partners/:id/staff/people/:personId", edit_staff),
    ("DELETE", "/admin/partners/:id/staff/people/:personId", remove_staff),
    ("GET", "/partners", list_partner_names),
    ("GET", "/partner/requests", list_requests),
    ("GET", "/partner/requests/:id", get_request),
    ("GET", "/partner/requests/:id/documents/:documentId", get_request_document),
    ("POST", "/partner/requests/:id", answer_request),
]
