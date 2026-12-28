"""Pre-approved partner loans (api/_lib/preApproval.js): partner routing as a case arrives,
the partners' staff lists, and the partner's staff answering requests."""
import re

from django.db import transaction

from core.http import fail
from core.json import OMIT, dumps
from core.roles import roles_with
from core.security._js import iso_string, js_string, js_truthy
from core.security.passwords import js_length
from core.settings_store import get_setting, set_setting
from staff.db import execute, fetch_all, fetch_one, now
from staff.inputs import ilike_pattern, text
from staff.notify import credit_staff_ids, notify_users
from staff.views.users import js_to_number
from workflow.runtime import case_workflow
from integrations.effective import products_in_force
from .applicant_rules import is_zambian
from .collateral import collateral_items
from .eligibility import format_number
from .loan_purposes import NORMAL, purpose_of
from .documents import current_documents
from .partners import PARTNER_DOCUMENT_SLOTS, held_for_partner, held_reason, is_nrc, may_act_on_held_case, normalise_nrc, partner_inactive_reason
from .products import obj, product_for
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
    if purpose_of(application_id) != NORMAL:
        return None  # a loan that settles others, or comes with a clearance letter, always gets the full review
    product = product_for(application, products_in_force(application))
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


# ---------------------------------------------------------------------------
# The partner's staff list (Settings → Partners), api/_lib/preApproval.js:51-188
# ---------------------------------------------------------------------------

_LOOSE_ID = re.compile(r"^[0-9a-f-]{36}$", re.I)
_STAFF_COLUMNS = 'id, nrc, employee_number AS "employeeNumber", name'


def staff_list_page(partner, *, q="", page=1, page_size=25):
    """A page of the partner's current list, by name (nulls last) then NRC; `q` matches any
    part of a name, employee number or NRC."""
    version = obj(obj(partner).get("staffList")).get("version") or 0
    if not version:
        return {"people": [], "total": 0, "page": 1, "pageSize": page_size}
    where, params = "partner_id = %s AND list_version = %s", [partner["id"], version]
    if q:
        pattern = ilike_pattern(q)
        where += " AND (name ILIKE %s OR employee_number ILIKE %s OR nrc ILIKE %s)"
        params += [pattern, pattern, pattern]
    people = fetch_all(f"SELECT {_STAFF_COLUMNS} FROM partner_staff WHERE {where} ORDER BY name ASC NULLS LAST, nrc LIMIT %s OFFSET %s", [*params, page_size, (page - 1) * page_size])
    total = fetch_one(f"SELECT count(*)::int AS total FROM partner_staff WHERE {where}", params)["total"]
    return {"people": people, "total": total, "page": page, "pageSize": page_size}


def _staff_fields(value):
    value = obj(value)
    nrc = normalise_nrc(value.get("nrc"))
    if not is_nrc(nrc):
        fail(400, "Enter the NRC as 123456/78/9.", "invalid_nrc")
    return {"nrc": nrc, "employeeNumber": text(value.get("employeeNumber"), 40) or None, "name": text(value.get("name"), 120) or None}


def _save_staff_list(partner_id, staff_list, actor):
    setting = get_setting("partners")
    set_setting("partners", {**setting, "list": [{**entry, "staffList": staff_list} if entry.get("id") == partner_id else entry for entry in setting.get("list") or []]}, actor)


def _recount_staff_list(partner_id, version, actor):
    count = fetch_one("SELECT count(*)::int AS count FROM partner_staff WHERE partner_id = %s AND list_version = %s", [partner_id, version])["count"]
    previous = obj(next((entry.get("staffList") for entry in get_setting("partners").get("list") or [] if entry.get("id") == partner_id), None))
    stamp = iso_string(now())
    staff_list = {**previous, "version": version, "count": count, "editedAt": stamp, "editedByName": obj(actor).get("name") or None, "uploadedAt": previous.get("uploadedAt") or stamp}
    _save_staff_list(partner_id, staff_list, actor)
    return staff_list


def _refuse_duplicate(partner_id, version, nrc, except_id=None):
    taken = fetch_one("SELECT id FROM partner_staff WHERE partner_id = %s AND list_version = %s AND nrc = %s" + (" AND id <> %s" if except_id else "") + " LIMIT 1", [partner_id, version, nrc, *([except_id] if except_id else [])])
    if taken:
        fail(409, "Someone with this NRC is already on the list.", "already_listed")


def add_staff_member(partner, value, actor):
    fields = _staff_fields(value)
    version = obj(partner.get("staffList")).get("version") or 1
    _refuse_duplicate(partner["id"], version, fields["nrc"])
    person = fetch_one(f"INSERT INTO partner_staff (partner_id, list_version, nrc, employee_number, name) VALUES (%s, %s, %s, %s, %s) RETURNING {_STAFF_COLUMNS}", [partner["id"], version, fields["nrc"], fields["employeeNumber"], fields["name"]])
    return {"person": person, "staffList": _recount_staff_list(partner["id"], version, actor)}


