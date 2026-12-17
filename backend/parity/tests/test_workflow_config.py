"""The workflow as staff read it (GET /workflow) and the Workflow editor: draft, publish,
restore, move cases, and where each document is sent.

Every test here moves the baseline's version 1 to a number of its own first
(own_workflow_versions in _settings_helpers.py), because Node keeps published versions in
memory by number."""

import copy

import pytest

from _settings_helpers import API, own_workflow_versions, scrub_stub_urls  # noqa: F401

EDITOR = f"{API}/admin/workflow"


@pytest.fixture(autouse=True)
def _own_versions(own_workflow_versions):
    return own_workflow_versions


def published_definition(api):
    return copy.deepcopy(api.get(EDITOR, record=False, expect=200).json()["published"]["definition"])


def edited(definition):
    """The published workflow with a stage renamed and a checklist item added: still valid."""
    definition = copy.deepcopy(definition)
    for state in definition["states"]:
        if state["id"] == "decision":
            state["label"] = "Credit committee"
    definition["checklist"].append({"label": "References called", "hint": "Two references.", "requiredToApprove": False})
    return definition


def add_case(conn, reference, state, version):
    conn.execute(
        "INSERT INTO applications (reference, submission_key, loan_type, applicant_email, applicant_name, amount, tenure, total_repayable, monthly_instalment, data, state, status, workflow_version)"
        " VALUES (%s, %s, 'personal', %s, 'Case Applicant', 5000, 6, 6000, 1000, '{}'::jsonb, %s, 'in_review', %s)",
        (reference, f"parity-{reference}", f"{reference.lower()}@parity.test", state, version),
    )


def test_staff_read(signed_in):
    officer = signed_in("loan_officer")
    body = officer.get(f"{API}/workflow", expect=200).json()
    assert sorted(body) == ["current", "versions"] and body["versions"] == []
    # Keep-or-fix #3: built in the baseline already, so a second read is the same.
    assert officer.get(f"{API}/workflow", expect=200).json() == body
    signed_in("dsa").get(f"{API}/workflow", expect=200)


def test_read_refusals(anon, signed_in):
    assert anon.get(f"{API}/workflow", expect=401).json()["code"] == "unauthenticated"
    assert signed_in("customer").get(f"{API}/workflow", expect=403).json()["code"] == "forbidden"
    officer = signed_in("loan_officer")
    for path in (EDITOR, f"{EDITOR}/documents"):
        assert anon.get(path, expect=401).json()["code"] == "unauthenticated"
        assert officer.get(path, expect=403).json()["code"] == "forbidden"


def test_editor_read(signed_in):
    admin = signed_in("admin")
    body = admin.get(EDITOR, expect=200).json()
    assert body["draft"] is None and body["published"]["legacy"] is True
    assert admin.get(EDITOR, expect=200).json() == body
    documents = admin.get(f"{EDITOR}/documents", expect=200).json()
    assert admin.get(f"{EDITOR}/documents", expect=200).json() == documents


WRITES = [
    ("PUT", f"{EDITOR}/draft", {"definition": {}}),
    ("DELETE", f"{EDITOR}/draft", None),
    ("POST", f"{EDITOR}/publish", {}),
    ("POST", f"{EDITOR}/move-cases", None),
    ("POST", f"{EDITOR}/restore", {"version": 1}),
    ("PUT", f"{EDITOR}/documents/offer_letter", {"stages": []}),
]


@pytest.mark.parametrize("method, path, body", WRITES, ids=[f"{m} {p.rsplit('/', 1)[-1]}" for m, p, _ in WRITES])
def test_write_refusals(anon, signed_in, method, path, body):
    assert anon.request(method, path, json=body, expect=401).json()["code"] == "unauthenticated"
    assert signed_in("loan_officer").request(method, path, json=body, expect=403).json()["code"] == "forbidden"
    r = signed_in("admin").request(method, path, json=body, headers={"Origin": "http://evil.example"}, expect=403)
    assert r.json()["code"] == "cross_origin"


