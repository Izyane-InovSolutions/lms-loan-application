"""Privacy and partner helpers the parity harness can't fully pin down.

* `js_date` (privacy ledger `receivedAt`) against Node's own `new Date(x)` with TZ=Africa/Lusaka.
* `hash_subject` against Node's HMAC with the development seal key.
* The export's `JSON.stringify(value, null, 2)` layout.
* `apply_retention` (the daily maintenance step) deleting only what is due, files included.
"""
import datetime as dt
import json
import subprocess
from pathlib import Path

import pytest

from privacy import views
from tests import golden
from .node_env import offline_env

ROOT = Path(__file__).resolve().parents[2]
MODULE = "test_privacy_partners"

DATE_SAMPLES = [
    "2026-01-15T09:30:00Z", "2020-01-01", "2020-02", "2020", "2026-11-30T08:00:00Z", "2026-11-30T08:00:00",
    "2026-11-30T08:00", "2026-11-30T08:00:00.123456Z", "2026-11-30T08:00:00.1+05:30", "2026-11-30T24:00:00Z",
    "2026-11-30T24:00:01Z", "2026-02-30", "2026-13-01", "yesterday-ish", "", "  2020-01-01  ", "+002020-01-01",
    "-000000-01-01", "2020-01-01T10:00:00z", "2020-01-01 10:00", " 2020-01-01T10:00:00Z", "2020-01-01 10:00:00+02:00", 0, 1, 1700000000123, -5, 1.9, True, 8.64e15, 8.64e15 + 1,
]


def node(script, payload):
    executable = golden.node_executable()
    environment = {**offline_env(), "TZ": "Africa/Lusaka"}
    result = subprocess.run([executable, "--input-type=module", "-e", script], cwd=ROOT, input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", timeout=30, env=environment)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_js_date_matches_node_for_the_iso_forms():
    script = "let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(v=>{const d=new Date(v);return Number.isNaN(d.getTime())?null:d.toISOString()})));"
    for source, _, expected in golden.expectations(MODULE, "js-date", DATE_SAMPLES, lambda: node(script, DATE_SAMPLES)):
        mismatches = []
        for sample, wanted in zip(DATE_SAMPLES, expected):
            got = views.js_date(sample)
            got = None if got is None else views.dumps(got).strip('"')
            # Outside both forms Django models, so refused, where V8's legacy parser guesses:
            # lower-case `z`, and "-000000-01-01" (read by V8 as 1 January 2001, local time).
            if sample in ("2020-01-01T10:00:00z", "-000000-01-01"):
                wanted = None
            if wanted and wanted[0] in "+-":
                continue  # beyond Python's year 1-9999 range: clamped, checked below
            if got != wanted:
                mismatches.append((sample, got, wanted))
        assert mismatches == [], source
    assert views.js_date(8.64e15).year == 9999 and views.js_date(8.64e15 + 1) is None


def test_hash_subject_matches_node_with_the_development_key(settings):
    settings.LOS_SECRETS_KEY = ""
    emails = ["someone@parity.test", "  Someone@Parity.Test ", "a.b+c@x.zm"]
    script = "import {hashSubject} from './api/_handlers/privacy.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(hashSubject)));"
    found = golden.expectations(MODULE, "hash-subject", emails, lambda: node(script, emails))
    actual = [views.hash_subject(email) for email in emails]
    for source, _, expected in found:
        assert actual == expected, source
        assert expected[0] == expected[1], source


def test_export_layout_is_json_stringify_with_two_spaces():
    tree = {"a": [], "b": {}, "c": [1, 2.5, "x \"y\n"], "d": {"e": None, "f": True}, "10": 0}
    script = "let s='';for await(const c of process.stdin)s+=c;process.stdout.write(JSON.stringify(JSON.stringify(JSON.parse(s),null,2)));"
    found = golden.expectations(MODULE, "export-layout", tree, lambda: node(script, tree))
    actual = views._pretty(views.loads(views.dumps(tree)))
    for source, _, expected in found:
        assert actual == expected, source


@pytest.mark.django_db
def test_apply_retention_deletes_only_what_is_due_and_its_files(monkeypatch):
    from db.models import Application
    from privacy import retention
    from staff.db import execute, fetch_all

    long_ago = dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)
    base = {"loan_type": "personal", "applicant_email": "r@parity.test", "applicant_name": "R", "amount": 1000, "tenure": 6, "total_repayable": 1100, "monthly_instalment": 183.33, "state": "start", "workflow_version": 1, "data": {}}
    old = Application.objects.create(reference="LOS-2020-000001", submission_key="ret-1", status="declined", decided_at=long_ago, **base)
    recent = Application.objects.create(reference="LOS-2020-000002", submission_key="ret-2", status="declined", decided_at=dt.datetime.now(dt.timezone.utc), **base)
    kept = Application.objects.create(reference="LOS-2020-000003", submission_key="ret-3", status="approved", decided_at=long_ago, **base)
    execute("INSERT INTO application_documents (application_id, slot, doc_type, label, pathname, url, filename, content_type, size, source) VALUES (%s,'payslips','payslip','Payslip','applications/x/p.pdf','local://applications/x/p.pdf','p.pdf','application/pdf',1,'applicant'), (%s,'nrcCopy','nrc','NRC','demo/nrc.pdf','local://demo/nrc.pdf','nrc.pdf','application/pdf',1,'applicant')", [old.pk, old.pk])
    deleted = []
    monkeypatch.setattr(retention, "delete_blobs", lambda refs: deleted.extend(refs))
    monkeypatch.setattr(retention, "get_setting", lambda key: {"declinedDays": 30, "withdrawnDays": None, "expiredDays": 0, "disbursedDays": None, "auditLogDays": None})
    assert retention.apply_retention() == {"declined": 1}
    remaining = {row["reference"] for row in fetch_all("SELECT reference FROM applications")}
    assert remaining == {recent.reference, kept.reference}
    # Shared demo sample files stay; the case's own file goes.
    assert [ref["pathname"] for ref in deleted] == ["applications/x/p.pdf"]
    assert fetch_all("SELECT detail FROM audit_log WHERE action = 'retention.purged'")[0]["detail"] == {"declined": 1}
    # Nothing due: no audit entry, counts of 0.
    assert retention.apply_retention() == {"declined": 0}
    assert len(fetch_all("SELECT id FROM audit_log WHERE action = 'retention.purged'")) == 1
