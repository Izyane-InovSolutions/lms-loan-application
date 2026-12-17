"""A pre-approved offer needs a usable latest credit report (applications/crb_usable.py).

Every case goes through POST /api/v1/applications/:id/actions. The cases are shared with Node, whose
tests/offerCreditReport.test.js must give the same answers."""
import copy
import datetime as dt
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.test import Client

from applications import crb_provider
from applications.crb_normalize import build_stored_report
from applications.crb_provider import demo_report
from core.json import dumps
from core.security import sessions
from core.settings_store import get_setting, set_setting
from staff.db import execute, fetch_all, fetch_one, now
from workflow.versions import get_published_workflow, invalidate, publish_draft_workflow, save_draft_workflow

pytestmark = pytest.mark.django_db
SHARED = json.loads((Path(__file__).parents[2] / "tests/fixtures/offerCreditReport.json").read_text(encoding="utf-8"))
NRC, ANSWERS, CASES = SHARED["nrc"], SHARED["answers"], SHARED["cases"]
TEST_PERSON = "390791/99/9"


def stored_report(name):
    """The crb_reports row a credit check files for this answer."""
    if name == "sample":
        return {"provider": "demo", **demo_report({"nrc": NRC})}
    if name != "testPerson":
        return {"provider": "product109", **build_stored_report(ANSWERS[name], {"nrc": NRC})}
    # As Product109Provider files it: asked about, and answered for, the bureau's own test person.
    raw = copy.deepcopy(ANSWERS["fullProfile"])
    raw["reportData"]["personalProfile"]["nationalID"] = TEST_PERSON
    built = build_stored_report(raw, {"nrc": TEST_PERSON})
    built["report"]["testIdentity"] = {"nrc": TEST_PERSON, "applicantNrc": NRC}
    return {"provider": "product109", **built}


def person(role):
    user = fetch_one("INSERT INTO users (email, name, role, status) VALUES (%s, %s, %s, 'active') RETURNING *", [f"offer-{uuid.uuid4().hex[:10]}@unit.test", f"Unit {role}", role])
    client = Client()
    client.cookies[sessions.SESSION_COOKIE] = sessions.create_session(SimpleNamespace(META={"REMOTE_ADDR": "127.0.0.1"}), user).token
    client.id = str(user["id"])
    return client


@pytest.fixture(autouse=True)
def no_bureau_requests(monkeypatch):
    """Deciding on an offer reads the reports on file; it never asks the bureau."""
    def refuse(*args, **kwargs):
        raise AssertionError("the bureau was asked")
    monkeypatch.setattr(crb_provider, "load_client", refuse)


@pytest.fixture
def ready():
    """Makes a pre-approved case its partner confirmed, taken by `officer`: only the offer is left to issue."""
    personal = {**(get_setting("products").get("personal") or {}), "preApproval": {"enabled": True, "partnerId": "mou-partner", "maxAmount": 20000}}
    set_setting("products", {**get_setting("products"), "personal": personal})
    officer = person("loan_officer")

    def make(reports=(), applicant=None, holder=officer):
        changes = dict(applicant or {})
        data = {"employmentInfo": {"nationality": changes.pop("nationality", "Zambia")},
                "personalInfo": {"firstName": "Ada", "surname": "Banda", "nrc": NRC, "birthDate": "1990-05-01", **changes}}
        flow = get_published_workflow()
        row = fetch_one("INSERT INTO applications (reference, submission_key, loan_type, applicant_email, applicant_name, amount, tenure, total_repayable, monthly_instalment, data, state, workflow_version, "
                        "assigned_officer, state_assignee, pre_approval) VALUES (%s, %s, 'personal', 'offer@unit.test', 'Ada Banda', 5000, 6, 5600, 933.33, %s::jsonb, %s, %s, %s, %s, %s::jsonb) RETURNING id",
                        [f"UNIT-{uuid.uuid4().hex[:10]}", uuid.uuid4().hex, dumps(data), flow["definition"]["start"], flow["version"], holder.id, holder.id,
                         dumps({"stage": "issue", "partnerId": "mou-partner", "partnerName": "Mou Partner", "mouReference": "MOU-1", "partnerDecision": {"confirmed": True, "byName": "Hilda HR"}})])
        id = str(row["id"])
        execute("INSERT INTO prescreens (application_id, ruleset_version, facts, rule_results, outcome) VALUES (%s, 1, '{}', '[]', 'pass')", [id])
        for index, name in enumerate(reports):
            stored = stored_report(name)
            execute("INSERT INTO crb_reports (application_id, provider, score, report, created_at) VALUES (%s, %s, %s, %s::jsonb, %s)",
                    [id, stored["provider"], stored["score"], dumps(stored["report"]), now() - dt.timedelta(minutes=len(reports) - index)])
        return id
    return SimpleNamespace(make=make, officer=officer)


def application(id):
    return fetch_one("SELECT * FROM applications WHERE id=%s", [id])


def reports_of(id):
    return fetch_all("SELECT * FROM crb_reports WHERE application_id=%s ORDER BY created_at DESC", [id])


def audits(id):
    return fetch_all("SELECT action, actor_id, detail FROM audit_log WHERE entity_id=%s AND action ~ 'pre_approval|issue_offer' ORDER BY id", [id])


