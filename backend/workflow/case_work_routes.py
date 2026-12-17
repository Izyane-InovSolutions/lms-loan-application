"""Offer conditions, signed early-offer acceptance, collateral valuations and legal records
(api/_handlers/workflow.js: setCondition, acceptEarlyOffer/acceptFromSignedOffer,
saveValuation, uploadValuationReport, saveLegal, uploadLegalDocument).

Approved difference (#12): a monetary field written with a minus sign ("-5") is refused with
the same 400 as any other invalid amount, where Node strips the sign and saves 5. A value
too large to be a finite number is refused the same way rather than stored as null.
"""
import math
import re

from core.after import enqueue
from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.json import dumps
from core.rbac import require_permission, require_user
from core.security._js import iso_string, js_date_parse, js_string, js_trim, js_truthy
from core.settings_store import get_setting
from core.task_payload import request_context
from staff.db import execute, fetch_one, now
from staff.inputs import text
from staff.links import app_origin
from staff.notify import OPEN_STATUSES, credit_staff_ids, follower_ids
from staff.views.users import js_to_number
from applications.appraisal import LEGAL_CHECKS, legal_documents_of
from applications.cases import load_case
from applications.collateral import collateral_items, item_label
from applications.conditions import conditions_of, open_conditions
from applications.early_offer import accept_through_early_offer
from applications.eligibility import format_number
from applications.preapproval import assert_not_held
from applications.prescreen import run_prescreen
from applications.products import build_collateral_catalog, obj
from applications.records import add_event, application_row, find_visible_application
from applications.tasks import notify_staff, send_stage_documents
from configuration.blob import put_blob
from configuration.upload import read_single_upload
from .action_routes import hand_to_lms
from .runtime import case_workflow

# src/config/underwriting.js
LEGAL_ROLES = [("advocate", "Advocate"), ("conveyancer", "Conveyancer"), ("legal_officer", "Legal officer"), ("other", "Other")]
VALUATION_METHODS = [("market", "Market comparison"), ("income", "Income"), ("cost", "Cost"), ("other", "Other")]
LEGAL_SLOT_PATTERN = re.compile(r"(?:title_deed|search_report|legal_opinion|other_[0-9]{1,2})\Z")


def collateral_catalog():
    return build_collateral_catalog(get_setting("collateral"))


def js_entries(value):
    """`Object.entries(value && typeof value === 'object' ? value : {})`."""
    if isinstance(value, dict):
        return list(value.items())
    if isinstance(value, list):
        return [(str(index), item) for index, item in enumerate(value)]
    return []


def plain_object(value):
    """`value && typeof value === 'object' ? value : {}` for reading named properties."""
    return value if isinstance(value, dict) else {}


def entry_at(container, position):
    """`container?.[position]` for a jsonb object keyed "0", "1", … (or a legacy array)."""
    if isinstance(container, list):
        return container[position] if 0 <= position < len(container) else None
    return obj(container).get(str(position))


# ---------------------------------------------------------------------------
# Offer conditions
# ---------------------------------------------------------------------------


