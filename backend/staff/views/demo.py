"""Sample applications for walkthroughs (api/_handlers/demo.js): POST /demo/seed and
/demo/clear, only where demo sign-in is on. Every row is marked `data.__demo`, uses
@demo.los.local emails, and is removed by "Clear sample data".

The cases come from Node's linear congruential generator, seeded the same way and drawn in
the same order, so Django produces the same walkthrough Node does.
"""
from __future__ import annotations

import math
import time
import uuid

from django.db import transaction

from accounts.auth import demo_enabled
from applications.customer import vocabulary
from applications.eligibility import format_number, price_loan
from applications.facts import compute_facts
from applications.policy import evaluate_rules
from applications.products import defaults
from applications.records import next_reference
from applications.rulesets import flat_rules, get_published_ruleset
from configuration.blob import put_blob
from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.json import dumps
from core.rbac import require_user
from core.security._js import from_epoch_ms, iso_string
from staff.db import execute, fetch_all, fetch_one
from staff.views.users import js_to_number
from workflow.legacy import state_for_status
from workflow.versions import get_published_workflow

FIRST = ["Chanda", "Mwila", "Bwalya", "Mutale", "Thandiwe", "Kelvin", "Natasha", "Musonda", "Chipo", "Mulenga", "Lweendo", "Nkandu", "Kasonde", "Mapalo", "Temwani", "Chileshe", "Mubanga", "Namwinga", "Kondwani", "Luyando"]
LAST = ["Banda", "Phiri", "Mwale", "Zulu", "Tembo", "Lungu", "Mbewe", "Sakala", "Musonda", "Chanda", "Kalaba", "Mumba", "Daka", "Ngoma", "Sichone", "Mwansa"]
EMPLOYERS = ["Zambia Sugar", "ZESCO", "Ministry of Health", "Stanbic Bank", "Copperbelt University", "MTN Zambia", "Shoprite", "Lusaka City Council"]
COMPANIES = ["Kafue Agro Supplies", "Chisokone Hardware", "Mwinilunga Honey Co", "Lusaka Fresh Foods", "Copperbelt Logistics", "Kabwe Print Works", "Livingstone Tours", "Ndola Auto Parts"]
TOWNS = [
    {"name": "Lusaka", "lat": -15.4167, "lng": 28.2833},
    {"name": "Kitwe", "lat": -12.8024, "lng": 28.2132},
    {"name": "Ndola", "lat": -12.9587, "lng": 28.6366},
    {"name": "Kabwe", "lat": -14.4469, "lng": 28.4464},
    {"name": "Livingstone", "lat": -17.8419, "lng": 25.8543},
]
STATUS_MIX = ["submitted", "submitted", "in_review", "in_review", "info_requested", "pending_approval", "approved", "approved", "approved", "declined", "disbursed"]
SEED = 20260927
DAY_MS = 86400000
HOUR_MS = 3600000
SECOND_AGENT = "demo.dsa-2@demo.los.local"
REFUSED = ("Sample data is only available where demo access is on.", "demo_disabled")


def rng(seed):
    """Node's `rng(seed)`: exact in Python, since every intermediate stays below 2**53."""
    state = [seed]

    def random():
        state[0] = (state[0] * 1664525 + 1013904223) % 4294967296
        return state[0] / 4294967296

    return random


def js_round(value):
    """Math.round, exactly: the nearest integer, halves up (`x - floor(x)` is exact)."""
    whole = math.floor(value)
    return whole + 1 if value - whole >= 0.5 else whole


def to_fixed6(value):
    """`Number(x.toFixed(6))`."""
    return float(f"{value:.6f}")


def sample_pdf(title):
    """A one-page PDF saying it is a sample: Node's samplePdf, byte for byte."""
    text = f"Sample {title} - demo data, not a real document"
    stream = "BT /F1 18 Tf 60 760 Td (" + "".join(ch for ch in text if ch not in "()\\") + ") Tj ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = "%PDF-1.4\n"
    offsets = []
    for index, item in enumerate(objects):
        offsets.append(len(out))
        out += f"{index + 1} 0 obj\n{item}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF"
    return out.encode("utf-8")


