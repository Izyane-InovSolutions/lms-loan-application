"""Database side effects and concurrency guards used by submission's background jobs."""
import datetime as dt
import json

import pytest

from applications import credit_pull, prescreen, records, zra_verification
from core.json import dumps
from db.models import Application, ApplicationEvent, Consent, CrbReport, Prescreen
from staff.db import execute
from workflow import runtime
from tests import golden
from .test_application_helpers import node

MODULE = "test_submission_services"


def application():
    row = Application.objects.create(reference="LOS-2026-999999", submission_key="fixture-999999", loan_type="personal", applicant_email="fixture@parity.test", applicant_name="Ada Banda", amount=5000, tenure=6, total_repayable=5600, monthly_instalment=933.33,
        state="start", workflow_version=991, data={"personalInfo": {"firstName": "Ada", "surname": "Banda", "nrc": "123456/78/9", "birthDate": "1990-01-01"}, "employmentInfo": {"nationality": "Zambia"}}, checks={"officerTick": True})
    return records.find_application(str(row.pk))


def flow():
    return {"version": 991, "definition": {"start": "start", "states": [{"id": "start", "type": "work"}, {"id": "declined", "type": "final"}]}, "analysis": {"categories": {"start": "submitted", "declined": "declined"}}}


@pytest.mark.django_db
def test_system_moves_cannot_overwrite_newer_case_or_duplicate_event(monkeypatch):
    case = application()
    monkeypatch.setattr(runtime, "get_workflow_version", lambda _: flow())
    moved = runtime.system_transition(case, "declined", event={"type": "status", "message": "Declined", "visible_to_customer": True})
    assert moved["application"]["version"] == 1 and moved["application"]["status"] == "declined"
    assert runtime.system_transition(case, "declined", event={"type": "status", "message": "Stale"}) is None
    assert ApplicationEvent.objects.count() == 1
    event = ApplicationEvent.objects.get()
    assert event.from_status == "submitted" and event.to_status == "declined"
    assert event.detail == {"fromState": "start", "toState": "declined"}


@pytest.mark.django_db
def test_policy_replaces_one_prescreen_and_auto_declines_only_unclaimed_start(monkeypatch):
    case = application()
    policy = {"version": 27, "rules": []}
    monkeypatch.setattr(prescreen, "get_published_ruleset", lambda: policy)
    monkeypatch.setattr(prescreen, "flat_rules", lambda _: [{"id": "minimum", "enabled": True, "fact": "amount", "operator": "gt", "value": 1000, "outcome": "decline", "message": "Too large", "loanTypes": ["personal"]}])
    monkeypatch.setattr(prescreen, "get_provider", lambda: None)
    monkeypatch.setattr(prescreen, "get_crb", lambda: None)
    monkeypatch.setattr(prescreen, "get_setting", lambda _: {"autoDecline": True})
    monkeypatch.setattr(runtime, "get_workflow_version", lambda _: flow())
    result = prescreen.run_prescreen(case["id"])
    assert result["rulesetVersion"] == 27 and result["outcome"] == "decline" and result["aiReview"] is None
    assert records.find_application(case["id"])["status"] == "declined"
    assert result["ruleResults"][0]["state"] == "fired"
    assert result["facts"]["_notes"]["location"]["gps"] is None
    prescreen.run_prescreen(case["id"])
    assert Prescreen.objects.count() == 1
    assert ApplicationEvent.objects.filter(type="status").count() == 1


@pytest.mark.django_db
def test_credit_pull_requires_consent_serializes_and_stores_each_enquiry(monkeypatch):
    case = application()
    from applications.crb_provider import DemoProvider
    monkeypatch.setattr(credit_pull, "get_crb", lambda: DemoProvider())
    refreshed = []
    monkeypatch.setattr(credit_pull, "run_prescreen", lambda *a, **k: refreshed.append(a))
    class Lock:
        held = False
        def set(self, key, value, **kwargs):
            assert kwargs == {"nx": True, "ex": 180}
            assert key == f"los:crb-pull:{case['id']}"
            if self.held:
                return None
            self.held = True
            return "OK"
        def delete(self, key):
            self.held = False
    lock = Lock()
    monkeypatch.setattr(credit_pull, "kv", lock)
    with pytest.raises(credit_pull.CreditPullError) as refusal:
        credit_pull.pull_credit_report(case)
    assert refusal.value.code == "no_consent" and CrbReport.objects.count() == 0
    Consent.objects.create(application_id=case["id"], type="crb_notice", granted=True, notice_version="fixture", method="applicant_checkbox")
    lock.held = True
    with pytest.raises(credit_pull.CreditPullError) as refusal:
        credit_pull.pull_credit_report(case)
    assert refusal.value.code == "crb_in_progress"
    lock.held = False
    credit_pull.pull_credit_report(case)
    credit_pull.pull_credit_report(case)
    assert CrbReport.objects.count() == 2 and len(refreshed) == 2 and lock.held is False
    assert ApplicationEvent.objects.filter(type="crb").count() == 2


