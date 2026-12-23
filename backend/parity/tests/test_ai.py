"""AI document checks and the AI prescreen (standalone /api/ai/*, with a draft token), against
the OpenAI-compatible stand-in in stubs/applications.py.

Keep-or-fix #4 applies (no-store, same-origin check and an error `code` in Django), so every
test that records these endpoints is marked fixed("#4") and checks it on Django.
"""

import pytest

from harness import stubs
from tests._applications_helpers import (
    MASK, PDF, PNG, bearer, check_fixed_4, post_multipart, start_draft, submit_application, upload_all, use_ai_stub,
    wait_for_case, message_error,
)

ANALYZE = "/api/ai/analyze-document"
PRESCREEN = "/api/ai/prescreen"
pytestmark = pytest.mark.fixed("#4", snapshot=True, additive_standalone=True)

PRESCREEN_BODY = {
    "loanType": "personal",
    "applicant": {"personalInfo": {"firstName": "Thandiwe"}, "employmentInfo": {"occupation": "Employed"}},
    "loan": {"amount": 5000, "tenure": 6, "income": 25000, "commitments": 0},
    "documents": [],
}


def analyze(api, token, *, doc_type="passportPhoto", content=PNG, filename="photo.png", field_key="passportPhoto", expect=200, **fields):
    form = {"docType": doc_type, **({"fieldKey": field_key} if field_key else {}), **fields}
    r = post_multipart(api, ANALYZE, form, ("file", filename, content, "application/octet-stream"), headers=bearer(token), expect=expect, mask=MASK)
    check_fixed_4(r)
    return r


# ---------------------------------------------------------------------------
# POST /api/ai/analyze-document
# ---------------------------------------------------------------------------

