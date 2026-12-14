"""Golden draft summaries plus ticket/KYC lifetime tests against the shared Redis protocol."""
import datetime as dt
import json
from pathlib import Path
import subprocess

from applications import draft_store
from core.json import dumps
from tests import golden
from tests.node_env import offline_env

MODULE = "test_draft_helpers"


def test_draft_summary_matches_node(monkeypatch):
    monkeypatch.setattr(draft_store, "now_ms", lambda: 1796083200000)
    personal = {"personalInfo": {"firstName": " Chipo", "middleName": "", "surname": "Customer ", "email": " CHIPO@example.test ", "phone": "0971234567"}}
    business = {"directorInfo": {"applicantFirstName": "Director", "applicantLastName": "One", "applicantEmail": "d@example.test", "applicantPhone": "0977654321"}, "businessInfo": {"companyName": "Test Business"}}
    samples = [{"id": "00000000-0000-4000-8000-000000000001", "loanType": form, "personalData": personal, "businessData": business,
                "loanData": {"amount": amount, "tenure": tenure}, "currentStep": step, "documents": {"a": {}, "b": {}}, "savedAt": 1796083200123,
                "attribution": {"startedByStaff": True, "channel": "dsa", "sourcedBy": "00000000-0000-4000-8000-000000000002"},
                "contactConsent": {"at": 1796083200000, "version": "draft-2026-10"}}
               for form in ("personal", "business", "unknown") for amount, tenure, step in ((5000, 6, 2), ("5000", "6", 3), (-5, 1.5, -2), (None, None, None), (True, True, .5))]
    script = """
import {summarizeDraft} from './api/_lib/drafts.js';
let input='';for await(const c of process.stdin)input+=c;
console.log(JSON.stringify(JSON.parse(input).map(d=>summarizeDraft(d,'customer@example.test'))));
"""
    def run_node():
        result = subprocess.run([golden.node_executable(), "--input-type=module", "-e", script], cwd=Path(__file__).resolve().parents[2], input=json.dumps(samples),
                                env=offline_env(), capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)
    found = golden.expectations(MODULE, "draft-summary", samples, run_node)
    actual = json.loads(dumps([draft_store.summarize(draft, "customer@example.test") for draft in samples]))
    for source, _, expected in found:
        assert actual == expected, source


def test_tickets_are_spent_once_and_kyc_is_kept_with_draft(monkeypatch):
    from accounts import verification, kyc_lib

    class Store:
        def __init__(self):
            self.data, self.expiry = {}, {}
        def get(self, key):
            return self.data.get(key)
        def set(self, key, value, **options):
            self.data[key] = value
            self.expiry[key] = options["ex"]
        def delete(self, key):
            return self.data.pop(key, None)
    store = Store()
    monkeypatch.setattr(verification, "kv", store)
    monkeypatch.setattr(kyc_lib, "kv", store)
    entry = {"channel": "email", "value": "test@example.test"}
    ticket = verification.issue_ticket(**entry)
    assert store.expiry["verify-ticket:" + ticket] == 1800
    assert verification.redeem_ticket(ticket) == entry
    assert verification.redeem_ticket(ticket) is None
    assert verification.redeem_ticket([ticket]) is None
    reference = "a" * 48
    store.set("kyc-lookup:" + reference, {"found": True, "values": {"personalInfo.firstName": "Chipo"}}, ex=1800)
    assert kyc_lib.attach_to_draft("test-draft", reference, "record") == {"reference": reference, "contact": "record"}
    assert store.expiry["kyc-draft:test-draft"] == 604800
    assert kyc_lib.draft_lookup("test-draft")["values"] == {"personalInfo.firstName": "Chipo"}
    kyc_lib.forget_draft_lookup("test-draft")
    assert kyc_lib.draft_lookup("test-draft") is None
