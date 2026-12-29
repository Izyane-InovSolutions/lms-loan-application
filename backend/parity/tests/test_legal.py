"""The terms and the privacy notice: public read, and the admin draft → publish cycle."""

import pytest

from _settings_helpers import API, SETTINGS, scrub_stub_urls  # noqa: F401

DRAFT = {"title": "Loan terms, 2027 edition", "body": "These terms apply to every application made from 1 January 2027."}


def legal_audit(api):
    entries = api.get(f"{API}/audit", record=False, expect=200).json()["entries"]
    return [(entry["action"], entry.get("entityId")) for entry in entries if entry["action"].startswith("legal.")]


@pytest.mark.parametrize("kind", ["terms", "privacy"])
def test_public_read(anon, kind):
    body = anon.get(f"{API}/legal/{kind}", expect=200).json()
    assert sorted(body) == ["body", "kind", "publishedAt", "title", "version"]


def test_public_read_twice_is_identical(anon):
    """Keep-or-fix #3: the placeholder v1 is in the baseline already."""
    assert anon.get(f"{API}/legal/terms", expect=200).json() == anon.get(f"{API}/legal/terms", expect=200).json()


def test_public_unknown_kind(anon):
    assert anon.get(f"{API}/legal/cookies", expect=404).json()["code"] == "not_found"


@pytest.mark.parametrize("kind", ["terms", "privacy"])
def test_admin_read(signed_in, kind):
    admin = signed_in("admin")
    body = admin.get(f"{API}/admin/legal/{kind}", expect=200).json()
    assert body["draft"] is None and body["placeholder"] is True
    assert admin.get(f"{API}/admin/legal/{kind}", expect=200).json() == body


def test_admin_refusals(anon, signed_in):
    assert anon.get(f"{API}/admin/legal/terms", expect=401).json()["code"] == "unauthenticated"
    # The kind is checked after sign-in.
    assert anon.get(f"{API}/admin/legal/cookies", expect=401).json()["code"] == "unauthenticated"
    officer = signed_in("loan_officer")
    assert officer.get(f"{API}/admin/legal/terms", expect=403).json()["code"] == "forbidden"
    assert officer.put(f"{API}/admin/legal/terms/draft", json=DRAFT, expect=403).json()["code"] == "forbidden"
    assert officer.delete(f"{API}/admin/legal/terms/draft", expect=403).json()["code"] == "forbidden"
    assert officer.post(f"{API}/admin/legal/terms/publish", expect=403).json()["code"] == "forbidden"
    assert anon.put(f"{API}/admin/legal/terms/draft", json=DRAFT, expect=401).json()["code"] == "unauthenticated"
    assert anon.delete(f"{API}/admin/legal/terms/draft", expect=401).json()["code"] == "unauthenticated"
    assert anon.post(f"{API}/admin/legal/terms/publish", expect=401).json()["code"] == "unauthenticated"
    admin = signed_in("admin")
    evil = {"Origin": "http://evil.example"}
    assert admin.put(f"{API}/admin/legal/terms/draft", json=DRAFT, headers=evil, expect=403).json()["code"] == "cross_origin"
    assert admin.delete(f"{API}/admin/legal/terms/draft", headers=evil, expect=403).json()["code"] == "cross_origin"
    assert admin.post(f"{API}/admin/legal/terms/publish", headers=evil, expect=403).json()["code"] == "cross_origin"


def test_unknown_kind_for_admin(signed_in):
    admin = signed_in("admin")
    assert admin.get(f"{API}/admin/legal/cookies", expect=404).json()["code"] == "not_found"
    assert admin.put(f"{API}/admin/legal/cookies/draft", json=DRAFT, expect=404).json()["code"] == "not_found"
    assert admin.delete(f"{API}/admin/legal/cookies/draft", expect=404).json()["code"] == "not_found"
    assert admin.post(f"{API}/admin/legal/cookies/publish", expect=404).json()["code"] == "not_found"


@pytest.mark.parametrize(
    "body",
    [{}, {"title": "Ok", "body": DRAFT["body"]}, {"title": DRAFT["title"], "body": "Too short."}, {"title": "   abc  ", "body": "   " + "x" * 19 + "   "}],
)
def test_draft_invalid(signed_in, body):
    r = signed_in("admin").put(f"{API}/admin/legal/terms/draft", json=body, expect=400)
    assert r.json() == {"code": "invalid_input", "message": "Give the document a title and its full text."}


def test_publish_without_a_draft(signed_in):
    r = signed_in("admin").post(f"{API}/admin/legal/privacy/publish", expect=400)
    assert r.json() == {"code": "no_draft", "message": "Save a draft before publishing."}


def test_draft_publish_cycle(signed_in, anon):
    admin = signed_in("admin")
    terms = f"{API}/admin/legal/terms"
    draft = admin.put(f"{terms}/draft", json=DRAFT, expect=200).json()["draft"]
    assert (draft["title"], draft["version"], draft["status"]) == (DRAFT["title"], None, "draft")
    # Saving again changes the same draft.
    again = admin.put(f"{terms}/draft", json={**DRAFT, "title": "  Loan terms (2027)  "}, expect=200).json()["draft"]
    assert again["id"] == draft["id"] and again["title"] == "Loan terms (2027)"
    admin.get(terms, expect=200)
    # The public still reads the published version until it is published.
    anon.get(f"{API}/legal/terms", expect=200)
    published = admin.post(f"{terms}/publish", expect=200).json()["published"]
    assert (published["version"], published["status"], published["title"]) == (2, "published", "Loan terms (2027)")
    assert anon.get(f"{API}/legal/terms", expect=200).json()["version"] == 2
    after = admin.get(terms, expect=200).json()
    assert after["draft"] is None and after["placeholder"] is False
    assert [entry["status"] for entry in after["history"]][:2] == ["published", "archived"]
    assert admin.get(SETTINGS, record=False, expect=200).json()["legalPlaceholders"] == {"terms": False, "privacy": True}
    # Nothing left to publish.
    assert admin.post(f"{terms}/publish", expect=400).json()["code"] == "no_draft"
    assert legal_audit(admin) == [("legal.published", "terms"), ("legal.draft_saved", "terms"), ("legal.draft_saved", "terms")]


def test_discard_draft(signed_in):
    admin = signed_in("admin")
    privacy = f"{API}/admin/legal/privacy"
    admin.put(f"{privacy}/draft", json=DRAFT, expect=200)
    assert admin.delete(f"{privacy}/draft", expect=200).json() == {"ok": True}
    assert admin.get(privacy, expect=200).json()["draft"] is None
    # Discarding when there is none still answers ok, and is still recorded.
    assert admin.delete(f"{privacy}/draft", expect=200).json() == {"ok": True}
    assert legal_audit(admin) == [("legal.draft_discarded", "privacy"), ("legal.draft_discarded", "privacy"), ("legal.draft_saved", "privacy")]