def document_slots():
    """DOCUMENT_SLOTS (src/domain/applications.js): the built-in catalogue's slots per form."""
    catalogue = defaults()["documentCatalogue"]
    return {form: [{"slot": slot["slot"], "label": slot["label"], "docType": slot["docType"]} for slot in catalogue[form]] for form in ("personal", "business")}


def sample_doc_types(slots):
    seen = dict.fromkeys(slot["docType"] for slot in slots["personal"] + slots["business"])
    return [*seen, *(key for key in ("directorNrc", "directorPassportPhoto") if key not in seen)]


def pricing():
    # Node's priceLoan default (DEFAULT_PRICING.personal), used for every sample case.
    return defaults()["pricing"]["personal"]


def plan_case(random, index, agents, rm, slots, now_ms):
    """One sample case's values, drawing from `random` in exactly Node's order. Pure: no I/O."""

    def pick(items):
        return items[math.floor(random() * len(items))]

    loan_type = "personal" if random() < 0.62 else "business"
    first = pick(FIRST)
    last = pick(LAST)
    name = f"{first} {last}"
    email = f"{first}.{last}.{index}@demo.los.local".lower()
    town = pick(TOWNS)
    days_ago = math.floor(random() * 58) + 1
    submitted_ms = now_ms - days_ago * DAY_MS - math.floor(random() * 36000000)
    amount = js_round((2000 + random() * 38000) / 500) * 500 if loan_type == "personal" else js_round((15000 + random() * 285000) / 1000) * 1000
    tenure = pick([3, 6, 6, 12, 12, 18, 24])
    status = "submitted" if days_ago < 3 else pick(STATUS_MIX)
    channel_roll = random()
    sourced_by = None if channel_roll < 0.45 else pick(agents) if channel_roll < 0.85 else rm
    net_pay = js_round((3000 + random() * 22000) / 100) * 100
    birth_year = 1966 + math.floor(random() * 36)

    if loan_type == "personal":
        employment = {"residentialAddress": f"Plot {100 + index}, {town['name']}"}
        employment["occupation"] = pick(["Teacher", "Nurse", "Accountant", "Engineer", "Sales officer", "Clerk"])
        employment["employerName"] = pick(EMPLOYERS)
        employment["nationality"] = "Zambian"
        employment["principalObjectiveOfLoan"] = pick(["School fees", "Medical bills", "Home improvement", "Car repair"])
        employment["nextOfKinName"] = f"{pick(FIRST)} {last}"
        employment.update({"nextOfKinPhone": "971234567", "nextOfKinEmail": f"kin{index}@demo.los.local", "nextOfKinRelationship": "Sibling"})
        data = {
            "__demo": True,
            "personalInfo": {"firstName": first, "middleName": "", "surname": last, "phone": f"97{str(1000000 + index * 7919)[:7]}", "email": email, "nrc": f"{str(100000 + index * 37)[:6]}/{10 + index % 80}/1", "gender": "", "maritalStatus": "", "birthDate": f"{birth_year}-0{1 + index % 9}-15"},
            "employmentInfo": employment,
            "documents": {},
        }
    else:
        business = {"companyName": pick(COMPANIES), "businessType": "Private limited company"}
        business["establishedDate"] = f"{2008 + math.floor(random() * 17)}-03-01"
        business["natureOfBusiness"] = pick(["Retail", "Agriculture", "Transport", "Printing", "Tourism"])
        business["registeredOffice"] = f"{town['name']} CBD"
        business["collateralPledged"] = pick(["Vehicle", "Equipment", "Title deed", "Stock"])
        business["purposeOfLoan"] = pick(["Fund an order", "Working capital", "Buy equipment"])
        nrc = f"{str(200000 + index * 41)[:6]}/11/1"
        data = {
            "__demo": True,
            "businessInfo": business,
            "directorInfo": {"directors": [{"name": name, "phone": "971234567", "email": email, "nrc": nrc}], "applicantFirstName": first, "applicantMiddleName": "", "applicantLastName": last, "applicantPhone": "971234567", "applicantEmail": email, "applicantNrc": nrc, "applicantGender": "", "applicantMaritalStatus": "", "applicantBirthDate": f"{birth_year}-06-01", "applicantAddress": town["name"], "applicantPosition": "Director", "applicantNationality": "Zambian"},
            "documents": {},
        }

    case_slots = [dict(slot) for slot in slots[loan_type]]
    if loan_type == "business":
        case_slots += [{"slot": "director.0.nrc", "label": "Director 1 NRC", "docType": "directorNrc"}, {"slot": "director.0.passportPhoto", "label": "Director 1 passport photo", "docType": "directorPassportPhoto"}]
    wrong_doc = random() < 0.08
    documents = []
    for slot in case_slots:
        doc_type = slot["docType"]
        analysis = None
        if "photo" not in doc_type.lower():
            mismatched = wrong_doc and doc_type == "bankStatements"
            analysis = {"sample": True, "docType": doc_type, "detectedType": "utility bill" if mismatched else slot["label"].lower(), "matchesExpectedType": not mismatched}
            analysis["legibility"] = "partly_legible" if random() < 0.07 else "clear"
            extracted = {}
            if doc_type == "payslips":
                extracted.update({"holderName": name, "netPay": str(net_pay), "grossPay": str(js_round(net_pay * 1.35))})
            if doc_type == "bankStatements":
                extracted.update({"holderName": name if loan_type == "personal" else data["businessInfo"]["companyName"], "averageMonthlyCredits": str(js_round(net_pay * (1.1 if loan_type == "personal" else 9)))})
            if doc_type == "latestTaxComplianceReturn":
                extracted["turnover"] = str(js_round(amount * (1 + random() * 6)))
            if doc_type == "orderOrInvoice":
                extracted["amount"] = str(js_round(amount * (0.7 + random() * 0.9)))
            analysis["extracted"] = extracted
            analysis["issues"] = []
            analysis["authenticityConcerns"] = ["Font on the totals line differs from the rest of the document."] if random() < 0.04 else []
        documents.append({"slot": slot["slot"], "docType": doc_type, "label": slot["label"], "aiAnalysis": analysis})

    decided = status in ("approved", "declined", "disbursed")
    # `new Date(ms)` drops the fraction (TimeClip); the value is always positive here.
    decided_ms = math.floor(submitted_ms + (6 + random() * 90) * HOUR_MS) if decided else None
    return {
        "loanType": loan_type, "name": name, "email": email, "town": town, "submittedMs": submitted_ms, "amount": amount, "tenure": tenure,
        "status": status, "sourcedBy": sourced_by, "data": data, "documents": documents, "decided": decided, "decidedMs": decided_ms,
    }