def test_a_photo_is_checked(anon, signed_in):
    use_ai_stub(signed_in("admin"))
    token = start_draft(anon)
    r = analyze(anon, token).json()
    assert r["status"] == "analyzed"
    analysis = r["analysis"]
    assert analysis["docType"] == "passportPhoto" and analysis["matchesExpectedType"] is True
    assert analysis["provider"] == "openai-compatible" and analysis["model"] == "stub-ok"
    [call] = stubs.calls("/ai-applications/v1/chat/completions")
    sent = call.json()
    assert sent["model"] == "stub-ok" and sent["temperature"] == 0
    assert sent["response_format"]["json_schema"]["name"] == "document_analysis"
    assert sent["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_the_analysis_is_filed_with_the_matching_upload(anon, signed_in):
    admin = signed_in("admin")
    use_ai_stub(admin)
    token = start_draft(anon)
    upload_all(anon, token)
    # Same name and size as the draft's copy: filed with the document at submission.
    analyze(anon, token, filename="passportPhoto.png")
    app = submit_application(anon, token=token)
    case = wait_for_case(admin, app["id"])
    filed = {d["slot"]: d["aiAnalysis"] for d in case["documents"]}
    assert filed["passportPhoto"]["model"] == "stub-ok" and filed["payslips"] is None


def test_files_the_model_cannot_read_are_skipped(anon, signed_in):
    use_ai_stub(signed_in("admin"))
    token = start_draft(anon)
    r = analyze(anon, token, doc_type="payslips", content=PDF, filename="payslips.pdf", field_key="payslips").json()
    assert r == {"status": "skipped", "reason": "stub-ok cannot read application/pdf."}
    r = analyze(anon, token, content=b"plain text", filename="notes.png").json()
    assert r == {"status": "skipped", "reason": "This file is not a PDF or a photo."}
    r = analyze(anon, token, doc_type="custom", field_key="custom.extra", productId="personal").json()
    assert r == {"status": "skipped", "reason": "This document isn’t one the product asks for."}
    # Skipping spends nothing and calls nobody.
    assert stubs.calls("/ai-applications") == []


def test_analysis_is_refused(anon, signed_in):
    r = anon.get(ANALYZE, expect=405, check_contract=False)
    message_error(r, "Method not allowed", "method_not_allowed")
    assert r.headers["allow"] == "POST"
    check_fixed_4(r)
    r = analyze(anon, "0" * 48, expect=401)
    assert r.json()["code"] == "invalid_token"
    token = start_draft(anon)
    # No model connected (the parity baseline).
    r = analyze(anon, token, expect=503)
    assert r.json() == {"code": "ai_unavailable", "message": "AI analysis is not configured for this deployment."}
    use_ai_stub(signed_in("admin"))
    r = analyze(anon, token, doc_type="horoscope", expect=400)
    message_error(r, "A known docType and a file are required.", "invalid_input")
    r = post_multipart(anon, ANALYZE, {"docType": "passportPhoto"}, headers=bearer(token), expect=400)
    message_error(r, "A known docType and a file are required.", "invalid_input")
    check_fixed_4(r)
    r = anon.post(ANALYZE, data=b"--nope\r\n", headers={**bearer(token), "Content-Type": "multipart/form-data; boundary=other"}, expect=400)
    check_fixed_4(r)
    r = analyze(anon, token, content=PNG + b"0" * (4718592 + 1), expect=413)
    assert r.json() == {"code": "file_too_large", "message": "That file is too large to check."}


@pytest.mark.parametrize("model,status,code", [("stub-busy", 503, "provider_unavailable"), ("stub-bad", 502, "check_failed")])
def test_the_models_failures(anon, signed_in, model, status, code):
    use_ai_stub(signed_in("admin"), model)
    token = start_draft(anon)
    r = analyze(anon, token, expect=status)
    assert r.json()["code"] == code
    r = anon.post(PRESCREEN, json=PRESCREEN_BODY, headers=bearer(token), expect=status)
    assert r.json()["code"] == code
    check_fixed_4(r)


# ---------------------------------------------------------------------------
# POST /api/ai/prescreen
# ---------------------------------------------------------------------------

def test_the_applicant_gets_a_prescreen(anon, signed_in):
    use_ai_stub(signed_in("admin"))
    token = start_draft(anon)
    r = anon.post(PRESCREEN, json=PRESCREEN_BODY, headers=bearer(token), expect=200, mask=MASK)
    check_fixed_4(r)
    prescreen = r.json()["prescreen"]
    assert prescreen["recommendation"] == "review" and prescreen["score"] == 64
    [call] = stubs.calls("/ai-applications")
    assert call.json()["response_format"]["json_schema"]["name"] == "loan_prescreen"


def test_prescreen_is_refused(anon, signed_in):
    r = anon.get(PRESCREEN, expect=405, check_contract=False)
    message_error(r, "Method not allowed", "method_not_allowed")
    assert r.headers["allow"] == "POST"
    check_fixed_4(r)
    r = anon.post(PRESCREEN, json=PRESCREEN_BODY, expect=401)
    assert r.json()["code"] == "invalid_token"
    check_fixed_4(r)
    token = start_draft(anon)
    r = anon.post(PRESCREEN, json=PRESCREEN_BODY, headers=bearer(token), expect=503)
    assert r.json()["code"] == "ai_unavailable"
    admin = signed_in("admin")
    use_ai_stub(admin, insights=False)
    r = anon.post(PRESCREEN, json=PRESCREEN_BODY, headers=bearer(token), expect=503)
    assert r.json() == {"code": "ai_insights_off", "message": "AI insights are switched off."}
    use_ai_stub(admin)
    for body in ({**PRESCREEN_BODY, "loanType": "mortgage"}, {**PRESCREEN_BODY, "loan": None}, {}):
        r = anon.post(PRESCREEN, json=body, headers=bearer(token), expect=400)
        message_error(r, "loanType and loan are required.", "invalid_input")
        check_fixed_4(r)


def test_the_daily_quota_per_applicant(anon, signed_in):
    use_ai_stub(signed_in("admin"))
    token = start_draft(anon)
    for _ in range(60):
        anon.post(PRESCREEN, json=PRESCREEN_BODY, headers=bearer(token), record=False, check_contract=False, expect=200)
    r = anon.post(PRESCREEN, json=PRESCREEN_BODY, headers=bearer(token), expect=429)
    assert r.json() == {"code": "quota_exceeded", "message": "Daily prescreen limit reached."}
    check_fixed_4(r)
    r = analyze(anon, token, expect=429)
    assert r.json() == {"code": "quota_exceeded", "message": "Daily document check limit reached."}
    # Another applicant (same caller address) still has theirs.
    other = start_draft(anon, "other@parity.test")
    anon.post(PRESCREEN, json=PRESCREEN_BODY, headers=bearer(other), expect=200, mask=MASK)
    assert len(stubs.calls("/ai-applications")) == 61