def _current_staff_row(partner, id):
    if not _LOOSE_ID.match(js_string(id)):
        fail(404, "That person isn’t on the list.", "not_found")
    row = fetch_one('SELECT id, nrc, employee_number AS "employeeNumber", name, list_version AS "listVersion" FROM partner_staff WHERE id = %s AND partner_id = %s AND list_version = %s LIMIT 1', [id, partner["id"], obj(partner.get("staffList")).get("version") or 0])
    if not row:
        fail(404, "That person isn’t on the list.", "not_found")
    return row


def update_staff_member(partner, id, value, actor):
    row = _current_staff_row(partner, id)
    fields = _staff_fields({"nrc": row["nrc"], "employeeNumber": row["employeeNumber"], "name": row["name"], **obj(value)})
    _refuse_duplicate(partner["id"], row["listVersion"], fields["nrc"], row["id"])
    person = fetch_one(f"UPDATE partner_staff SET nrc = %s, employee_number = %s, name = %s WHERE id = %s RETURNING {_STAFF_COLUMNS}", [fields["nrc"], fields["employeeNumber"], fields["name"], row["id"]])
    return {"person": person, "staffList": _recount_staff_list(partner["id"], row["listVersion"], actor)}


def remove_staff_member(partner, id, actor):
    row = _current_staff_row(partner, id)
    execute("DELETE FROM partner_staff WHERE id = %s", [row["id"]])
    return {"staffList": _recount_staff_list(partner["id"], row["listVersion"], actor)}


def replace_staff_list(partner_id, rows, actor):
    """Writes `rows` (parse_staff_csv) as the partner's next list version and removes the
    older ones in one transaction, then records the list's details on the partner."""
    partner = partner_by_id(partner_id)
    if not partner:
        fail(404, "Partner not found.", "not_found")
    version = (obj(partner.get("staffList")).get("version") or 0) + 1
    with transaction.atomic():
        for start in range(0, len(rows), 500):
            batch = rows[start:start + 500]
            values = ", ".join(["(%s, %s, %s, %s, %s)"] * len(batch))
            execute(f"INSERT INTO partner_staff (partner_id, list_version, nrc, employee_number, name) VALUES {values}", [item for row in batch for item in (partner_id, version, row["nrc"], row["employeeNumber"], row["name"])])
        execute("DELETE FROM partner_staff WHERE partner_id = %s AND list_version <> %s", [partner_id, version])
    staff_list = {"version": version, "uploadedAt": iso_string(now()), "uploadedByName": obj(actor).get("name") or None, "count": len(rows)}
    _save_staff_list(partner_id, staff_list, actor)
    return staff_list


# ---------------------------------------------------------------------------
# The partner's staff answering requests, api/_lib/preApproval.js:276-422
# ---------------------------------------------------------------------------


def _partner_filter(viewer):
    if viewer.get("scope") == "all":
        return "pre_approval IS NOT NULL", []
    if viewer.get("scope") != "partner" or not viewer.get("partnerId"):
        return "false", []
    return "pre_approval->>'partnerId' = %s", [viewer["partnerId"]]


def _zambian(row):
    return is_zambian(obj(obj(row.get("data")).get("employmentInfo")).get("nationality"))


def _or_none(value):
    return value if js_truthy(value) else None


def to_request(row):
    """Only what the partner needs to say whether this person works there. Keys the case's
    preApproval lacks are left out, as `undefined` is in Node's JSON."""
    personal, employment, pre = obj(obj(row.get("data")).get("personalInfo")), obj(obj(row.get("data")).get("employmentInfo")), obj(row.get("preApproval"))
    zambian = _zambian(row)
    return {
        "id": row["id"], "reference": row["reference"], "version": row["version"], "applicantName": row["applicantName"],
        "nrc": _or_none(personal.get("nrc")) if zambian else None,
        "passportNumber": None if zambian else _or_none(personal.get("passportNumber")),
        "employerName": _or_none(employment.get("employerName")),
        "amount": row["amount"], "tenure": row["tenure"], "monthlyInstalment": row["monthlyInstalment"], "submittedAt": row["submittedAt"],
        "partnerId": pre.get("partnerId", OMIT), "partnerName": pre.get("partnerName", OMIT), "stage": pre.get("stage", OMIT),
        "staffMatch": _or_none(pre.get("staffMatch")), "partnerDecision": _or_none(pre.get("partnerDecision")), "overLimit": _or_none(pre.get("overLimit")),
    }


def partner_requests(viewer, view="pending"):
    """pending: waiting for the partner (oldest first, up to 200). recent: the last 50 answered."""
    scope, params = _partner_filter(viewer)
    stage = "pre_approval->'partnerDecision' IS NOT NULL" if view == "recent" else "pre_approval->>'stage' = 'partner' AND status = 'submitted'"
    order, limit = ("updated_at DESC", 50) if view == "recent" else ("submitted_at", 200)
    return [to_request(application_row(row)) for row in fetch_all(f"SELECT * FROM applications WHERE ({scope}) AND ({stage}) ORDER BY {order} LIMIT {limit}", params)]


def _partner_application(viewer, application_id):
    scope, params = _partner_filter(viewer)
    return application_row(fetch_one(f"SELECT * FROM applications WHERE id = %s AND ({scope}) LIMIT 1", [application_id, *params]))