def plan_capture(random, town):
    """The draws made inside Node's transaction: location consent, CRB consent, the point."""
    has_location = random() < 0.8
    crb = random() < 0.7
    point = None
    if has_location:
        point = {"latitude": to_fixed6(town["lat"] + (random() - 0.5) * 0.08)}
        point["longitude"] = to_fixed6(town["lng"] + (random() - 0.5) * 0.08)
        point["accuracyMeters"] = 10 + math.floor(random() * 60)
    return {"hasLocation": has_location, "crb": crb, "point": point}


def ensure(role, name):
    """A demo staff member, created if missing."""
    email = f"demo.{role.replace('_', '-', 1)}@demo.los.local"
    existing = fetch_one("SELECT * FROM users WHERE email = %s LIMIT 1", [email])
    if existing:
        return existing
    code = f"DEMO{role.upper()}" if role in ("dsa", "rm") else None
    return fetch_one("INSERT INTO users (email, name, role, status, is_demo, referral_code) VALUES (%s, %s, %s, 'active', true, %s) RETURNING *", [email, name, role, code])


def insert(table, values, json_columns=()):
    columns = list(values)
    placeholders = ",".join("%s::jsonb" if column in json_columns else "%s" for column in columns)
    params = [dumps(values[column]) if column in json_columns and values[column] is not None else values[column] for column in columns]
    execute(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})", params)


