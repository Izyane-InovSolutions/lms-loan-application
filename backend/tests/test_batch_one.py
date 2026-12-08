"""Regression and cross-runtime checks for the first ported module group."""
import os
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from configuration.settings_views import branding
from core.contract import contract, contract_operation
from staff.inputs import ilike_pattern
from .node_env import offline_env


def test_offline_node_environment_excludes_service_credentials(monkeypatch):
    for key in ("REDIS_URL", "APP_URL", "BLOB_READ_WRITE_TOKEN", "KV_REST_API_TOKEN", "LOS_SECRETS_KEY"):
        monkeypatch.setenv(key, "test-value-that-must-not-be-inherited")
    environment = offline_env()
    assert environment["DATABASE_URL"] == "" and environment["LOS_PGLITE_DIR"] == "memory://"
    assert not any(key in environment for key in ("REDIS_URL", "APP_URL", "BLOB_READ_WRITE_TOKEN", "KV_REST_API_TOKEN", "LOS_SECRETS_KEY"))


def test_reference_migrator_refuses_non_test_databases_before_connecting():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed for the isolated migration runner")
    repo = Path(__file__).resolve().parents[2]
    environment = {**offline_env(), "DATABASE_URL": "postgres://test:test@127.0.0.1:1/not_a_parity_database"}
    result = subprocess.run([node, str(repo / "backend/parity/migrate-node.mjs")], cwd=repo, env=environment, capture_output=True, text=True, timeout=30)
    assert result.returncode != 0
    assert "requires an explicitly configured local test database" in result.stderr


def test_directory_search_escapes_postgres_wildcards():
    assert ilike_pattern(r"50%_\done") == r"%50\%\_\\done%"


@pytest.mark.fixed("#13")
def test_branding_trims_colour_before_saving():
    assert branding({"colour": " #abcdef "}) == {"colour": "#abcdef"}
    assert branding({"colour": "#ABCDEF"}) == {"colour": "#abcdef"}


@pytest.mark.fixed("#11")
def test_json_upload_is_rejected_without_waiting_for_multipart():
    from django.test import RequestFactory
    from configuration.upload import read_single_upload
    from core.http import HttpError
    request = RequestFactory().post("/api/v1/admin/branding/logo", data={}, content_type="application/json")
    with pytest.raises(HttpError) as caught:
        read_single_upload(request)
    assert (caught.value.status, caught.value.code, caught.value.message) == (400, "bad_upload", "Could not read the uploaded file.")


def test_email_layout_title_overrides_subject(monkeypatch):
    from core import email
    from unittest.mock import Mock
    render = Mock(return_value={"html": "<p>mail</p>", "attachments": []})
    monkeypatch.setattr(email, "render_email", render)
    monkeypatch.setattr(email, "_connection", Mock())
    from django.core import mail
    monkeypatch.setattr(mail, "EmailMultiAlternatives", Mock())
    email.send(to="test@example.test", subject="Subject", text="Text", title="Heading")
    render.assert_called_once_with(title="Heading")


def test_normalizer_canonicalizes_only_the_configured_backend_origin(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "parity"))
    from harness import normalise
    monkeypatch.setattr(normalise.config, "BASE_URL", "http://127.0.0.1:53042")
    normalizer = normalise.Normaliser()
    assert normalizer.text("http://127.0.0.1:53042/path?q=1") == "http://127.0.0.1:53001/path?q=1"
    assert normalizer.text("http://127.0.0.1:53042.other/path") == "http://127.0.0.1:53042.other/path"
    assert normalizer.text("https://outside.example/path") == "https://outside.example/path"


def test_uat_normalizer_keeps_stub_paths_queries_and_response_origins(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "parity"))
    from harness import normalise
    monkeypatch.setattr(normalise.config, "STUB_URL", "http://127.0.0.1:57071")
    monkeypatch.setenv("PARITY_ZRA_UAT", "1")
    normalizer = normalise.Normaliser()
    assert normalizer.text("http://127.0.0.1:57071/zra") == "http://127.0.0.1:57071/zra"
    normalizer.in_request = True
    assert normalizer.text("http://127.0.0.1:57071") == "http://127.0.0.1:57011"
    assert normalizer.text("http://127.0.0.1:57071/zra?x=1") == "http://127.0.0.1:57011/zra?x=1"
    assert normalizer.text("http://127.0.0.1:57071.other/path") == "http://127.0.0.1:57071.other/path"
    monkeypatch.delenv("PARITY_ZRA_UAT")
    assert normalizer.text("http://127.0.0.1:57071") == "http://127.0.0.1:57071"