def _pending_request(viewer, application_id):
    if not _LOOSE_ID.match(js_string(application_id)):
        fail(404, "Request not found.", "not_found")
    application = _partner_application(viewer, application_id)
    # Only while it waits for them: once answered, the details are no longer theirs to see.
    if not application or obj(application.get("preApproval")).get("stage") != "partner" or application["status"] != "submitted":
        fail(404, "Request not found, or already answered.", "not_found")
    return application


def _partner_documents(application_id):
    rows = [application_row(row) for row in fetch_all("SELECT * FROM application_documents WHERE application_id = %s AND slot = ANY(%s::text[])", [application_id, list(PARTNER_DOCUMENT_SLOTS)])]
    return current_documents([row for row in rows if row.get("source") != "system"])


def partner_request_detail(viewer, application_id):
    """Who the person is, what they said about their job, and their ID, photo and payslips."""
    application = _pending_request(viewer, application_id)
    personal, employment = obj(obj(application.get("data")).get("personalInfo")), obj(obj(application.get("data")).get("employmentInfo"))
    return {
        **to_request(application),
        "applicant": {
            "firstName": _or_none(personal.get("firstName")), "middleName": _or_none(personal.get("middleName")), "surname": _or_none(personal.get("surname")),
            "nationality": employment.get("nationality") if js_truthy(employment.get("nationality")) else "Zambia",
            "birthDate": _or_none(personal.get("birthDate")), "phone": _or_none(personal.get("phone")),
            "occupation": _or_none(employment.get("occupation")), "employerName": _or_none(employment.get("employerName")),
        },
        "documents": [{"id": row["id"], "slot": row["slot"], "label": row["label"], "filename": row["filename"], "contentType": row["contentType"]} for row in _partner_documents(application["id"])],
    }


def partner_request_document(viewer, application_id, document_id):
    application = _pending_request(viewer, application_id)
    document = next((row for row in _partner_documents(application["id"]) if row["id"] == document_id), None)
    if not document:
        fail(404, "Document not found.", "not_found")
    return application, document


def _version_of(value):
    # JS Number(input.version): undefined (absent) is NaN, never equal to a version.
    return js_to_number(value["version"]) if "version" in value else float("nan")


def decide_request(viewer, application_id, value, *, origin=None):
    """`confirm` moves the case to offer issuance, or (above the pre-approved limit) to the
    usual review with the confirmation on record; `refuse` (with a reason) takes it off the
    route to the usual review."""
    value = obj(value)
    if not _LOOSE_ID.match(js_string(application_id)):
        fail(404, "Request not found.", "not_found")
    application = _partner_application(viewer, application_id)
    if not application:
        fail(404, "Request not found.", "not_found")
    pre = obj(application.get("preApproval"))
    if pre.get("stage") != "partner" or application["status"] != "submitted":
        fail(409, "This request has already been answered, or the case has moved on.", "invalid_state")
    if _version_of(value) != application["version"]:
        fail(409, "This request has changed. Refresh and try again.", "stale")
    confirmed = value.get("decision") == "confirm"
    if not confirmed and value.get("decision") != "refuse":
        fail(400, "Confirm or refuse the request.", "invalid_input")
    note = text(value.get("note"), 500)
    if not confirmed and js_length(note) < 3:
        fail(400, "Say why you can’t confirm this person.", "note_required")
    employee_number = text(value.get("employeeNumber"), 40) or obj(pre.get("staffMatch")).get("employeeNumber") or None
    decision = {"confirmed": confirmed, "note": note or None, "employeeNumber": employee_number if confirmed else None, "byName": viewer["name"], "by": viewer["id"], "at": iso_string(now())}
    partner_name, over_limit = js_string(pre.get("partnerName")), pre.get("overLimit")
    if not confirmed:
        nxt = {**pre, "stage": "review", "partnerDecision": decision, "reason": f"{partner_name} did not confirm employment: {note}"}
    elif js_truthy(over_limit):
        nxt = {**pre, "stage": "review", "partnerDecision": decision, "reason": over_limit}
    else:
        nxt = {**pre, "stage": "issue", "partnerDecision": decision}
    updated = save_pre_approval(application, nxt)
    if not updated:
        fail(409, "This request has changed. Refresh and try again.", "stale")
    if confirmed:
        message = f"{partner_name} confirmed employment" + (f" (employee no. {employee_number})" if employee_number else "") + (f": {note}" if note else "") + ". " + (f"It goes through the usual review: {js_string(over_limit)}" if js_truthy(over_limit) else "Ready to issue the offer.")
    else:
        message = f"{partner_name} did not confirm employment: {note}. It goes through the usual review."
    add_event(application_id=application_id, actor=viewer, type="status", message=message)
    if confirmed and not js_truthy(over_limit):
        notify_users(credit_staff_ids(permission="offers.issue", branch_id=application.get("branchId")), type="pre_approval_ready", title=f"Issue the offer: {application['reference']}", body=f"{application['applicantName']}, confirmed by {partner_name}", application_id=application_id, origin=origin)
    return to_request(updated)
