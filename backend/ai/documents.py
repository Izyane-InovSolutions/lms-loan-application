"""Supporting-document analysis (api/_lib/ai/documents.js)."""
import copy
import datetime as dt
import logging
import re
from staff.db import now

from core.security._js import iso_string, js_string, js_truthy
from applications.products import obj
from .content import vocabulary
from .engine import can_read_mime_type, generate_json, get_provider
from .errors import AiUnsupportedInputError

log = logging.getLogger(__name__)


def analyze_document(*, doc_type, file, expected=None):
    spec = copy.deepcopy(vocabulary()["documents"][doc_type])
    expected = obj(expected)
    if doc_type == "custom" and js_truthy(expected.get("label")):
        spec.update({"label": expected["label"], "expected": expected["label"] + "." + (" " + expected["description"] if expected.get("description") else "")})
    lines = [f"Requested document: {spec['label']}. {spec['expected']}", f"Today's date: {now().date().isoformat()}."]
    if spec.get("freshness"):
        lines.append(f"Freshness rule: {spec['freshness']} Raise an \"outdated\" or \"expired\" issue if it is not met.")
    if spec.get("count"):
        lines.append(f"Completeness rule: {spec['count']['rule']} Raise an \"incomplete\" issue if there are fewer.")
    lines.append("Fields to extract: " + ", ".join(spec["fields"]) + "." if spec["fields"] else "There are no fields to extract; only check that the file is the requested document and is clear.")
    answer = generate_json(system=vocabulary()["documentSystem"], text="\n".join(lines), files=[file], schema=vocabulary()["documentSchemas"][doc_type], schema_name="document_analysis")
    result = answer["result"]
    extracted = result.get("extracted") if js_truthy(result.get("extracted")) else {}
    issues = result["issues"] if isinstance(result.get("issues"), list) else []
    if spec.get("count") and js_truthy(result.get("matchesExpectedType")):
        raw = js_string(obj(extracted).get(spec["count"]["field"], "undefined"))
        match = re.match(r"\s*([+-]?[0-9]+)", raw)
        found = int(match[1]) if match else 0
        if 1 <= found < spec["count"]["minimum"] and not any(issue.get("code") == "incomplete" for issue in issues):
            amount = "only one payslip" if found == 1 else f"only {found} payslips"
            issues.append({"code": "incomplete", "message": f"This file contains {amount}. Please upload your latest three payslips, combined into a single PDF."})
    return {"docType": doc_type, "detectedType": js_string(result.get("detectedType") or ""), "matchesExpectedType": js_truthy(result.get("matchesExpectedType")),
            **({"legibility": result["legibility"]} if "legibility" in result else {}), "extracted": extracted, "issues": issues,
            "authenticityConcerns": result["authenticityConcerns"] if isinstance(result.get("authenticityConcerns"), list) else [], "provider": answer["provider"], "model": answer["model"], "analyzedAt": iso_string(now())}


def analyze_case_upload(*, doc_type, file, quota_key, request, expected=None):
    if doc_type not in vocabulary()["documents"] or not get_provider():
        return None
    try:
        from .quota import consume_quota
        if not can_read_mime_type(file["contentType"]) or not consume_quota(quota_key, request):
            return None
        return analyze_document(doc_type=doc_type, file={"mimeType": file["contentType"], "data": file["data"]}, expected=expected)
    except Exception as error:
        if not isinstance(error, AiUnsupportedInputError):
            log.warning("[ai] case upload analysis failed for %s", doc_type)
        return None
