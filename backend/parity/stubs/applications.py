"""Stand-ins for the applications group: an AI model (OpenAI-compatible) and an LMS (Frappe).

AI: point Settings → AI at it with `ai_settings(model)` (tests/_applications_helpers.py), i.e.
PUT /api/v1/settings/ai {"provider": "openai-compatible", "openaiCompatibleBaseUrl":
"<STUB_URL>/ai-applications/v1", "openaiCompatibleModel": <model>}. The model name picks
the behaviour, so no state is shared between tests:

    stub-ok     answers with a fixed, valid result for the schema asked for
    stub-busy   402 (billing): the backend maps it to 503 provider_unavailable, not retried
    stub-bad    400: the backend maps it to 502 check_failed, not retried

LMS: Settings → LMS connection with baseUrl = STUB_URL and the method paths in LMS_METHODS
(token auth). Files are accepted, applications are filed as LMS-STUB-0001, and the by-email
lookup returns one earlier application from the LMS for the addresses in LEGACY_EMAILS, none otherwise.
"""

import json

from harness.stubs import route

AI_PREFIX = "/ai-applications/v1"
LMS_PREFIX = "/lms-applications"
LMS_METHODS = {
    "login": f"{LMS_PREFIX}/login",
    "upload": f"{LMS_PREFIX}/upload",
    "create": f"{LMS_PREFIX}/create",
    "byEmail": f"{LMS_PREFIX}/by-email",
}
LEGACY_EMAILS = {"legacy@parity.test", "customer@parity.test"}

DOCUMENT_ANALYSIS = {
    "detectedType": "passport photo",
    "matchesExpectedType": True,
    "legibility": "clear",
    "extracted": {},
    "issues": [],
    "authenticityConcerns": [],
}

PRESCREEN = {
    "recommendation": "review",
    "riskLevel": "medium",
    "score": 64,
    "summary": "A stub review: the figures need a closer look.",
    "flags": [{"category": "affordability", "severity": "medium", "detail": "Stub flag.", "documents": []}],
    "missingInformation": [],
    "applicantGuidance": ["Upload your latest payslip."],
}


def _completion(content: dict) -> dict:
    return {
        "id": "chatcmpl-stub",
        "object": "chat.completion",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(content)}}],
    }


@route("POST", f"{AI_PREFIX}/chat/completions")
def ai_chat(request):
    body = request.json() or {}
    model = body.get("model")
    if model == "stub-busy":
        return 402, {"error": {"message": "stub: payment required"}}
    if model == "stub-bad":
        return 400, {"error": {"message": "stub: bad request"}}
    schema_name = ((body.get("response_format") or {}).get("json_schema") or {}).get("name")
    return 200, _completion(PRESCREEN if schema_name == "loan_prescreen" else DOCUMENT_ANALYSIS)


@route("POST", LMS_METHODS["upload"])
def lms_upload(request):
    return 200, {"message": {"file_url": "/private/files/stub-upload.pdf"}}


@route("POST", LMS_METHODS["create"])
def lms_create(request):
    return 200, {"message": {"name": "LMS-STUB-0001"}}


@route("GET", LMS_METHODS["byEmail"])
def lms_by_email(request):
    email = request.query.get("email")
    if email not in LEGACY_EMAILS:
        return 404, {"message": "No applications."}
    return 200, {
        "message": {
            "data": [
                {
                    "name": "LMS-OLD-0001",
                    "application_type": "Personal Loan",
                    "amount": "2500",
                    "tenure": "6",
                    "loan_application_status": "Closed",
                    "application_date": "2024-03-01",
                    "first_name": "Lena",
                    "last_name": "Legacy",
                    "email": email,
                }
            ]
        }
    }
