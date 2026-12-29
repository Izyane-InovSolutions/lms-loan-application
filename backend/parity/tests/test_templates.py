"""Document templates (Settings → Documents): the overview, text and PDF drafts, preview,
publish and discard.

The preview PDF's bytes include today's date, so its exchanges are checked here (status,
headers, a PDF body) rather than recorded."""

import pytest

from _settings_helpers import cases, API, SETTINGS, multipart, pdf, png, scrub_stub_urls, first_template_history  # noqa: F401

TEMPLATES = f"{API}/admin/templates"
TEXT = {"title": "Loan offer (2027)", "body": "Dear {{customer_name}},\n\nWe offer you {{amount}} over {{tenure}}. {{nonsense_field}}\n\n{{lender_name}}"}


def template_audit(api):
    entries = api.get(f"{API}/audit", record=False, expect=200).json()["entries"]
    return [(entry["action"], (entry.get("detail") or {}).get("kind")) for entry in entries if entry["action"].startswith("template.")]


def check_preview(api, path, kind):
    r = api.get(path, record=False, expect=200)
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == f'inline; filename="{kind}-preview.pdf"'
    assert r.headers["cache-control"] == "no-store"
    assert r.content.startswith(b"%PDF-") and r.headers["content-length"] == str(len(r.content))


def test_overview(signed_in):
    admin = signed_in("admin")
    body = admin.get(TEMPLATES, expect=200).json()
    assert sorted(body) == ["custom", "fields", "kindList", "kinds", "signatureField"]
    assert sorted(body["kinds"]) == ["loan_agreement", "offer_letter"]
    # Keep-or-fix #3: the starting templates are in the baseline, so a second read is the same.
    assert admin.get(TEMPLATES, expect=200).json() == body


def test_refusals(anon, signed_in):
    officer = signed_in("loan_officer")
    admin = signed_in("admin")
    evil = {"Origin": "http://evil.example"}
    for api, status, code, headers in ((anon, 401, "unauthenticated", None), (officer, 403, "forbidden", None)):
        assert api.get(TEMPLATES, expect=status).json()["code"] == code
        assert api.get(f"{TEMPLATES}/offer_letter/preview", expect=status).json()["code"] == code
    for api, status, code, headers in ((anon, 401, "unauthenticated", None), (officer, 403, "forbidden", None), (admin, 403, "cross_origin", evil)):
        assert api.put(f"{TEMPLATES}/offer_letter/draft", json=TEXT, headers=headers, expect=status).json()["code"] == code
        assert api.delete(f"{TEMPLATES}/offer_letter/draft", headers=headers, expect=status).json()["code"] == code
        assert api.post(f"{TEMPLATES}/offer_letter/publish", headers=headers, expect=status).json()["code"] == code
        upload = multipart({"file": ("t.pdf", pdf(), "application/pdf")})
        upload["headers"].update(headers or {})
        r = api.post(f"{TEMPLATES}/offer_letter/upload", **upload, expect=status)
        assert r.json()["code"] == code


def test_unknown_kind(signed_in):
    admin = signed_in("admin")
    assert admin.put(f"{TEMPLATES}/brochure/draft", json=TEXT, expect=404).json()["code"] == "not_found"
    assert admin.delete(f"{TEMPLATES}/brochure/draft", expect=404).json()["code"] == "not_found"
    assert admin.post(f"{TEMPLATES}/brochure/publish", expect=404).json()["code"] == "not_found"
    assert admin.get(f"{TEMPLATES}/brochure/preview", expect=404).json()["code"] == "not_found"
    # The kind is checked before the upload is read.
    assert admin.post(f"{TEMPLATES}/brochure/upload", **multipart({"file": ("t.png", png(), "image/png")}), expect=404).json()["code"] == "not_found"


@pytest.mark.parametrize(
    "body, message",
    cases([
        ({"title": "X", "body": TEXT["body"]}, "Give the document a title."),
        ({"title": TEXT["title"], "body": "Too short."}, "Write the document’s wording."),
        ({}, "Give the document a title."),
    ]),
)
def test_draft_invalid(signed_in, body, message):
    r = signed_in("admin").put(f"{TEMPLATES}/offer_letter/draft", json=body, expect=400)
    assert r.json() == {"code": "invalid_input", "message": message}