@documented("POST", "/api/v1/applications/{id}/conditions/{conditionId}")
def set_condition(request, id, conditionId):
    """Ticks one of the offer's conditions off (or back on), with a note of what was seen.
    When the last is met and booking was waiting for it, the LMS hand-off goes now."""
    viewer = require_user(request, any_permission=["cases.work", "cases.disburse"])
    application = find_visible_application(viewer, id, change=True)
    assert_not_held(viewer, application)
    conditions = conditions_of(application)
    condition = next((entry for entry in conditions if obj(entry).get("id") == conditionId), None)
    if not condition:
        fail(404, "That condition isn’t on this offer.", "not_found")
    value = body(request)
    met = value.get("met") is not False
    note = text(value.get("note"), 500) or None
    if application.get("lmsSyncStatus") == "synced" and not met:
        fail(409, "The loan is already booked in the LMS.", "invalid_state")
    at = iso_string(now())
    following = [{**entry, "met": met, "note": note, "by": viewer["id"], "byName": viewer["name"], "at": at} if obj(entry).get("id") == condition["id"] else entry for entry in conditions]
    # Against the version read, so two people ticking at once can't lose a tick.
    row = fetch_one("UPDATE applications SET checks=%s::jsonb, version=%s, updated_at=%s WHERE id=%s AND version=%s RETURNING *",
        [dumps({**obj(application.get("checks")), "conditions": following}), application["version"] + 1, now(), application["id"], application["version"]])
    if not row:
        fail(409, "Someone else changed this case just now. Refresh and try again.", "stale")
    updated = application_row(row)
    add_event(application_id=application["id"], actor=viewer, type="condition", message=f"{'Condition met' if met else 'Condition reopened'}: {condition['text']}" + (f" ({note})" if note else ""))
    record_audit(request=request, actor=viewer, action="application.condition_met" if met else "application.condition_reopened", entity_type="application", entity_id=application["id"], detail={"condition": condition["id"]})
    checks = obj(updated.get("checks"))
    if not open_conditions(updated) and checks.get("lmsWaitsForConditions"):
        execute("UPDATE applications SET checks=%s::jsonb WHERE id=%s", [dumps({**checks, "lmsWaitsForConditions": False}), application["id"]])
        add_event(application_id=application["id"], actor=viewer, type="lms", message="Every condition is met: booking the loan in the LMS")
        hand_to_lms(updated, viewer)
    return load_case(application["id"], viewer)


# ---------------------------------------------------------------------------
# Signed early offer
# ---------------------------------------------------------------------------


def accept_early_offer(request, application_id, *, send_documents=True, actor=None):
    """Accepts the offer through the customer's signed early offer document, then does what
    any acceptance does: the audit entry, staff told, the next state's documents and the LMS
    hand-off. True when the offer was accepted."""
    accepted = accept_through_early_offer(application_id)
    if not accepted:
        return False
    application, document = accepted["application"], accepted["document"]
    record_audit(request=request, actor=actor, action="application.offer_accepted", entity_type="application", entity_id=application["id"], detail={"reference": application["reference"], "through": document["label"]})
    origin = app_origin(request)
    recipients = follower_ids(application) or credit_staff_ids(branch_id=application.get("branchId"))
    enqueue(notify_staff, recipients, {"type": "offer_accepted", "title": f"{application['reference']}: offer accepted", "body": f"The customer signed the {document['label']}. Ready for payout.", "application_id": application["id"]}, origin)
    if send_documents:
        # Node sends these without an actor (sendStageDocuments(req, application)).
        enqueue(send_stage_documents, application["id"], origin, None, request_context(request))
    if accepted["target"].get("handToLms"):
        hand_to_lms(application)
    return True


@documented("POST", "/api/v1/applications/{id}/offer/accept-signed")
def accept_from_signed_offer(request, id):
    """Staff accept the offer from the customer's signed early offer document (the Loan Offer)
    where it wasn't accepted on its own: the case was already waiting when it became possible."""
    viewer = require_user(request)
    require_permission(viewer, "offers.record", "Your role can’t record acceptances.")
    application = find_visible_application(viewer, id, change=True)
    if not accept_early_offer(request, application["id"], actor=viewer):
        fail(409, "There is no signed offer on these terms to accept from.", "invalid_state")
    return load_case(application["id"], viewer)


# ---------------------------------------------------------------------------
# Valuations
# ---------------------------------------------------------------------------


def kwacha_field(value, label, *, required=False):
    """An officer's kwacha amount; None when optional and empty. Refuses (#12) a minus sign,
    and a value that is not a positive finite number."""
    if value in ("", None) and not required:
        return None
    raw = js_string("" if value is None else value)
    if re.search(r"[-−]", raw):
        fail(400, f"Enter the {label} in kwacha.", "invalid_input")
    amount = js_to_number(re.sub(r"[^0-9.]", "", raw))
    if not (amount > 0) or not math.isfinite(amount):
        fail(400, f"Enter the {label} in kwacha.", "invalid_input")
    return amount


def valuation_date(value, label, *, required=False):
    if not js_truthy(value) and not required:
        return None
    moment = js_date_parse(js_string(value if js_truthy(value) else ""))
    if moment is None or moment > now():
        fail(400, f"Enter the date {label}, not in the future.", "invalid_input")
    return iso_string(moment)[:10]


