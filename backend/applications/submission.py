"""File a completed draft under the same public/assisted submission contract."""
import logging
import math
import uuid

from django.db import transaction

from accounts.kyc_lib import application_kyc, draft_lookup, forget_draft_lookup, read_path
from accounts.verification import contact_of, refuse_staff_email
from configuration.blob import copy_blob, delete_blobs_for_draft
from configuration.legal import current_consent_version
from core.contract import documented
from core.http import body, fail
from core.json import dumps
from core.kv import kv
from core.rbac import staff_with
from core.security._js import js_string, js_truthy
from core.security.client_ip import client_ip
from core.security.otp import check_otp, consume_otp
from core.settings_store import get_setting
from staff.db import execute, fetch_one, is_uuid, now
from staff.inputs import email as parse_email, text
from staff.links import app_origin
from staff.views.users import js_to_number
from core.after import enqueue  # noqa: F401 - re-exported for the workflow routes
from core.task_payload import actor_ref, request_context
from core.audit import record_audit
from workflow.definition import resolve_state, state_documents
from workflow.versions import get_published_workflow
from integrations.effective import today
from integrations.snapshots import capture
from .applicant_rules import crb_applies
from .collateral import collateral_errors, collateral_requirement, stamp_collateral
from .crb_provider import get_crb
from .customer import vocabulary
from .documents import describe_slot, is_collateral_proof_slot, requestable_slots, required_slots, slot_from_draft_path
from .draft_public import resolve_token_auth
from .draft_store import applicant_from_data, attribution_for, get_branches, resolve_referral, unindex
from .eligibility import affordability_error, amount_of, eligibility_for, format_number, price_loan, read_figures
from .identity import describe_flags, identity_flags
from .lms import get_lms
from .matching import check_submission
from .preapproval import initial_pre_approval
from .products import obj
from .loan_purposes import purpose_row
from .purpose_submission import wanted_purpose
from .records import add_event, application_row, next_reference
from .tasks import send_stage_documents, submission_followup, verify_taxpayer

log = logging.getLogger(__name__)


def attached_draft_paths(value, found=None):
    found = set() if found is None else found
    if isinstance(value, list):
        for child in value:
            attached_draft_paths(child, found)
    elif isinstance(value, dict):
        if isinstance(value.get("__draftFile__"), str):
            found.add(value["__draftFile__"])
        else:
            for child in value.values():
                attached_draft_paths(child, found)
    return found


def delete_draft(address, draft, token):
    aliases = list(dict.fromkeys([*(obj(draft).get("aliases") or []), address]))
    for alias in aliases:
        kv.delete(f"draft:{alias}")
    if token:
        kv.delete(f"draftToken:{token}")
    unindex(obj(draft).get("id"))
    if draft:
        try:
            delete_blobs_for_draft(draft)
        except Exception:
            log.warning("[submit] draft files not removed")