def test_text_draft_preview_publish(signed_in):
    admin = signed_in("admin")
    draft = admin.put(f"{TEMPLATES}/offer_letter/draft", json=TEXT, expect=200).json()["draft"]
    assert (draft["version"], draft["status"], draft["source"]) == (0, "draft", "text")
    assert draft["unknownPlaceholders"] == ["nonsense_field"]
    check_preview(admin, f"{TEMPLATES}/offer_letter/preview?version=draft", "offer_letter")
    check_preview(admin, f"{TEMPLATES}/offer_letter/preview", "offer_letter")
    admin.get(TEMPLATES, expect=200)
    published = admin.post(f"{TEMPLATES}/offer_letter/publish", expect=200).json()["published"]
    assert (published["version"], published["status"], published["title"]) == (2, "published", TEXT["title"])
    overview = admin.get(TEMPLATES, expect=200).json()["kinds"]["offer_letter"]
    assert overview["draft"] is None and overview["published"]["placeholder"] is False
    assert admin.post(f"{TEMPLATES}/offer_letter/publish", expect=400).json() == {"code": "no_draft", "message": "There is no draft to publish."}
    assert admin.get(f"{TEMPLATES}/offer_letter/preview?version=draft", expect=404).json()["code"] == "not_found"
    # A second edition publishes as version 3.
    admin.put(f"{TEMPLATES}/offer_letter/draft", json={**TEXT, "title": "Loan offer (2028)"}, expect=200)
    assert admin.post(f"{TEMPLATES}/offer_letter/publish", expect=200).json()["published"]["version"] == 3
    assert template_audit(admin) == [
        ("template.published", "offer_letter"), ("template.draft_saved", "offer_letter"),
        ("template.published", "offer_letter"), ("template.draft_saved", "offer_letter"),
    ]


def test_pdf_upload(signed_in):
    admin = signed_in("admin")
    data = pdf("Facility letter")
    r = admin.post(f"{TEMPLATES}/loan_agreement/upload", **multipart({"file": ("Facility letter.pdf", data, "application/octet-stream")}, {"title": "  "}), expect=200)
    draft = r.json()["draft"]
    assert (draft["source"], draft["title"], draft["pdfFilename"], draft["version"]) == ("pdf", "Facility letter", "Facility letter.pdf", 0)
    assert "pdfPathname" not in draft and "pdfUrl" not in draft
    r = admin.post(f"{TEMPLATES}/loan_agreement/upload", **multipart({"file": ("f.pdf", data, "application/pdf")}, {"title": "Our facility letter"}), expect=200)
    assert r.json()["draft"]["title"] == "Our facility letter"
    admin.get(TEMPLATES, expect=200)
    admin.post(f"{TEMPLATES}/loan_agreement/publish")


@pytest.mark.parametrize(
    "data, name, code",
    [
        (png(), "letter.png", "invalid_file"),
        (b"%PDF-1.4\nthis is not really a pdf at all", "broken.pdf", "invalid_file"),
        (b"plain text, not a document", "letter.txt", "unsupported_type"),
    ],
    ids=["png", "broken-pdf", "text"],
)
def test_upload_rejected(signed_in, data, name, code):
    r = signed_in("admin").post(f"{TEMPLATES}/offer_letter/upload", **multipart({"file": (name, data, "application/pdf")}), expect=400)
    assert r.json()["code"] == code


def test_upload_without_a_file(signed_in):
    r = signed_in("admin").post(f"{TEMPLATES}/offer_letter/upload", **multipart(fields={"title": "x"}), expect=400)
    assert r.json()["code"] == "invalid_input"


def test_upload_too_large(signed_in):
    huge = pdf() + b"\n%" + b"x" * (5 * 1024 * 1024)
    r = signed_in("admin").post(f"{TEMPLATES}/offer_letter/upload", **multipart({"file": ("big.pdf", huge, "application/pdf")}), expect=413)
    assert r.json()["code"] == "file_too_large"


def test_discard_draft(signed_in):
    admin = signed_in("admin")
    admin.put(f"{TEMPLATES}/loan_agreement/draft", json=TEXT, record=False, expect=200)
    assert admin.delete(f"{TEMPLATES}/loan_agreement/draft", expect=200).json() == {"ok": True}
    assert admin.get(TEMPLATES, expect=200).json()["kinds"]["loan_agreement"]["draft"] is None
    # None left: still ok, and nothing recorded.
    assert admin.delete(f"{TEMPLATES}/loan_agreement/draft", expect=200).json() == {"ok": True}
    assert template_audit(admin) == [("template.draft_discarded", "loan_agreement"), ("template.draft_saved", "loan_agreement")]


@pytest.mark.fixed("#16", snapshot=True)
def test_custom_kind(signed_in):
    admin = signed_in("admin")
    admin.put(f"{SETTINGS}/documents", json={"kinds": [{"label": "Welcome pack", "requiresSignature": False}]}, record=False, expect=200)
    response = admin.get(TEMPLATES, expect=200)
    first_template_history(admin, response)
    overview = response.json()
    assert "welcome_pack" in overview["kinds"]
    admin.put(f"{TEMPLATES}/welcome_pack/draft", json={"title": "Welcome", "body": "Welcome, {{customer_name}}, to {{lender_name}}."}, expect=200)
    admin.post(f"{TEMPLATES}/welcome_pack/publish", expect=200)
    check_preview(admin, f"{TEMPLATES}/welcome_pack/preview", "welcome_pack")
    # A retired kind is still editable here.
    admin.put(f"{SETTINGS}/documents", json={"kinds": [{"key": "welcome_pack", "label": "Welcome pack", "retired": True}]}, record=False, expect=200)
    admin.put(f"{TEMPLATES}/welcome_pack/draft", json={"title": "Welcome", "body": "Welcome again, {{customer_name}}."}, expect=200)
