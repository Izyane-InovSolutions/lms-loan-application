"""Staff application list and case read contract."""
import math
import re

from ai.engine import insights_enabled
from core.audit import record_audit
from core.contract import documented
from core.json import OMIT
from core.kv import kv
from core.rbac import can, require_user
from core.security._js import js_truthy
from core.security.seal import verify_seal
from core.settings_store import get_setting
from staff.db import fetch_all, fetch_one
from staff.inputs import text
from staff.views.users import js_to_number
from workflow.case_view import workflow_view
from workflow.runtime import queue_condition
from integrations.effective import configuration_for, products_in_force
from .crb_provider import get_crb
from .customer import vocabulary
from .documents import superseded_documents
from .draft_store import get_branches
from .early_offer import early_offer_check
from .lms import get_lms
from .products import obj, product_for
from .records import application_row, find_visible_application
from .stage_documents import stage_documents_of
from .visibility import scope_for


def branch_label(branches, id):
    return next((branch["name"] for branch in branches if branch["id"] == id), id) if id else "No branch"


def public_document(document):
    return {**{key: value for key, value in document.items() if key not in ("url", "pathname", "lmsFileUrl")}, "inLms": js_truthy(document.get("lmsFileUrl"))}


def signatures_of(application_id):
    rows = [application_row(row) for row in fetch_all("SELECT * FROM signatures WHERE application_id=%s", [application_id])]
    return [{**{key: value for key, value in row.items() if key != "seal"}, "sealValid": verify_seal(row)} for row in rows]


def crb_report_for(viewer, row, index):
    report = obj(row.get("report"))
    if can(viewer, "cases.work"):
        return row if index == 0 or not js_truthy(report.get("reportData")) else {**row, "report": {key: value for key, value in report.items() if key != "reportData"}}
    return {**row, "report": {**{key: report.get(key, OMIT) for key in ("band", "summary", "sample", "found", "grade")}, "testIdentity": {"nrc": report["testIdentity"].get("nrc", OMIT)} if report.get("testIdentity") else OMIT, "restricted": True}}


def load_case(application_id, viewer=None):
    row = application_row(fetch_one('''SELECT a.*,s.name AS "sourcedByName",s.role AS "sourcedByRole",o.name AS "assignedOfficerName",r.name AS "assignedRmName"
        FROM applications a LEFT JOIN users s ON s.id=a.sourced_by LEFT JOIN users o ON o.id=a.assigned_officer
        LEFT JOIN users r ON r.id=a.assigned_rm WHERE a.id=%s''', [application_id]))
    row.pop("submissionKey", None)
    documents = [application_row(document) for document in fetch_all("SELECT * FROM application_documents WHERE application_id=%s ORDER BY created_at ASC", [application_id])]
    replaced = superseded_documents(documents)
    def rows(table, order=""):
        return [application_row(entry) for entry in fetch_all(f"SELECT * FROM {table} WHERE application_id=%s {order}", [application_id])]
    events, screening, appraisals = rows("application_events", "ORDER BY id DESC"), rows("prescreens", "LIMIT 1"), rows("appraisals", "ORDER BY created_at DESC")
    early, offers, provider, configuration = early_offer_check(application_id), get_setting("offers"), get_crb(), configuration_for(row)
    return {"application": {**row, "branchName": branch_label(get_branches(), row["branchId"])}, "documents": [{**public_document(document), "supersededBy": replaced.get(document["id"])} for document in documents],
        "events": events, "prescreen": screening[0] if screening else None, "appraisals": appraisals, "consents": rows("consents"), "locations": rows("locations", "ORDER BY captured_at ASC"),
        "crbReports": [crb_report_for(viewer, entry, index) for index, entry in enumerate(rows("crb_reports", "ORDER BY created_at DESC"))], "lmsConfigured": bool(get_lms()), "aiInsights": insights_enabled(), "offersRequireAcceptance": offers["requireAcceptance"],
        "stages": get_setting("stages"), "offersRequireSignature": offers["requireSignature"], "signatures": signatures_of(application_id), "stageDocuments": stage_documents_of(application_id),
        "earlyOffer": {"label": early["document"]["label"], "matches": early["matches"], "reason": early["reason"]} if early else None,
        "workflow": workflow_view(viewer, row, recommendation=next((entry for entry in appraisals if entry["kind"] == "recommendation"), None)) if viewer else None,
        "crbProvider": provider.name if provider else None, "product": product_for(row, configuration.products), "collateralCatalog": configuration.catalog}


def record_view(request, viewer, application, id):
    """One audit entry per viewer and case in 30 minutes."""
    key = f"los:viewed:{viewer['id']}:{application['id']}"
    if not kv.get(key):
        kv.set(key, 1, ex=1800)
        record_audit(request=request, actor=viewer, action="application.viewed", entity_type="application", entity_id=id, detail={"reference": application["reference"]})