@documented("POST", "/api/v1/applications")
def submit(request):
    value = body(request)
    auth = resolve_token_auth(request)
    if not auth:
        fail(401, "Your session has expired. Save your application again and resubmit.", "invalid_token")
    staff = staff_with(request, "applications.assist") if js_truthy(value.get("assisted")) else None
    if js_truthy(value.get("assisted")) and not staff:
        fail(403, "Your role can’t submit applications for customers. Sign in as an agent or relationship manager (with two-step sign-in set up, if your role needs it).", "forbidden")
    key, form, data, loan = text(value.get("submissionKey"), 100), value.get("loanType"), value.get("data"), obj(value.get("loanData"))
    amount, tenure = js_to_number(loan.get("amount")), js_to_number(loan.get("tenure"))
    if len(key) < 8:
        fail(400, "Missing submission key.", "invalid_input")
    if form not in ("personal", "business") or not isinstance(data, (dict, list)):
        fail(400, "Choose a loan product.", "invalid_input")
    existing = fetch_one("SELECT id,reference FROM applications WHERE submission_key=%s LIMIT 1", [key])
    if existing:
        asked = purpose_row(existing["id"])
        return {**existing, "duplicate": True, **({"purpose": asked["purpose"]} if asked else {})}
    if js_string(loan.get("productId") or "").startswith("match-"):
        fail(400, "Choose one of the loans you qualify for before submitting.", "product_unavailable")
    configuration = today()  # one reading: what is checked below is what the application keeps
    product = next((product for product in configuration.products if product["id"] == (text(loan.get("productId"), 40) or form)), None)
    if not product or not product["enabled"] or product["form"] != form:
        fail(400, "This loan product isn’t available at the moment.", "product_unavailable")
    if not math.isfinite(amount) or amount < product["minAmount"] or amount > product["maxAmount"]:
        fail(400, f"Choose an amount between K{format_number(product['minAmount'])} and K{format_number(product['maxAmount'])}.", "invalid_amount")
    if not math.isfinite(tenure) or not tenure.is_integer() or tenure < product["minTenure"] or tenure > product["maxTenure"]:
        fail(400, f"Choose a tenure between {product['minTenure']} and {product['maxTenure']} months.", "invalid_tenure")
    price = price_loan(amount, tenure, product)
    plan = wanted_purpose(value, product)  # None for a normal loan, and then nothing below differs
    route = "match" if js_truthy(loan.get("matchType")) else "finder"
    commitments = amount_of(loan.get("commitments"))
    if commitments is None:
        fail(400, "Commitments must be a non-negative amount.", "invalid_amount")
    stated = {"income": loan.get("income"), "commitments": commitments}
    if route == "finder" and not plan and (error := affordability_error(product, read_figures(stated), amount, tenure)):
        fail(400, error, "not_eligible")
    applicant = applicant_from_data(form, data)
    if len(applicant["name"].encode("utf-16-le")) // 2 < 2 or not parse_email(applicant["email"]):
        fail(400, "The applicant’s name and email are required.", "invalid_input")
    refuse_staff_email(applicant["email"])
    address = auth["email"]
    if address != applicant["email"]:
        fail(409, "The email on your application changed since it was last saved. Wait a moment and submit again.", "email_changed")
    draft = kv.get(f"draft:{address}")
    verified = obj(draft).get("verified")
    contact = contact_of(form, data)
    contact_verification = verified if verified and verified.get("channel") and verified.get("value") and contact.get(verified["channel"]) == verified["value"] else None
    if not staff and not contact_verification and get_setting("customerOptions").get("verifyAtStart") is not False:
        message = f"You changed your {'phone number' if verified['channel'] == 'phone' else 'email address'} after confirming it. Confirm the new one with a code before you submit." if verified else "Confirm your email address or phone number with a code before you submit."
        fail(409, message, "verification_required")
    counted = commitments
    if plan:
        plan.read(form=form, data=data, company=applicant["companyName"], verified=contact_verification, staff=staff, address=address)
        affordability = plan.affordable(product, income=amount_of(loan.get("income")), commitments=commitments, amount=amount, tenure=tenure)
        if route == "finder" and not affordability["passes"]:
            fail(400, affordability["reason"], "not_eligible")
        counted = float(affordability["commitments"]["remaining"])
        stated = {**stated, "commitments": counted}
    attached, refs = attached_draft_paths(data), {}
    for path, ref in obj(obj(draft).get("documents")).items():
        slot = slot_from_draft_path(path)
        if slot and path in attached:
            refs[slot] = ref
    missing = [slot for slot in required_slots(product, data) if not js_truthy(refs.get(slot))]
    if missing:
        fail(400, "These documents haven’t finished uploading: " + ", ".join(describe_slot(product, slot)["label"] for slot in missing) + ". Wait a moment and submit again.", "missing_documents")
    catalog = configuration.catalog
    problems = list(collateral_errors(product, data, amount, catalog).values())
    if problems:
        fail(400, problems[0], "invalid_collateral")
    from .guarantors import asks_for_guarantors, clean_guarantors, guarantor_errors
    data = obj(data)
    if collateral_requirement(product, amount) == "none":
        data.pop("collateral", None)
    else:
        data["collateral"] = {"items": stamp_collateral(data, catalog)}
    problems = list(guarantor_errors(product, data).values())
    if problems:
        fail(400, problems[0], "invalid_guarantors")
    if asks_for_guarantors(product):
        data["guarantors"] = clean_guarantors(data)
    else:
        data.pop("guarantors", None)
    asked = {entry["slot"] for entry in requestable_slots(product, data)}
    pledged = len(obj(data.get("collateral")).get("items") or [])
    purpose_documents = plan.documents(refs) if plan else {}
    refs = {slot: ref for slot, ref in refs.items() if slot in asked or is_collateral_proof_slot(slot, pledged) or slot in purpose_documents}
    def kept_analysis(slot, ref):
        kept = kv.get(f"aiAnalysis:{address}:{slot}")
        return kept.get("analysis") if kept and kept.get("filename") == ref.get("filename") and kept.get("size") == ref.get("size") else None
    analysed = [{"slot": slot, "docType": describe_slot(product, slot)["docType"], "aiAnalysis": kept_analysis(slot, ref)} for slot, ref in refs.items()]
    qualification = check_submission(product, route=route, data=data, documents=analysed, stated=stated, amount=amount, tenure=tenure, accept_document_issues=loan.get("acceptDocumentIssues") is True, catalog=configuration.valuing_drafts())
    if qualification["error"]:
        fail(400, qualification["error"], "not_eligible")
    figures = read_figures({"income": qualification["income"], "commitments": counted})
    qualified = eligibility_for(product, figures)
    if plan:
        plan.affordable(product, income=qualification["income"], commitments=commitments, amount=amount, tenure=tenure)
        figures = {**figures, "commitments": commitments}  # what they said they owe; the assessment says what was counted
    data["eligibility"] = {**figures, "budget": qualified["budget"], "maxAmount": qualified["maxAmount"], "repaymentShare": product["eligibility"]["repaymentShare"], **{key: entry for key, entry in qualification.items() if key not in ("error", "income")}}
    wanted = obj(value.get("consents"))
    if not js_truthy(wanted.get("dataProcessing")):
        fail(400, "Please accept the terms before submitting.", "consent_required")
    code_required = bool(staff) and get_setting("customerOptions").get("assistedConsentCode") is not False
    if staff and not code_required and not js_truthy(wanted.get("agentConfirmed")):
        fail(400, "Confirm the customer agrees to this application and the terms.", "agent_confirmation_required")
    if code_required:
        code = text(value.get("consentCode"), 12)
        if not code:
            fail(400, "Enter the code we emailed to the customer to confirm they agree.", "consent_code_required")
        error = check_otp(email=address, code=code, purpose="consent", request=request)
        if error:
            fail(error["status"], error["message"].replace("The code entered", "The customer’s code"), "invalid_consent_code")
    point = obj(value.get("location"))
    latitude, longitude = (js_to_number(point.get(key)) if key in point else math.nan for key in ("latitude", "longitude"))
    if not point or not math.isfinite(latitude) or abs(latitude) > 90 or not math.isfinite(longitude) or abs(longitude) > 180:
        fail(400, "We need your location to submit. Allow location for this site, then submit again.", "location_required")
    starter = obj(obj(draft).get("attribution"))
    active = application_row(fetch_one("SELECT * FROM users WHERE id=%s AND status='active' LIMIT 1", [starter["sourcedBy"]])) if starter.get("startedByStaff") and is_uuid(starter.get("sourcedBy")) else None
    attributed_to = staff or active or (resolve_referral(value["referralCode"]) if js_truthy(value.get("referralCode")) else None)
    attribution = attribution_for(attributed_to, attributed_to.get("referralCode")) if attributed_to else attribution_for(None)
    picked = js_string(value.get("branchId") if value.get("branchId") is not None else "").strip()
    if picked and not any(branch["id"] == picked and branch.get("active") is not False for branch in get_branches()):
        fail(400, "Choose one of our branches, or leave it blank.", "invalid_branch")
    branch_id = obj(attributed_to).get("branchId") or picked or None
    id, documents = str(uuid.uuid4()), []
    for slot, ref in refs.items():
        described = purpose_documents.get(slot) or describe_slot(product, slot)
        copied = copy_blob(ref, f"applications/{id}/{slot}-{ref['filename']}")
        documents.append({"application_id": id, "slot": slot, "doc_type": described["docType"], "label": described["label"], **copied, "filename": ref["filename"], "content_type": ref.get("contentType") or None, "size": ref.get("size") or None, "source": "staff" if staff else "applicant", "uploaded_by": obj(staff).get("id"), "ai_analysis": dumps(kept_analysis(slot, ref))})
    customer = fetch_one("SELECT id FROM users WHERE email=%s AND role='customer' LIMIT 1", [address])
    flow = get_published_workflow()
    start = resolve_state(flow["definition"], flow["definition"]["start"], form)
    consent_version, crb_consent, pre_approval = current_consent_version(), get_setting("crb"), None if plan else initial_pre_approval(product)
    flags = identity_flags(loan_type=form, data=data, email=address, phone=applicant["phone"])
    entry = draft_lookup(obj(draft).get("id"))
    kyc = application_kyc(entry, read_path(data, obj(entry).get("idField")))
    with transaction.atomic():
        reference = next_reference()
        values = {"id": id, "reference": reference, "submission_key": key, "loan_type": form, "product_id": product["id"], "customer_id": obj(customer).get("id"), "applicant_email": address, "applicant_name": applicant["name"], "applicant_phone": applicant["phone"], "company_name": applicant["companyName"], "amount": amount, "tenure": int(tenure), "total_repayable": price["total"], "monthly_instalment": price["monthly"], "data": dumps(data), "channel": attribution["channel"], "sourced_by": attribution["sourcedBy"], "assigned_rm": attribution["assignedRm"], "referral_code": attribution["referralCode"], "branch_id": branch_id, "status": flow["analysis"]["categories"][start["id"]], "state": start["id"], "workflow_version": flow["version"], "state_entered_at": now(), "lms_sync_status": "waiting" if get_lms() else "not_configured", "pre_approval": dumps(pre_approval), "contact_verification": dumps(contact_verification), "identity_flags": dumps(flags), "kyc": dumps(kyc)}
        json_columns = {"data", "pre_approval", "contact_verification", "identity_flags", "kyc"}
        application = application_row(fetch_one(f"INSERT INTO applications ({','.join(values)}) VALUES ({','.join('%s::jsonb' if key in json_columns else '%s' for key in values)}) RETURNING *", list(values.values())))
        capture(id, configuration, product, reason="submitted", actor=staff)
        stored = {}
        for document in documents:
            stored[document["slot"]] = fetch_one(f"INSERT INTO application_documents ({','.join(document)}) VALUES ({','.join('%s::jsonb' if key == 'ai_analysis' else '%s' for key in document)}) RETURNING id", list(document.values()))["id"]
        if plan:
            plan.save(id, stored, stated={"income": qualification["income"], "commitments": commitments}, actor=staff)
        method = "applicant_checkbox" if not staff else "customer_code" if code_required else "agent_confirmed"
        consent_rows = [("data_processing", True)] + ([("draft_contact", True)] if obj(draft).get("contactConsent") else []) + [("location", True)] + ([("partner_notice", True)] if pre_approval else [])
        if get_crb() and crb_applies(form, data):
            consent_rows += [("crb", js_truthy(wanted.get("crb")))] if crb_consent.get("askConsent") else [("crb_notice", True)]
        for kind, granted in consent_rows:
            version = consent_version if kind == "data_processing" else draft["contactConsent"]["version"] if kind == "draft_contact" else vocabulary()["consents"][kind]["version"]
            execute("INSERT INTO consents(application_id,type,granted,notice_version,method,captured_by,ip) VALUES (%s,%s,%s,%s,%s,%s,%s)", [id, kind, granted, version, method, obj(staff).get("id"), client_ip(request)])
        accuracy = js_to_number(point.get("accuracy")) if "accuracy" in point else math.nan
        rounded_accuracy = math.floor(accuracy + .5) if math.isfinite(accuracy) else None
        execute("INSERT INTO locations(application_id,source,latitude,longitude,accuracy_meters,note,captured_by,captured_by_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", [id, "field_visit" if staff else "applicant", f"{latitude:.6f}", f"{longitude:.6f}", rounded_accuracy, "Captured by the agent when submitting" if staff else None, obj(staff).get("id"), obj(staff).get("name")])
        message = "GPS location recorded at submission" + (" by the agent’s device" if staff else "") + f": {latitude:.6f}, {longitude:.6f}" + (f", accurate to about {rounded_accuracy} m" if rounded_accuracy is not None else "")
        add_event(application_id=id, actor=staff, type="location", message=message, detail={"latitude": latitude, "longitude": longitude, "accuracy": accuracy if js_truthy(accuracy) else None})
        if flags:
            add_event(application_id=id, type="note", message=f"ID and contact check: {describe_flags(flags)}. Make sure the applicant is who they say they are.")
        add_event(application_id=id, actor=staff, type="status", to_status="submitted", message=f"Submitted by {staff['name']} on the customer’s behalf" if staff else "Application submitted", visible_to_customer=True)
    if staff:
        consume_otp("consent", address)
    forget_draft_lookup(obj(draft).get("id"))
    delete_draft(address, draft, auth["token"])
    record_audit(request=request, actor=staff, action="application.submitted", entity_type="application", entity_id=id, detail={"reference": reference, "channel": attribution["channel"], **(plan.summary() if plan else {})})
    origin = app_origin(request)
    enqueue(verify_taxpayer, id)
    enqueue(submission_followup, id, origin, obj(staff).get("name"))
    if state_documents(start, flow["definition"]):
        enqueue(send_stage_documents, id, origin, actor_ref(staff), request_context(request))
    if plan:
        plan.announce(application, origin, staff)
    # The page checks this: a backend that doesn't know loan purposes would leave it out.
    return {"id": id, "reference": reference, **({"purpose": plan.purpose} if plan else {})}


ROUTES = [("POST", "/applications", submit)]