def write_case(case, capture_random, *, flow, ruleset, rules, files, officer, approver, rm, now_ms):
    """Node's per-case transaction body. Draws from `capture_random` inside, as Node does."""
    application_id = str(uuid.uuid4())
    loan_type, status, amount, tenure, sourced_by = case["loanType"], case["status"], case["amount"], case["tenure"], case["sourcedBy"]
    submitted_at = from_epoch_ms(case["submittedMs"])
    decided_at = from_epoch_ms(case["decidedMs"]) if case["decided"] else None
    state = state_for_status(flow["definition"], flow["analysis"], {"status": status, "loanType": loan_type, "stageProgress": {}})
    quote = price_loan(amount, tenure, pricing())
    officer_name = officer["name"]
    approved = status in ("approved", "accepted", "disbursed")
    document_rows = [
        {**document, "applicationId": application_id, "pathname": files[document["docType"]]["pathname"], "url": files[document["docType"]]["url"], "filename": f"{document['slot']}.pdf"}
        for document in case["documents"]
    ]
    actor_id = sourced_by["id"] if sourced_by else None
    method = "customer_code" if sourced_by else "applicant_checkbox"
    notices = vocabulary()["consents"]

    with transaction.atomic():
        insert("applications", {
            "id": application_id,
            "reference": next_reference(),
            "submission_key": f"demo-{application_id}",
            "loan_type": loan_type,
            "status": status,
            "state": state,
            "workflow_version": flow["version"],
            "state_entered_at": decided_at or submitted_at,
            "applicant_email": case["email"],
            "applicant_name": case["name"],
            "applicant_phone": "971234567",
            "company_name": case["data"]["businessInfo"]["companyName"] if loan_type == "business" else None,
            "amount": amount,
            "tenure": tenure,
            "total_repayable": quote["total"],
            "monthly_instalment": quote["monthly"],
            "data": case["data"],
            "channel": sourced_by["role"] if sourced_by else "self",
            "sourced_by": actor_id,
            "assigned_rm": (sourced_by["id"] if sourced_by["role"] == "rm" else rm["id"]) if sourced_by else None,
            "assigned_officer": None if status == "submitted" else officer["id"],
            "referral_code": sourced_by.get("referral_code") if sourced_by else None,
            "checks": {
                "identity": {"done": True, "note": "NRC checked against photo", "by": officer_name},
                "documents": {"done": True, "note": "All present and current", "by": officer_name},
                "income": {"done": True, "note": "Payslips match bank credits", "by": officer_name},
            } if status in ("pending_approval", "approved", "accepted", "disbursed") else {},
            "info_request": {"message": "Please upload your latest bank statement covering the last three months.", "requestedBy": officer_name, "requestedAt": iso_string(case["submittedMs"] + DAY_MS)} if status == "info_requested" else None,
            "approved_amount": amount if approved else None,
            "approved_tenure": tenure if approved else None,
            "offer_expires_at": from_epoch_ms(now_ms + 10 * DAY_MS) if status == "approved" else None,
            "accepted_at": from_epoch_ms(case["decidedMs"] + DAY_MS) if status in ("accepted", "disbursed") and decided_at else None,
            "lms_sync_status": "not_configured",
            "submitted_at": submitted_at,
            "decided_at": decided_at,
            "created_at": submitted_at,
            "updated_at": decided_at or submitted_at,
        }, json_columns=("data", "checks", "info_request"))
        for row in document_rows:
            insert("application_documents", {
                "application_id": application_id, "slot": row["slot"], "doc_type": row["docType"], "label": row["label"], "pathname": row["pathname"], "url": row["url"],
                "filename": row["filename"], "content_type": "application/pdf", "size": 700, "source": "applicant", "ai_analysis": row["aiAnalysis"], "created_at": submitted_at,
            }, json_columns=("ai_analysis",))
        capture = plan_capture(capture_random, case["town"])
        for kind, granted in (("data_processing", True), ("crb", capture["crb"]), ("location", capture["hasLocation"])):
            insert("consents", {"application_id": application_id, "type": kind, "granted": granted, "notice_version": notices[kind]["version"], "method": method, "captured_by": actor_id, "created_at": submitted_at})
        if capture["hasLocation"]:
            insert("locations", {
                "application_id": application_id, "source": "field_visit" if sourced_by else "applicant", **{key: capture["point"][key] for key in ("latitude", "longitude")},
                "accuracy_meters": capture["point"]["accuracyMeters"], "note": "Captured by the agent when submitting" if sourced_by else None,
                "captured_by": actor_id, "captured_by_name": sourced_by["name"] if sourced_by else None, "captured_at": submitted_at,
            })

        application = {"loanType": loan_type, "data": case["data"], "amount": amount, "tenure": tenure, "monthlyInstalment": quote["monthly"]}
        facts = compute_facts(application, document_rows, {"locations": [{}] if capture["hasLocation"] else []})
        evaluated = evaluate_rules(rules, facts, loan_type)
        outcome, results = evaluated["outcome"], evaluated["results"]
        passed, refer = outcome == "pass", outcome == "refer"
        insert("prescreens", {
            "application_id": application_id,
            "ruleset_version": ruleset["version"],
            "facts": facts,
            "rule_results": results,
            "outcome": outcome,
            "ai_review": {
                "sample": True,
                "recommendation": "proceed" if passed else "review" if refer else "decline_likely",
                "riskLevel": "low" if passed else "medium" if refer else "high",
                "score": 84 if passed else 61 if refer else 32,
                "summary": "Documents are complete and consistent, and the repayment is comfortably affordable on the stated income. Sample review." if passed else "Some of the credit rules raised concerns that an officer should look at before deciding. Sample review.",
                "flags": [{"category": "other", "severity": "low" if result.get("outcome") == "warn" else "medium", "detail": result.get("message")} for result in results if result.get("state") == "fired"],
                "missingInformation": [],
                "applicantGuidance": [],
            },
            "created_at": submitted_at,
            "updated_at": submitted_at,
        }, json_columns=("facts", "rule_results", "ai_review"))

        def event(**values):
            row = {"application_id": application_id, "detail": {}, "visible_to_customer": False}
            row.update(values)
            insert("application_events", row, json_columns=("detail",))

        submitted_ms = case["submittedMs"]
        event(at=submitted_at, actor_id=actor_id, actor_label=sourced_by["name"] if sourced_by and sourced_by.get("name") else "Applicant", type="status", to_status="submitted", message=f"Submitted by {sourced_by['name']} on the customer’s behalf" if sourced_by else "Application submitted", visible_to_customer=True)
        event(at=from_epoch_ms(submitted_ms + 60000), actor_label="System", type="prescreen", message=f"Policy rules v{ruleset['version']}: {'passed' if passed else 'refer to an officer' if refer else 'decline recommended'}")
        if status != "submitted":
            event(at=from_epoch_ms(submitted_ms + 3 * HOUR_MS), actor_id=officer["id"], actor_label=officer_name, type="status", from_status="submitted", to_status="in_review", message="Review started", visible_to_customer=True)
        if status == "info_requested":
            event(at=from_epoch_ms(submitted_ms + DAY_MS), actor_id=officer["id"], actor_label=officer_name, type="info_request", from_status="in_review", to_status="info_requested", message="Please upload your latest bank statement covering the last three months.", visible_to_customer=True)
        if status in ("pending_approval", "approved", "declined", "disbursed"):
            verdict = "decline" if status == "declined" else "approve"
            agree = verdict == "approve"
            rationale = "Affordable on verified income; documents consistent." if agree else "Repayment would exceed affordability on verified income."
            recommended_at = from_epoch_ms(math.floor((submitted_ms + case["decidedMs"]) / 2) if case["decided"] else submitted_ms + 2 * DAY_MS)
            terms = {"amount": amount if agree else None, "tenure": tenure if agree else None}
            insert("appraisals", {"application_id": application_id, "kind": "recommendation", "verdict": verdict, **terms, "rationale": rationale, "officer_id": officer["id"], "officer_name": officer_name, "created_at": recommended_at})
            event(at=recommended_at, actor_id=officer["id"], actor_label=officer_name, type="recommendation", from_status="in_review", to_status="pending_approval", message=f"Recommended {f'approval of K{format_number(amount)} over {tenure} months' if agree else 'decline'}: {rationale}")
            if case["decided"]:
                insert("appraisals", {"application_id": application_id, "kind": "decision", "verdict": verdict, **terms, "rationale": "Agree with the recommendation.", "officer_id": approver["id"], "officer_name": approver["name"], "created_at": decided_at})
                event(at=decided_at, actor_id=approver["id"], actor_label=approver["name"], type="decision", from_status="pending_approval", to_status="approved" if agree else "declined", message=f"Approved K{format_number(amount)} over {tenure} months" if agree else "Declined: Agree with the recommendation.", detail={} if agree else {"customerMessage": "We were not able to approve this application."}, visible_to_customer=True)
            if status == "disbursed":
                event(at=from_epoch_ms(case["decidedMs"] + DAY_MS), actor_id=officer["id"], actor_label=officer_name, type="status", from_status="approved", to_status="disbursed", message="Paid out", visible_to_customer=True)