def appraised_item(application, index):
    """The collateral item an appraisal is about, by index; 404 when there is no such item."""
    items = collateral_items(application.get("data"))
    position = js_to_number(index)
    if not math.isfinite(position) or not float(position).is_integer() or not 0 <= position < len(items) or not items[int(position)]:
        fail(404, "That collateral item isn’t on this application.", "not_found")
    return int(position), items[int(position)]


def write_valuation(application_id, position, valuation):
    execute("UPDATE applications SET valuations=jsonb_set(valuations, %s::text[], %s::jsonb), updated_at=%s WHERE id=%s", [[str(position)], dumps(valuation), now(), application_id])


@documented("PUT", "/api/v1/applications/{id}/valuations/{index}")
def save_valuation(request, id, index):
    """The lender's valuation of one pledged collateral item (cases.work). From then on the
    item's lending value is worked out on the market value, so the rules run again. In an
    underwriting state the report must be attached first and the valuer's name is optional."""
    viewer = require_user(request, permission="cases.work")
    application = find_visible_application(viewer, id, change=True)
    assert_not_held(viewer, application)
    position, item = appraised_item(application, index)
    value = body(request)
    previous = obj(entry_at(application.get("valuations"), position))
    underwriting = obj(case_workflow(application)["state"]).get("work") == "underwriting"
    if underwriting and not js_truthy(previous.get("reportId")):
        fail(400, "Attach the valuation report first.", "report_required")
    valuer = text(value.get("valuer"), 120)
    if not underwriting and len(valuer.encode("utf-16-le")) // 2 < 2:
        fail(400, "Say who valued it: the valuer or firm.", "invalid_input")
    market_value = kwacha_field(value.get("marketValue"), "market value", required=True)
    forced_sale_value = kwacha_field(value.get("forcedSaleValue"), "forced-sale value")
    if forced_sale_value and forced_sale_value > market_value:
        fail(400, "The forced-sale value can’t be more than the market value.", "invalid_input")
    method = js_string(value["method"]) if js_truthy(value.get("method")) else None
    if method and not any(key == method for key, _ in VALUATION_METHODS):
        fail(400, "Choose how it was valued: market comparison, income, cost or other.", "invalid_input")
    given = plain_object(value.get("asset"))
    catalog = collateral_catalog()
    # The asset as the application describes it, unless the valuer's details say otherwise.
    asset = {
        "type": text(given.get("type"), 120) or obj(previous.get("asset")).get("type") or item_label(item, catalog),
        "assetId": text(given.get("assetId"), 120) or None,
        "owner": text(given.get("owner"), 160) or None,
        "description": text(given.get("description"), 500) or js_trim(js_string(item["description"] if js_truthy(item.get("description")) else "")),
        "location": text(given.get("location"), 200) or None,
    }
    if underwriting and len(asset["description"].encode("utf-16-le")) // 2 < 3:
        fail(400, "Describe the asset.", "invalid_input")
    valuation = {
        "asset": asset,
        "valuationAmount": kwacha_field(value.get("valuationAmount"), "valuation amount"),
        "method": method,
        "valuerCompany": text(value.get("valuerCompany"), 120) or None,
        "valuerLicence": text(value.get("valuerLicence"), 60) or None,
        "valuerContact": text(value.get("valuerContact"), 120) or None,
        "remark": text(value.get("remark"), 1000) or None,
        "valuer": valuer or None,
        "valuedOn": valuation_date(value.get("valuedOn"), "it was valued", required=True),
        "marketValue": market_value,
        "forcedSaleValue": forced_sale_value,
        "inspectedOn": valuation_date(value.get("inspectedOn"), "it was inspected"),
        "notes": text(value.get("notes"), 1000) or None,
        "reportId": previous.get("reportId") or None,
        "by": viewer["id"],
        "byName": viewer["name"],
        "at": iso_string(now()),
    }
    write_valuation(application["id"], position, valuation)
    stated = js_to_number(item.get("value"))
    stated = stated if math.isfinite(stated) and stated else 0
    by = ", ".join(part for part in (valuer, valuation["valuerCompany"]) if part)
    add_event(application_id=application["id"], actor=viewer, type="valuation",
        message=f"Valued collateral item {position + 1} ({item_label(item, catalog)}) at K{format_number(market_value)}" + (f" (the applicant estimated K{format_number(stated)})" if stated else "")
        + (f", by {by}" if valuer or valuation["valuerCompany"] else "") + (f", inspected {valuation['inspectedOn']}" if valuation["inspectedOn"] else ""))
    record_audit(request=request, actor=viewer, action="application.collateral_valued", entity_type="application", entity_id=application["id"], detail={"reference": application["reference"], "item": position, "marketValue": market_value})
    # The lending value is a rule input.
    run_prescreen(application["id"], actor=viewer)
    return load_case(application["id"], viewer)