def test_standalone_documentation_adds_only_approved_origin_refusal():
    original = contract()["paths"]["/api/otp/request"]["post"]
    assert "403" not in original["responses"]
    django = contract_operation("POST", "/api/otp/request")
    assert django["responses"]["403"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/Error"}
    assert {key: value for key, value in django["responses"].items() if key != "403"} == original["responses"]
    assert "403" not in original["responses"]


def test_configuration_defaults_match_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed for the configuration golden test")
    repo = Path(__file__).resolve().parents[2]
    # The exporter explicitly uses an in-memory PGlite database, never the deployment DB.
    result = subprocess.run([node, str(repo / "backend/configuration/defaults/export.mjs"), "--check"], cwd=repo,
                            env=offline_env(),
                            capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.django_db
@pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="Set DATABASE_URL to isolated test Postgres.")
def test_public_configuration_reads_do_not_create_defaults(client):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from configuration.defaults import ensure_default_rows

    assert ensure_default_rows(connection) == []
    with CaptureQueriesContext(connection) as queries:
        for path in ("/api/v1/branding", "/api/v1/customer-options", "/api/v1/legal/terms", "/api/v1/legal/privacy"):
            assert client.get(path).status_code == 200
    assert queries.captured_queries
    assert all(query["sql"].lstrip().upper().startswith("SELECT") for query in queries.captured_queries)


@pytest.mark.django_db
@pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="Set DATABASE_URL to isolated test Postgres.")
def test_settings_jsonb_roundtrip_preserves_saved_fields(monkeypatch):
    from core import settings_store
    monkeypatch.setattr(settings_store, "invalidate_setting_caches", lambda key: None)
    settings_store.set_setting("branding", {"name": "Saved lender", "phone": "123"})
    settings_store.set_setting("branding", {"website": "example.test"})
    saved = settings_store.get_public_setting("branding")
    assert (saved["name"], saved["phone"], saved["website"]) == ("Saved lender", "123", "example.test")
    settings_store.set_setting("removedRoles", {"keys": ["partner_staff"]})
    assert settings_store.get_public_setting("removedRoles") == {"keys": ["partner_staff"]}


def test_parity_reset_retries_only_deadlocked_database_transactions(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "parity"))
    from harness import db
    from unittest.mock import Mock
    import psycopg

    restore_db = Mock(side_effect=[psycopg.errors.DeadlockDetected(), None])
    redis = Mock()
    blobs = Mock()
    monkeypatch.setattr(db, "_restore_database", restore_db)
    monkeypatch.setattr(db, "_restore_blobs", blobs)
    monkeypatch.setattr(db.time, "sleep", lambda _: None)
    saved = db.Baseline()
    db.restore(object(), redis, saved)
    assert restore_db.call_count == 2
    redis.flushdb.assert_called_once()
    blobs.assert_called_once_with({})

    redis.reset_mock()
    restore_db.reset_mock(side_effect=True)
    restore_db.side_effect = psycopg.errors.OperationalError("unavailable")
    with pytest.raises(psycopg.errors.OperationalError):
        db.restore(object(), redis, saved)
    assert restore_db.call_count == 1
    redis.flushdb.assert_not_called()


def test_parity_fixed_origin_response_is_validated_only_on_django(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "parity"))
    from harness import contract as validation
    import httpx

    request = httpx.Request("POST", validation.config.BASE_URL + "/api/otp/request", json={"email": "test@parity.test"})
    response = httpx.Response(403, request=request, json={"code": "cross_origin", "message": "Refused."})
    try:
        monkeypatch.setattr(validation.config, "TARGET", "django")
        validation._openapi.cache_clear()
        validation.validate(response)
        monkeypatch.setattr(validation.config, "TARGET", "node")
        validation._openapi.cache_clear()
        from openapi_core.templating.responses.exceptions import ResponseNotFound
        with pytest.raises(ResponseNotFound):
            validation.validate(response)
    finally:
        validation._openapi.cache_clear()