def test_draft_publish_cycle(signed_in):
    admin = signed_in("admin")
    assert admin.post(f"{EDITOR}/publish", json={}, expect=400).json() == {"code": "no_draft", "message": "Save a draft before publishing."}
    definition = edited(published_definition(admin))
    saved = admin.put(f"{EDITOR}/draft", json={"definition": definition, "note": "  Committee stage  "}, expect=200).json()
    assert saved["draft"]["note"] == "Committee stage" and saved["validation"]["errors"] == []
    admin.get(EDITOR, expect=200)
    # Staff still see the published workflow until the draft is published.
    assert admin.get(f"{API}/workflow", expect=200).json()["current"]["legacy"] is True
    published = admin.post(f"{EDITOR}/publish", json={"note": "Committee"}, expect=200).json()["published"]
    assert published["legacy"] is False
    current = admin.get(f"{API}/workflow", expect=200).json()["current"]
    assert [s["label"] for s in current["states"] if s["id"] == "decision"] == ["Credit committee"]
    history = admin.get(EDITOR, expect=200).json()["history"]
    assert [entry["status"] for entry in history][:2] == ["published", "retired"]
    entries = admin.get(f"{API}/audit", record=False, expect=200).json()["entries"]
    assert [entry["action"] for entry in entries if entry["action"].startswith("workflow.")] == ["workflow.published", "workflow.draft_saved"]


def test_invalid_draft_is_saved_but_not_published(signed_in):
    admin = signed_in("admin")
    broken = {"start": "nowhere", "states": [{"id": "Only One!", "label": "Only", "type": "nonsense", "actions": [{"label": "Go", "kind": "teleport", "to": "mars"}]}]}
    saved = admin.put(f"{EDITOR}/draft", json={"definition": broken}, expect=200).json()
    assert saved["validation"]["errors"]
    r = admin.post(f"{EDITOR}/publish", json={}, expect=400)
    body = r.json()
    assert body["code"] == "invalid_workflow" and body["message"].startswith("Fix these first: ") and body["errors"]


def test_draft_sanitised(signed_in):
    """Saving never refuses: the definition is reduced to the fields a workflow has."""
    admin = signed_in("admin")
    admin.put(f"{EDITOR}/draft", json={"definition": "nonsense"}, expect=200)
    admin.put(f"{EDITOR}/draft", json={}, expect=200)


def test_discard_draft(signed_in):
    admin = signed_in("admin")
    admin.put(f"{EDITOR}/draft", json={"definition": edited(published_definition(admin))}, record=False, expect=200)
    assert admin.delete(f"{EDITOR}/draft", expect=200).json() == {"ok": True}
    assert admin.get(EDITOR, expect=200).json()["draft"] is None
    assert admin.delete(f"{EDITOR}/draft", expect=200).json() == {"ok": True}


@pytest.mark.parametrize("version", [0, -1, 1.5, "two", None])
def test_restore_invalid_version(signed_in, version):
    r = signed_in("admin").post(f"{EDITOR}/restore", json={"version": version}, expect=400)
    assert r.json() == {"code": "invalid_version", "message": "Choose a version to restore."}


def test_restore_unknown_version(signed_in):
    r = signed_in("admin").post(f"{EDITOR}/restore", json={"version": 1}, expect=404)
    assert r.json() == {"code": "not_found", "message": "That version does not exist."}