def wanted_count(raw):
    """How many cases Node's loop makes: `Math.min(120, Math.max(10, Number(count) || 60))`
    (NaN and 0 fall back to 60), and `index < count` runs ceil(count) times for a fraction."""
    number = js_to_number(raw)
    if not number or math.isnan(number):
        number = 60
    return math.ceil(min(120, max(10, number)))


@documented("POST", "/api/v1/demo/seed")
def seed(request):
    if not demo_enabled():
        fail(403, *REFUSED)
    actor = require_user(request, permission="settings.manage")
    random = rng(SEED)

    rm = ensure("rm", "Chanda Lungu")
    dsa = ensure("dsa", "Kelvin Mbewe")
    if not dsa.get("manager_id"):
        execute("UPDATE users SET manager_id = %s WHERE id = %s", [rm["id"], dsa["id"]])
    officer = ensure("loan_officer", "Mwila Sakala")
    approver = ensure("admin", "Natasha Kalaba")
    # A second agent under the same RM, so leaderboards have a comparison.
    second = fetch_one(
        "INSERT INTO users (email, name, role, status, is_demo, manager_id, referral_code) VALUES (%s, 'Grace Zulu', 'dsa', 'active', true, %s, 'DEMODSA2') ON CONFLICT DO NOTHING RETURNING *",
        [SECOND_AGENT, rm["id"]],
    )
    agents = [dsa, second or (fetch_all("SELECT * FROM users WHERE email = %s", [SECOND_AGENT]) or [None])[0]]

    slots = document_slots()
    files = {doc_type: put_blob(f"demo/sample-{doc_type}.pdf", sample_pdf(doc_type), contentType="application/pdf") for doc_type in sample_doc_types(slots)}

    ruleset = get_published_ruleset()
    rules = flat_rules(ruleset)
    flow = get_published_workflow()
    sent = body(request)
    count = wanted_count(sent.get("count") if isinstance(sent, dict) else None)
    created = 0
    for index in range(count):
        now_ms = int(time.time() * 1000)
        case = plan_case(random, index, agents, rm, slots, now_ms)
        write_case(case, random, flow=flow, ruleset=ruleset, rules=rules, files=files, officer=officer, approver=approver, rm=rm, now_ms=now_ms)
        created += 1

    record_audit(request=request, actor=actor, action="demo.seeded", detail={"applications": created})
    return {"created": created}


@documented("POST", "/api/v1/demo/clear")
def clear(request):
    if not demo_enabled():
        fail(403, *REFUSED)
    actor = require_user(request, permission="settings.manage")
    removed = fetch_all("DELETE FROM applications WHERE data->>'__demo' = 'true' RETURNING id")
    execute("DELETE FROM users WHERE is_demo = true AND email = ANY(%s)", [[SECOND_AGENT]])
    record_audit(request=request, actor=actor, action="demo.cleared", detail={"applications": len(removed)})
    return {"removed": len(removed)}


ROUTES = [
    ("POST", "/demo/seed", seed),
    ("POST", "/demo/clear", clear),
]