def test_workflow_role_permission_gaps_match_node(monkeypatch):
    from staff import roles
    from core.http import HttpError

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed for workflow role golden checks")
    samples = [
        {"role": {"permissions": []}, "state": {"type": "offer", "actions": [{"kind": "approve", "label": "Approve it"}, {"kind": "approve", "label": "Approve again"}]}},
        {"role": {"permissions": ["cases.decide", "offers.record"]}, "state": {"type": "offer", "actions": [{"kind": "approve"}]}},
        {"role": {"permissions": []}, "state": {"type": "final", "actions": [{"kind": "pay_out"}]}},
    ]
    script = "import {missingForState} from './src/config/workflow.js'; let s=''; for await(const c of process.stdin)s+=c; console.log(JSON.stringify(JSON.parse(s).map(x=>missingForState(x.role,x.state))));"
    result = subprocess.run([node, "--input-type=module", "-e", script], cwd=Path(__file__).resolve().parents[2], input=json.dumps(samples), capture_output=True, text=True, encoding="utf-8", timeout=30, env=offline_env())
    assert result.returncode == 0, result.stderr
    assert [roles.missing_for_state(sample["role"], sample["state"]) for sample in samples] == json.loads(result.stdout)

    # This branch is unreachable in the current black-box Node fixture; exercise it
    # directly so a role edit cannot strand a published case.
    state = {"id": "approval", "label": "Approval", "roles": ["desk"], "actions": [{"kind": "approve"}]}
    monkeypatch.setattr(roles, "published_definition", lambda: {"states": [state]})
    with pytest.raises(HttpError) as caught:
        roles.keep_workflow_working({"key": "desk", "label": "Desk", "permissions": []})
    assert caught.value.status == 409 and caught.value.code == "role_in_workflow"
    assert caught.value.message == "Desk works on “Approval” (needs “Approve or decline”) in the workflow. Untick the role there in Policy → Workflow and publish first, or keep the permission."


def test_kyc_settings_validation_matches_node():
    from configuration.kyc_settings import validate
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed for KYC configuration golden checks")
    samples = [
        {},
        {"enabled": True},
        {"enabled": True, "baseUrl": "http://127.0.0.1:57041/kyc", "authType": "apiKey", "apiKey": "test-only", "lookups": {"nrc": {"enabled": True, "path": "/lookup/{id}"}}, "limits": {"perIdPerHour": 1.5}, "timeoutSeconds": 0},
        {"baseUrl": "https://platform.example", "lookups": {"passport": {"enabled": True, "path": "/missing-number"}}},
        {"headers": [{"name": "X-Test", "value": " value "}, {"name": "Bad Header", "value": "bad"}], "mappings": {"personal": [{"field": "personalInfo.firstName", "path": "name", "tidy": "upper"}]}},
        {"limits": {"perIpPerHour": 1001}},
    ]
    script = """
import fs from 'node:fs';
import * as config from './src/config/kyc.js';
import {requestUrl, KycConfigError} from './api/_lib/kyc/client.js';
const source = fs.readFileSync('api/_handlers/settings.js', 'utf8');
const snippet = source.slice(source.indexOf('const lookupLimit ='), source.indexOf('const VALIDATORS ='));
const names = ['AUTH_TYPES','KYC_ID_TYPES','FORM_TARGETS','CONTACT_TARGETS','TIDY_UPS','OTHER_CONTACT_POLICIES','KYC_PRESETS','LOOKUP_LIMIT_RANGE'];
const validate = new Function(...names, 'requestUrl', 'KycConfigError', snippet + ';return validateKyc;')(...names.map(n=>config[n]), requestUrl, KycConfigError);
let input='';for await(const chunk of process.stdin)input+=chunk;
console.log(JSON.stringify(JSON.parse(input).map(x=>{try{return {value:validate(x)}}catch(e){return {error:e.message}}})));
"""
    result = subprocess.run([node, "--input-type=module", "-e", script], cwd=Path(__file__).resolve().parents[2], input=json.dumps(samples), capture_output=True, text=True, encoding="utf-8", timeout=30, env=offline_env())
    assert result.returncode == 0, result.stderr
    actual = []
    for sample in samples:
        try:
            actual.append({"value": validate(sample)})
        except Exception as error:
            actual.append({"error": str(error)})
    assert actual == json.loads(result.stdout)


def test_original_upload_names_match_formidable():
    from configuration.upload import original_filename
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed for upload filename golden checks")
    headers = [f'form-data; name="file"; filename="{name}"' for name in ("logo.png", "dir/logo.png", r"C:\fakepath\logo.png", "a&amp;b.png", "a&#0034;b.png", "a%22b.png")]
    script = "import formidable from 'formidable';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(h=>formidable()._getFileName(h))));"
    result = subprocess.run([node, "--input-type=module", "-e", script], cwd=Path(__file__).resolve().parents[2], input=json.dumps(headers), capture_output=True, text=True, encoding="utf-8", timeout=30, env=offline_env())
    assert result.returncode == 0, result.stderr
    actual = [original_filename(b"--x\r\nContent-Disposition: " + header.encode() + b"\r\n\r\nfile\r\n--x--\r\n", "multipart/form-data; boundary=x") for header in headers]
    assert actual == json.loads(result.stdout)