def test_restore_cycle(signed_in, own_workflow_versions):
    admin = signed_in("admin")
    original = own_workflow_versions
    admin.put(f"{EDITOR}/draft", json={"definition": edited(published_definition(admin))}, record=False, expect=200)
    admin.post(f"{EDITOR}/publish", json={}, record=False, expect=200)
    # Back to the original: it becomes the draft, then published again as a new version.
    restored = admin.post(f"{EDITOR}/restore", json={"version": original}, expect=200).json()
    assert restored["draft"]["note"] == f"Restored from version {original}"
    assert restored["validation"]["errors"] == []
    # A draft can't be restored from (only published or retired versions).
    assert admin.post(f"{EDITOR}/restore", json={"version": original + 2}, expect=404).json()["code"] == "not_found"
    published = admin.post(f"{EDITOR}/publish", json={}, expect=200).json()["published"]
    assert published["version"] == original + 2
    assert [s["label"] for s in published["definition"]["states"] if s["id"] == "decision"] == ["Credit decision"]


def test_move_cases(signed_in, baseline, own_workflow_versions):
    admin = signed_in("admin")
    conn = baseline[0]
    add_case(conn, "PAR-0101", "in_review", own_workflow_versions)
    add_case(conn, "PAR-0102", "gone_stage", own_workflow_versions)
    add_case(conn, "PAR-0103", "declined", own_workflow_versions)
    assert admin.post(f"{EDITOR}/move-cases", expect=200).json() == {"moved": 0, "kept": 0}
    admin.put(f"{EDITOR}/draft", json={"definition": edited(published_definition(admin))}, record=False, expect=200)
    admin.post(f"{EDITOR}/publish", json={}, record=False, expect=200)
    # Open cases stay on the version they started on, until moved.
    staff = admin.get(f"{API}/workflow", expect=200).json()
    assert [version["version"] for version in staff["versions"]] == [own_workflow_versions]
    assert admin.post(f"{EDITOR}/move-cases", expect=200).json() == {"moved": 1, "kept": 1}
    rows = dict(conn.execute("SELECT reference, workflow_version FROM applications ORDER BY reference").fetchall())
    assert rows == {"PAR-0101": own_workflow_versions + 1, "PAR-0102": own_workflow_versions, "PAR-0103": own_workflow_versions}


def test_document_stages(signed_in):
    admin = signed_in("admin")
    path = f"{EDITOR}/documents/offer_letter"
    body = admin.put(path, json={"stages": [{"stateId": "approved", "required": True}, {"stateId": "accepted"}]}, expect=200).json()
    assert body["sending"]["offer_letter"] == [{"stateId": "approved", "required": True}, {"stateId": "accepted", "required": False}]
    assert body["openOnOlder"] == 0
    assert admin.get(f"{EDITOR}/documents", expect=200).json()["sending"] == body["sending"]
    assert admin.get(EDITOR, record=False, expect=200).json()["published"]["legacy"] is False
    # Sent nowhere.
    assert "offer_letter" not in admin.put(path, json={"stages": []}, expect=200).json()["sending"]


def test_document_stages_errors(signed_in):
    admin = signed_in("admin")
    assert admin.put(f"{EDITOR}/documents/brochure", json={"stages": []}, expect=404).json()["code"] == "not_found"
    r = admin.put(f"{EDITOR}/documents/offer_letter", json={"stages": [{"stateId": "paid_out"}]}, expect=400)
    assert r.json() == {"code": "invalid_input", "message": "Choose stages of the published workflow."}
    r = admin.put(f"{EDITOR}/documents/offer_letter", json={"stages": [{"stateId": "nowhere"}]}, expect=400)
    assert r.json()["code"] == "invalid_input"
    # Someone has a draft open.
    admin.put(f"{EDITOR}/draft", json={"definition": edited(published_definition(admin))}, record=False, expect=200)
    r = admin.put(f"{EDITOR}/documents/offer_letter", json={"stages": []}, expect=409)
    assert r.json()["code"] == "draft_open"


def test_document_stages_retired_kind(signed_in):
    admin = signed_in("admin")
    admin.put(f"{API}/settings/documents", json={"kinds": [{"label": "Welcome pack", "retired": True}]}, record=False, expect=200)
    r = admin.put(f"{EDITOR}/documents/welcome_pack", json={"stages": [{"stateId": "approved"}]}, expect=404)
    assert r.json()["code"] == "not_found"