@pytest.mark.django_db
def test_advisory_zra_merge_keeps_officer_changes_and_failure_does_not_move_case(monkeypatch):
    case = application()
    monkeypatch.setattr(zra_verification, "get_config", lambda: {"config": {"baseUrl": "https://fixture.test", "apiKey": "fixture", "username": "fixture", "password": "fixture"}})
    class Client:
        def __init__(self, config):
            pass
        def lookup(self, kind, value):
            execute("UPDATE applications SET checks=checks || %s::jsonb WHERE id=%s", [dumps({"concurrentTick": True}), case["id"]])
            return {"found": True, "taxpayer": {"name": "Ada Banda", "tpin": "123"}}
    assert zra_verification.verify_application(case["id"], client_factory=Client)["status"] == "verified"
    row = records.find_application(case["id"])
    assert row["checks"]["officerTick"] is True and row["checks"]["concurrentTick"] is True
    assert row["version"] == case["version"] and row["status"] == "submitted"
    class Offline(Client):
        def lookup(self, *args):
            from applications.zra import ZraError
            raise ZraError("Offline", "zra_timeout")
    assert zra_verification.verify_application(case["id"], client_factory=Offline)["reason"] == "zra_timeout"
    assert records.find_application(case["id"])["status"] == "submitted"


def test_zra_identifiers_and_messages_match_node():
    samples = [{"loanType": "personal", "data": {}}, {"loanType": "personal", "data": {"personalInfo": {"nrc": " 123456/10/1 ", "passportNumber": "P123"}}}, {"loanType": "personal", "data": {"personalInfo": {"passportNumber": " P123 "}}}, {"loanType": "business", "data": {"businessInfo": {"tpin": "123-456"}}}]
    statuses = [{"status": "verified", "lookupType": "NRC", "tpin": "123", "name": "Ada"}, {"status": "not_found", "lookupType": "TPIN"}, {"status": "unavailable"}, {"status": "mismatch", "nameMatches": False, "documentMismatches": [{}], "tpin": "123", "name": "Ada"}]
    script = "import {zraIdentifierFor,ZRA_MESSAGES} from './api/_lib/zra/verifyApplication.js';let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s);console.log(JSON.stringify({identifiers:x.samples.map(zraIdentifierFor),messages:x.statuses.map(v=>ZRA_MESSAGES[v.status](v))}));"
    payload = {"samples": samples, "statuses": statuses}
    actual = {"identifiers": [zra_verification.identifier_for(v) for v in samples], "messages": [zra_verification.message(v) for v in statuses]}
    for source, _, expected in golden.expectations(MODULE, "zra-identifiers-and-messages", payload, lambda: node(script, payload)):
        assert actual == expected, source


def test_state_entry_skips_irrelevant_appraisal_and_sets_offer_deadline_like_node():
    definition = {"start": "appraisal", "states": [{"id": "appraisal", "type": "work", "appraisal": True, "actions": [{"kind": "move", "to": "offer"}]}, {"id": "offer", "type": "offer"}]}
    flow = {"definition": definition, "version": 5, "analysis": {"categories": {"appraisal": "in_review", "offer": "approved"}}}
    cases = [{"loanType": "personal", "data": {"collateral": {"items": items}}} for items in ([], [{"value": 1000}])]
    settings = {"offers": {"expiryDays": 14}}
    script = "import {entryChanges} from './api/_lib/workflow.js';let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s);console.log(JSON.stringify(x.cases.map(a=>entryChanges(x.flow,a,'appraisal',x.settings,new Date('2026-12-07T10:00:00Z')))));"
    from core.json import camelize
    actual = [runtime.entry_changes(flow, case, "appraisal", settings, dt.datetime(2026, 12, 7, 10, tzinfo=dt.timezone.utc)) for case in cases]
    actual = [{"target": item["target"], "changes": camelize(item["changes"])} for item in actual]
    payload = {"flow": flow, "cases": cases, "settings": settings}
    for source, _, expected in golden.expectations(MODULE, "state-entry-changes", payload, lambda: node(script, payload)):
        assert json.loads(dumps(actual)) == expected, source