def file_staff_document(application, viewer, *, pathname, slot, doc_type, label, file):
    stored = put_blob(pathname, file["data"], contentType=file["contentType"])
    return fetch_one("""INSERT INTO application_documents(application_id,slot,doc_type,label,pathname,url,filename,content_type,size,source,uploaded_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'staff',%s) RETURNING id""", [application["id"], slot, doc_type, label, stored["pathname"], stored["url"], file["filename"], file["contentType"], file["size"], viewer["id"]])


@documented("POST", "/api/v1/applications/{id}/valuations/{index}/report")
def upload_valuation_report(request, id, index):
    """The valuer's report for one collateral item: filed on the case (slot valuation.<index>)
    and linked to its valuation. A newer one replaces it."""
    viewer = require_user(request, permission="cases.work")
    application = find_visible_application(viewer, id, change=True)
    assert_not_held(viewer, application)
    position, _ = appraised_item(application, index)
    file = read_single_upload(request)["file"]
    document = file_staff_document(application, viewer, pathname=f"applications/{application['id']}/valuation-{position}-{file['filename']}", slot=f"valuation.{position}",
        doc_type="valuation", label=f"Collateral {position + 1} valuation report", file=file)
    linked = {**obj(entry_at(application.get("valuations"), position)), "reportId": str(document["id"])}
    write_valuation(application["id"], position, linked)
    add_event(application_id=application["id"], actor=viewer, type="document", message=f"Added the valuation report for collateral item {position + 1}")
    return load_case(application["id"], viewer)


# ---------------------------------------------------------------------------
# Legal records: one per pledged asset, at verifications.legal[index] (legal.verify)
# ---------------------------------------------------------------------------


def legal_choice(value, choices, message):
    if value is None or value == "":
        return None
    if not any(key == value for key, _ in choices):
        fail(400, message, "invalid_input")
    return value


def write_legal(application_id, position, record):
    """One asset's legal record in one statement, so a check on another asset isn't lost."""
    execute("""UPDATE applications SET verifications=jsonb_set(verifications || jsonb_build_object('legal', coalesce(verifications->'legal','{}'::jsonb)), %s::text[], %s::jsonb),
        updated_at=%s WHERE id=%s""", [["legal", str(position)], dumps(record), now(), application_id])


def fresh_legal(application_id, position):
    row = fetch_one("SELECT verifications FROM applications WHERE id=%s", [application_id])
    return entry_at(obj(obj(obj(row).get("verifications")).get("legal")), position)


def assert_open_for_legal(application):
    """A closed case (declined, withdrawn, paid out…) keeps its legal records as they were."""
    if application["status"] not in OPEN_STATUSES:
        fail(409, "This case is closed: its legal verification can no longer change.", "invalid_state")