@documented("GET", "/api/v1/applications/{id}")
def get_case(request, id):
    viewer = require_user(request, staff=True)
    application = find_visible_application(viewer, id)
    record_view(request, viewer, application, id)
    return load_case(application["id"], viewer)


def list_filters(viewer, query, scope):
    conditions, params = [scope[0]], list(scope[1])
    def add(sql, *values):
        conditions.append(sql)
        params.extend(values)
    status = query.get("status")
    if status == "open":
        add("applications.status = ANY(%s::text[])", [key for key, value in vocabulary()["statuses"].items() if value.get("open")])
    elif status and status in vocabulary()["statuses"]:
        add("applications.status=%s", status)
    if query.get("loanType") in ("personal", "business"):
        add("applications.loan_type=%s", query.get("loanType"))
    product = text(query.get("product"), 40)
    if product:
        if product in ("personal", "business"):
            add("(applications.product_id=%s OR (applications.product_id IS NULL AND applications.loan_type=%s))", product, product)
        else:
            add("applications.product_id=%s", product)
    channel = query.get("channel")
    if channel and re.fullmatch(r"[a-z0-9_]{2,40}", channel):
        add("applications.channel=%s", channel)
    assigned = query.get("assigned")
    if assigned == "me":
        add("applications.assigned_officer=%s", viewer["id"])
    elif assigned == "unassigned":
        add("applications.assigned_officer IS NULL")
    elif assigned == "queue":
        sql, values = queue_condition(viewer)
        add(sql, *values)
    state = query.get("state")
    if state and re.fullmatch(r"[a-z0-9_]{1,60}", state):
        add("applications.state=%s", state)
    if query.get("lms"):
        add("applications.lms_sync_status=%s", query.get("lms"))
    sourced = query.get("sourcedBy")
    if sourced and re.fullmatch(r"[0-9a-f-]{36}", sourced, re.I):
        add("applications.sourced_by=%s", sourced)
    branch = query.get("branch")
    if branch and (viewer["role"] == "admin" or not viewer.get("branchId")):
        add("applications.branch_id IS NULL" if branch == "none" else "applications.branch_id=%s", *([] if branch == "none" else [branch]))
    search = text(query.get("q"), 100)
    if search:
        pattern = "%" + re.sub(r"[%_\\]", lambda match: "\\" + match[0], search) + "%"
        add("(" + " OR ".join(f"applications.{column} ILIKE %s" for column in ("reference", "applicant_name", "applicant_email", "company_name")) + ")", *[pattern] * 4)
    return " AND ".join("(" + condition + ")" for condition in conditions), params


@documented("GET", "/api/v1/applications")
def list_cases(request):
    viewer, query = require_user(request, staff=True), request.search_params
    page = max(1, js_to_number(query.get("page")) or 1)
    page_size = min(200, max(1, js_to_number(query.get("pageSize")) or 25))
    scope = scope_for(viewer)
    where, params = list_filters(viewer, query, scope)
    count_query = {key: query.get(key) for key in ("loanType", "product", "channel", "assigned", "lms", "sourcedBy", "branch", "q")}
    count_where, count_params = list_filters(viewer, count_query, scope)
    order = {"oldest": "submitted_at ASC", "amount": "amount DESC", "updated": "updated_at DESC"}.get(query.get("sort"), "submitted_at DESC")
    rows = fetch_all(f'''SELECT applications.*,s.name AS "sourcedByName",o.name AS "assignedOfficerName",p.outcome AS "prescreenOutcome"
        FROM applications LEFT JOIN users s ON s.id=applications.sourced_by LEFT JOIN users o ON o.id=applications.assigned_officer
        LEFT JOIN prescreens p ON p.application_id=applications.id WHERE {where} ORDER BY applications.{order} LIMIT %s OFFSET %s''', [*params, int(page_size), int((page - 1) * page_size)])
    products, branches, applications = products_in_force(), get_branches(), []
    for row in rows:
        row = application_row(row)
        for key in ("data", "submissionKey"):
            row.pop(key, None)
        applications.append({**row, "productName": product_for(row, products)["name"], "branchName": branch_label(branches, row["branchId"])})
    total = fetch_one(f"SELECT count(*) AS total FROM applications WHERE {where}", params)["total"]
    status_counts = {row["status"]: row["count"] for row in fetch_all(f"SELECT status,count(*) AS count FROM applications WHERE {count_where} GROUP BY status", count_params)}
    state_counts = {row["state"]: row["count"] for row in fetch_all(f"SELECT state,count(*) AS count FROM applications WHERE {count_where} GROUP BY state", count_params) if row["state"]}
    return {"applications": applications, "products": [{key: product.get(key, OMIT) for key in ("id", "name", "enabled", "deleted")} for product in products], "total": total, "page": page, "pageSize": page_size, "statusCounts": status_counts, "stateCounts": state_counts, "slaDays": get_setting("workflow")["slaDays"]}


ROUTES = [("GET", "/applications", list_cases), ("GET", "/applications/:id", get_case)]