def act(client, id, action, **body):
    return client.post(f"/api/v1/applications/{id}/actions", data=json.dumps({"action": action, "version": application(id)["version"], **body}), content_type="application/json")


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_only_a_usable_latest_report_issues_the_offer(case, ready, monkeypatch):
    id = ready.make(case["reports"], case.get("applicant"))
    before, reports = application(id), reports_of(id)
    if case.get("production"):
        monkeypatch.setenv("VERCEL_ENV", "production")
    blocked = ready.officer.get(f"/api/v1/applications/{id}").json()["workflow"]["preApproval"]["issueBlocked"]
    response = act(ready.officer, id, "issue_offer")
    [audit] = audits(id)
    # The credit checks on file are the evidence: they stay as they were, and no new one is made.
    assert reports_of(id) == reports
    if not case["refusal"]:
        assert response.status_code == 200, response.content
        assert blocked is None
        after = application(id)
        assert (after["state"], after["status"], after["pre_approval"]["stage"]) == ("approved", "approved", "issued")
        assert audit["action"] == "application.issue_offer" and audit["detail"]["creditReportId"] == str(reports[0]["id"])
        return
    assert response.status_code == 409 and response.json() == {"code": "invalid_state", "message": blocked}
    assert blocked.endswith("full review.")
    # The case doesn't move, and nothing is decided on it.
    assert application(id) == before
    assert fetch_all("SELECT id FROM appraisals WHERE application_id=%s", [id]) == []
    assert (audit["action"], str(audit["actor_id"])) == ("application.pre_approval_blocked", ready.officer.id)
    assert audit["detail"] == {"reference": before["reference"], "creditReport": case["refusal"], "creditReportId": str(reports[0]["id"]) if reports else None, "message": blocked}


def test_the_server_named_production_refuses_sample_data(ready, settings):
    id = ready.make(["sample"])
    settings.IS_PRODUCTION = True
    assert "test data" in act(ready.officer, id, "issue_offer").json()["message"]
    assert audits(id)[0]["detail"]["creditReport"] == "sample"


def test_it_holds_when_no_credit_bureau_is_connected(ready, monkeypatch):
    monkeypatch.setenv("CRB_PROVIDER", "none")
    id = ready.make()
    assert "credit report isn’t in yet" in act(ready.officer, id, "issue_offer").json()["message"]


def test_nothing_about_the_report_is_taken_from_the_request(ready):
    id = ready.make(["only109"])
    response = act(ready.officer, id, "issue_offer", creditReport=None, crbReports=[stored_report("fullProfile")], report={"found": True, "sample": True}, override=True, force=True)
    assert response.status_code == 409
    id = ready.make(["only109"], holder=(admin := person("admin")))
    assert act(admin, id, "issue_offer", override=True).status_code == 409


def test_the_applicant_still_has_the_usual_full_review(ready):
    id = ready.make(["only109"])
    assert act(ready.officer, id, "issue_offer").status_code == 409
    left = act(ready.officer, id, "leave_pre_approval", rationale="The bureau sent no profile")
    assert left.status_code == 200, left.content
    assert [(entry["action"], entry["detail"]["creditReport"]) for entry in audits(id)] == [("application.pre_approval_blocked", "no_profile"), ("application.leave_pre_approval", "no_profile")]
    assert act(ready.officer, id, "start_review").status_code == 200
    after = application(id)
    assert (after["status"], after["pre_approval"]["stage"]) == ("in_review", "review")


def test_the_rules_it_had_still_apply(ready):
    id = ready.make(["fullProfile"])
    assert act(ready.officer, id, "issue_offer", amount=25000).json()["code"] == "invalid_amount"
    execute("UPDATE prescreens SET outcome='decline' WHERE application_id=%s", [id])
    assert "recommend a decline" in act(ready.officer, id, "issue_offer").json()["message"]
    execute("UPDATE prescreens SET outcome='pass' WHERE application_id=%s", [id])
    execute("UPDATE applications SET sourced_by=%s WHERE id=%s", [ready.officer.id, id])
    assert act(ready.officer, id, "issue_offer").json()["code"] == "four_eyes"
    assert audits(id) == []


def test_a_first_stage_that_approves_needs_the_same_report_on_the_route(ready):
    definition = copy.deepcopy(get_published_workflow()["definition"])
    start = next(state for state in definition["states"] if state["id"] == definition["start"])
    start["actions"].append({"id": "approve_now", "label": "Approve now", "kind": "approve", "to": "approved", "permission": "cases.decide", "options": {}})
    save_draft_workflow(definition, None, None)
    publish_draft_workflow(None, None)
    try:
        admin = person("admin")
        approve = {"actionId": "approve_now", "rationale": "Approved without a review"}
        id = ready.make(["only109"], holder=admin)
        refused = act(admin, id, "transition", **approve)
        assert refused.status_code == 409 and "no credit profile" in refused.json()["message"]
        assert [(entry["action"], entry["detail"]["creditReport"]) for entry in audits(id)] == [("application.pre_approval_blocked", "no_profile")]
        # Off the route it is an ordinary decision, with the rules it always had.
        assert act(admin, id, "leave_pre_approval", rationale="The bureau sent no profile").status_code == 200
        ordinary = act(admin, id, "transition", **approve)
        assert ordinary.status_code == 200, ordinary.content
        assert act(admin, ready.make(["fullProfile"], holder=admin), "transition", **approve).status_code == 200
    finally:
        invalidate()


def test_node_and_django_say_the_same():
    """The refusals staff read are the same text in both."""
    from applications.crb_usable import REFUSALS
    source = (Path(__file__).parents[2] / "api/_lib/crb/usable.js").read_text(encoding="utf-8")
    for refusal, message in REFUSALS.items():
        assert f"  {refusal}: '{message}',\n" in source
    assert {case["refusal"] for case in CASES} == {*REFUSALS, None}