def multipart_samples():
    part = b'--x\r\nContent-Disposition: form-data; name="label"\r\n\r\nNothing'
    file_part = b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.pdf"\r\nContent-Type: application/pdf\r\n\r\n%PDF-1.4 data'
    return {
        "unterminated": b"--x\r\nnot really multipart",
        "empty": b"",
        "terminated": part + b"\r\n--x--\r\n",
        "closeWithoutCrlf": part + b"\r\n--x--",
        "endsAfterDelimiter": part + b"\r\n--x",
        "endsAfterPartBoundary": part + b"\r\n--x\r\n",
        "endsAfterDelimiterCr": part + b"\r\n--x\r",
        "endsAfterDelimiterHyphen": part + b"\r\n--x-",
        "endsInData": part,
        "endsInsideDelimiter": part + b"\r\n--",
        "trailingJunk": part + b"\r\n--x--\r\njunk",
        "justClose": b"--x--\r\n",
        "justOpen": b"--x\r\n",
        "openCr": b"--x\r",
        "preambleWithCrlf": b"hello\r\n" + part + b"\r\n--x--\r\n",
        "preambleWithoutCrlf": b"hello" + part + b"\r\n--x--\r\n",
        "badStartByte": b"--xZ\r\n",
        "headerWithSpace": b'--x\r\nContent Disposition: form-data\r\n\r\nv\r\n--x--',
        "emptyHeaderName": b"--x\r\n: value\r\n\r\nv\r\n--x--",
        "headerWithoutLf": b"--x\r\nContent-Disposition: form-data; name=\"a\"\rX\r\n\r\nv\r\n--x--",
        "headersEndWithoutLf": b"--x\r\nContent-Disposition: form-data; name=\"a\"\r\n\rX",
        "fieldNameThenCr": b"--x\r\nAbc\r\n\r\nv\r\n--x--",
        "endsInHeaders": b"--x\r\nContent-Disposition: form-data",
        "endsAfterHeaderLine": b'--x\r\nContent-Disposition: form-data; name="a"\r\n',
        "falseDelimiters": part + b"\r\n--xy and \r\n--x more \r\n--x\rZ text\r\n--x--",
        "staleFlagHidesClose": part + b"\r\n--x\rZ\r\n--x--",
        "staleFlagThenPart": part + b"\r\n--x\rZ\r\n--x\r\n" + part[5:] + b"\r\n--x--",
        "twoParts": part + b"\r\n" + file_part + b"\r\n--x--\r\n",
        "hyphenThenLfAfterStaleFlag": part + b"\r\n--x\rZ\r\n--x-\n",
    }


def test_multipart_structure_is_judged_as_formidable_does():
    """Node answers bad_upload for every body formidable's parser cannot read to its end."""
    import base64
    from configuration.upload import formidable_accepts

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed for the formidable comparison")
    samples = multipart_samples()
    script = """
import formidable from 'formidable';import {Readable} from 'node:stream';
let input='';for await(const c of process.stdin)input+=c;const out={};
for(const [name,body] of Object.entries(JSON.parse(input))){const data=Buffer.from(body,'base64');
const req=Readable.from(data.length?[data]:[]);req.headers={'content-type':'multipart/form-data; boundary=x','content-length':String(data.length)};
try{await formidable({maxFiles:1}).parse(req);out[name]=true}catch{out[name]=false}}
console.log(JSON.stringify(out));
"""
    repo = Path(__file__).resolve().parents[2]
    result = subprocess.run([node, "--input-type=module", "-e", script], cwd=repo, env=offline_env(), capture_output=True, text=True, timeout=60,
                            input=json.dumps({name: base64.b64encode(body).decode() for name, body in samples.items()}))
    assert result.returncode == 0, result.stderr
    expected = json.loads(result.stdout)
    assert expected["unterminated"] is False and expected["terminated"] is True
    assert {name: formidable_accepts(body, "x") for name, body in samples.items()} == expected


def test_unreadable_multipart_is_bad_upload():
    from django.test import RequestFactory
    from configuration.upload import read_single_upload
    from core.http import HttpError
    request = RequestFactory().post("/api/v1/applications/x/documents", data=b"--x\r\nnot really multipart",
                                    content_type="multipart/form-data; boundary=x")
    with pytest.raises(HttpError) as caught:
        read_single_upload(request)
    assert (caught.value.status, caught.value.code) == (400, "bad_upload")