@pytest.mark.django_db
def test_lms_uncertain_send_is_never_automatically_repeated_and_reference_guard_wins(monkeypatch):
    from applications import lms_sync
    from applications.lms import LmsError
    case = application()
    execute("UPDATE applications SET lms_sync_status='pending' WHERE id=%s", [case["id"]])
    sent = []
    class Lms:
        config = {"referenceField": "los_reference"}
        def create_application(self, payload):
            sent.append(payload)
            raise LmsError("The LMS did not respond (timed out).", uncertain=True)
        def find_by_reference(self, *args):
            return {"name": "EXISTING-LMS-LOAN"}
    monkeypatch.setattr(lms_sync, "get_lms", lambda: Lms())
    monkeypatch.setattr(lms_sync, "get_lms_config", lambda: {})
    monkeypatch.setattr(lms_sync, "credit_staff_ids", lambda **kwargs: [])
    assert lms_sync.sync_application(case["id"]) == "uncertain"
    assert lms_sync.sync_application(case["id"]) is None
    assert lms_sync.retry_due_syncs() == {"attempted": 0} and len(sent) == 1
    # A human explicitly requeues it after checking. The reference lookup prevents a second POST.
    execute("UPDATE applications SET lms_sync_status='pending' WHERE id=%s", [case["id"]])
    assert lms_sync.sync_application(case["id"]) == "synced" and len(sent) == 1
    assert records.find_application(case["id"])["lmsReference"] == "EXISTING-LMS-LOAN"


@pytest.mark.django_db
def test_stage_generation_is_idempotent_and_resends_only_until_received(monkeypatch, settings, tmp_path):
    from applications import stage_documents as stage
    from db.models import ApplicationDocument
    settings.LOCAL_BLOB_DIR = tmp_path
    settings.STORAGES = {**settings.STORAGES, "los_blobs": {"BACKEND": "core.storage_backends.LocalBlobStorage", "OPTIONS": {"location": str(tmp_path)}}}
    case = application()
    monkeypatch.setattr(stage, "get_workflow_version", lambda _: {"definition": {"states": [{"id": "start", "type": "work", "label": "Consent check", "documents": [{"kind": "custom_fixture", "required": True}]}]}})
    monkeypatch.setattr(stage, "document_kinds", lambda **kwargs: [{"key": "custom_fixture", "label": "Fixture consent", "requiresSignature": True}])
    monkeypatch.setattr(stage, "published", lambda _: {"source": "text", "title": "Fixture consent", "body": "Applicant {{customer_name}} agrees.", "version": 1})
    monkeypatch.setattr(stage, "merge_values_for", lambda _: {"customer_name": "Ada Banda", "reference": case["reference"], "lender_name": "Fixture lender"})
    sent = []
    monkeypatch.setattr(stage, "send_stage_documents_email", lambda *args, **kwargs: sent.append(kwargs))
    first = stage.issue_stage_documents(case["id"], origin="https://fixture.test")
    assert len(first["documents"]) == 1 and len(first["sent"]) == 1
    assert sent[0]["attachments"][0]["content"].startswith(b"%PDF-")
    assert stage.issue_stage_documents(case["id"])["sent"] == []
    assert ApplicationDocument.objects.filter(application_id=case["id"]).count() == 1 and len(sent) == 1
    assert len(stage.issue_stage_documents(case["id"], resend=True)["sent"]) == 1
    document = stage.rows_of(case["id"])[0]
    stage.update_document_meta(document, {"receivedAt": "2026-12-07T10:00:00.000Z"})
    assert stage.issue_stage_documents(case["id"], resend=True)["sent"] == [] and len(sent) == 2