@documented("PUT", "/api/v1/applications/{id}/legal/{index}")
def save_legal(request, id, index):
    """The legal verification of one pledged asset: title, verifier, the six checks, the
    documents' names (files are attached separately) and a remark."""
    viewer = require_user(request, permission="legal.verify")
    application = find_visible_application(viewer, id, change=True)
    assert_not_held(viewer, application)
    assert_open_for_legal(application)
    position, item = appraised_item(application, index)
    value = body(request)
    title, verified_by, checks = plain_object(value.get("title")), plain_object(value.get("verifiedBy")), plain_object(value.get("checks"))
    # Read again, so a document attached since the case was read isn't unlinked.
    documents = legal_documents_of(fresh_legal(application["id"], position))
    for key, entry in js_entries(value.get("documents")):
        if not LEGAL_SLOT_PATTERN.match(key):
            fail(400, "That isn’t a legal document slot.", "invalid_input")
        label = text(plain_object(entry).get("label"), 120)
        current = obj(documents.get(key))
        documents[key] = {"label": label or current.get("label") or "Other document", "required": js_truthy(current.get("required")), "documentId": current.get("documentId") or None}
    record = {
        "title": {"number": text(title.get("number"), 120) or None, "owner": text(title.get("owner"), 160) or None, "details": text(title.get("details"), 1000) or None},
        "verifiedBy": {
            "name": text(verified_by.get("name"), 120) or None,
            "firm": text(verified_by.get("firm"), 160) or None,
            "role": legal_choice(verified_by.get("role"), LEGAL_ROLES, "Choose the verifier’s role: advocate, conveyancer, legal officer or other."),
            "licence": text(verified_by.get("licence"), 60) or None,
        },
        "checks": {key: {"done": plain_object(checks.get(key)).get("done") is True, "note": text(plain_object(checks.get(key)).get("note"), 500) or None} for key, _ in LEGAL_CHECKS},
        "documents": documents,
        "remark": text(value.get("remark"), 1000) or None,
        "by": viewer["id"],
        "byName": viewer["name"],
        "at": iso_string(now()),
    }
    write_legal(application["id"], position, record)
    done = sum(1 for key, _ in LEGAL_CHECKS if record["checks"][key]["done"])
    add_event(application_id=application["id"], actor=viewer, type="verification", message=f"Saved the legal verification of collateral item {position + 1} ({item_label(item, collateral_catalog())}): {done} of {len(LEGAL_CHECKS)} checks done")
    record_audit(request=request, actor=viewer, action="application.legal_saved", entity_type="application", entity_id=application["id"], detail={"reference": application["reference"], "item": position, "checksDone": done})
    return load_case(application["id"], viewer)


@documented("POST", "/api/v1/applications/{id}/legal/{index}/documents/{slot}")
def upload_legal_document(request, id, index, slot):
    """Attaches a legal document to one pledged asset's slot (title_deed, search_report,
    legal_opinion, or other_<n>, added and named by the `label` field), filed on the case
    (slot legal.<index>.<slot>) and linked to the record. A newer one replaces the link."""
    viewer = require_user(request, permission="legal.verify")
    application = find_visible_application(viewer, id, change=True)
    assert_not_held(viewer, application)
    assert_open_for_legal(application)
    position, _ = appraised_item(application, index)
    key = slot or ""
    if not LEGAL_SLOT_PATTERN.match(key):
        fail(404, "That isn’t a legal document slot.", "not_found")
    uploaded = read_single_upload(request)
    fields, file = uploaded["fields"], uploaded["file"]
    # Read again after the upload, so a save made meanwhile isn't overwritten.
    previous = obj(fresh_legal(application["id"], position))
    documents = legal_documents_of(previous)
    entry = documents.get(key) or {"label": text(fields.get("label"), 120) or "Other document", "required": False, "documentId": None}
    label = entry["label"]
    document = file_staff_document(application, viewer, pathname=f"applications/{application['id']}/legal-{position}-{key}-{file['filename']}", slot=f"legal.{position}.{key}",
        doc_type="legal", label=f"Collateral {position + 1} {label[:1].lower()}{label[1:]}", file=file)
    write_legal(application["id"], position, {**previous, "documents": {**documents, key: {**entry, "documentId": str(document["id"])}}})
    add_event(application_id=application["id"], actor=viewer, type="document", message=f"Added the {label.lower()} for collateral item {position + 1}")
    record_audit(request=request, actor=viewer, action="application.legal_document_added", entity_type="application", entity_id=application["id"], detail={"reference": application["reference"], "item": position, "slot": key})
    return load_case(application["id"], viewer)


ROUTES = [
    ("POST", "/applications/:id/offer/accept-signed", accept_from_signed_offer),
    ("PUT", "/applications/:id/valuations/:index", save_valuation),
    ("POST", "/applications/:id/conditions/:conditionId", set_condition),
    ("POST", "/applications/:id/valuations/:index/report", upload_valuation_report),
    ("PUT", "/applications/:id/legal/:index", save_legal),
    ("POST", "/applications/:id/legal/:index/documents/:slot", upload_legal_document),
]
