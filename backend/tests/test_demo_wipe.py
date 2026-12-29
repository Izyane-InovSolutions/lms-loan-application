"""Sample data (staff/views/demo.py) and Wipe data (staff/views/data_wipe.py), for what the
parity files (test_demo.py, test_data_wipe.py) cannot see:

* the demo generator is Node's: the raw LCG sequence, the sample PDF bytes, stateForStatus,
  and 40 whole cases from Node's real seed handler (run offline on in-memory PGlite) match;
* both endpoints refuse when switched off (demo: 403 before sign-in; wipe: 404 for anyone);
* a password-less (sample) admin confirms a wipe with the phrase alone, a password admin not;
* a failing sample case or wiper rolls back only its own work, and no audit entry is written.
"""
import base64
import datetime as dt
import json
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.db import connection
from django.test import Client, override_settings

from core.security import sessions
from core.security.passwords import hash_password
from staff.db import execute, fetch_all, fetch_one
from staff.views import data_wipe, demo
from workflow.legacy import state_for_status

from tests import golden
from .node_env import offline_env

ROOT = Path(__file__).resolve().parents[2]
MODULE = "test_demo_wipe"
SEED_NOW = 1790000000000
SEED_COUNT = 40
RNG_SEED = 20260927
RNG_DRAWS = 5000


def node(script, *args, payload=None, extra_env=None):
    executable = golden.node_executable()
    environment = {**offline_env(), **(extra_env or {})}
    result = subprocess.run([executable, "--input-type=module", "-e", script, "--", *map(str, args)], cwd=ROOT, input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", timeout=180, env=environment)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# demo.js keeps rng and samplePdf private: evaluate their source text, as written there.
EXTRACT = r"""
import fs from 'node:fs'
const source = fs.readFileSync('api/_handlers/demo.js', 'utf8').split(String.fromCharCode(13)).join('')
const grab = (name) => {
  const head = `const ${name} = `
  const start = source.indexOf(head) + head.length
  return new Function('Buffer', 'return ' + source.slice(start, source.indexOf(String.fromCharCode(10, 125, 10), start) + 2))(Buffer)
}
const rng = grab('rng')
const samplePdf = grab('samplePdf')
"""


def test_rng_sequence_is_nodes_bit_for_bit():
    script = EXTRACT + "let s='';for await(const c of process.stdin)s+=c;const {seed,draws}=JSON.parse(s);const r = rng(seed); console.log(JSON.stringify(Array.from({ length: draws }, () => r())))"
    payload = {"seed": RNG_SEED, "draws": RNG_DRAWS}
    assert demo.SEED == RNG_SEED
    found = golden.expectations(MODULE, "rng-sequence", payload, lambda: node(script, payload=payload))
    random = demo.rng(demo.SEED)
    actual = [random() for _ in range(RNG_DRAWS)]
    for source, _, expected in found:
        assert actual == expected, source


def test_sample_pdfs_are_nodes_byte_for_byte():
    kinds = demo.sample_doc_types(demo.document_slots())
    assert kinds[-2:] == ["directorNrc", "directorPassportPhoto"] and len(kinds) == len(set(kinds))
    script = EXTRACT + "let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map((k) => samplePdf(k).toString('base64'))))"
    found = golden.expectations(MODULE, "sample-pdfs", kinds, lambda: node(script, payload=kinds))
    actual = [base64.b64encode(demo.sample_pdf(kind)).decode() for kind in kinds]
    for source, _, expected in found:
        assert actual == expected, source


def test_document_slots_and_consent_versions_are_nodes():
    script = (
        "import { DOCUMENT_SLOTS } from './src/config/applications.js'; import { CONSENT_NOTICES } from './src/config/consent.js';"
        "console.log(JSON.stringify({ slots: Object.fromEntries(Object.entries(DOCUMENT_SLOTS).map(([k, v]) => [k, v.map(({ slot, label, docType }) => ({ slot, label, docType }))])),"
        " versions: Object.fromEntries(['data_processing', 'crb', 'location'].map((k) => [k, CONSENT_NOTICES[k].version])) }))"
    )
    from applications.customer import vocabulary

    for source, _, expected in golden.expectations(MODULE, "slots-and-consents", None, lambda: node(script)):
        assert demo.document_slots() == {form: expected["slots"][form] for form in ("personal", "business")}, source
        assert {key: vocabulary()["consents"][key]["version"] for key in expected["versions"]} == expected["versions"], source


def test_state_for_status_is_nodes():
    script = r"""
import { APPLICATION_STATUSES } from './src/config/applications.js'
import { analyzeWorkflow, legacyToWorkflow, stateForStatus } from './src/config/workflow.js'
const legacy = legacyToWorkflow({})
const modern = { ...structuredClone(legacy), legacy: false }
const statuses = [...(Array.isArray(APPLICATION_STATUSES) ? APPLICATION_STATUSES : Object.keys(APPLICATION_STATUSES)), 'nonsense']
const out = []
for (const definition of [legacy, modern]) {
  const analysis = analyzeWorkflow(definition)
  for (const status of statuses) for (const loanType of ['personal', 'business'])
    out.push({ definition, analysis, application: { status, loanType, stageProgress: {} }, state: stateForStatus(definition, analysis, { status, loanType, stageProgress: {} }) })
}
console.log(JSON.stringify(out))
"""
    # Node builds the inputs here (definitions, analyses) as well as the answers: both are recorded.
    for source, _, cases in golden.expectations(MODULE, "state-for-status", None, lambda: node(script)):
        assert len(cases) >= 20 and {case["definition"].get("legacy") for case in cases} == {True, False}, source
        for case in cases:
            assert state_for_status(case["definition"], case["analysis"], case["application"]) == case["state"], (source, case["application"])


# Node's own seed handler on in-memory PGlite; only what touches the network or the session
# (requireUser, recordAudit, putBlob) is stubbed, and only for demo.js. Date.now is frozen.
SEED_SCRIPT = r"""
import { register } from 'node:module'
import { pathToFileURL } from 'node:url'
const stub = (code) => 'data:text/javascript,' + encodeURIComponent(code)
const STUBS = {
  '/_lib/rbac.js': stub("export const requireUser = async () => ({ id: null, role: 'admin', permissions: ['settings.manage'] })"),
  '/_lib/audit.js': stub('export const recordAudit = async () => {}'),
  '/_lib/blob.js': stub("export const putBlob = async (pathname) => ({ url: 'blob:' + pathname, pathname })"),
}
const hook = `const STUBS = ${JSON.stringify(STUBS)};
export async function resolve(specifier, context, next) {
  const resolved = await next(specifier, context)
  for (const [suffix, url] of Object.entries(STUBS)) if (resolved.url.endsWith(suffix) && String(context.parentURL).endsWith('/_handlers/demo.js')) return { url, shortCircuit: true }
  return resolved
}`
register('data:text/javascript,' + encodeURIComponent(hook), import.meta.url)
const [NOW, COUNT] = process.argv.slice(-2).map(Number)
Date.now = () => NOW
const { demoRoutes } = await import(pathToFileURL('api/_handlers/demo.js').href)
const { getDb } = await import(pathToFileURL('api/_lib/db/client.js').href)
await demoRoutes[0][2]({ body: { count: COUNT }, headers: {} })
const db = await getDb()
const q = async (text) => (await db.execute(text)).rows
const apps = await q("select a.id, a.loan_type, a.status, a.amount::float8 as amount, a.tenure, a.applicant_name, a.applicant_email, a.data, a.channel, (extract(epoch from a.submitted_at)*1000)::bigint::text as submitted, (extract(epoch from a.decided_at)*1000)::bigint::text as decided, s.email as sourced from applications a left join users s on s.id = a.sourced_by order by a.reference")
for (const app of apps) {
  app.documents = await q(`select slot, doc_type, ai_analysis from application_documents where application_id = '${app.id}'`)
  app.consents = await q(`select type, granted from consents where application_id = '${app.id}' order by type`)
  app.locations = await q(`select latitude::float8 as latitude, longitude::float8 as longitude, accuracy_meters from locations where application_id = '${app.id}'`)
  delete app.id
}
// Exit only once the write has drained: on Linux a pipe write is asynchronous, and exiting at
// once cuts the output at the 64 KB pipe buffer (the database pool keeps Node alive otherwise).
process.stdout.write(JSON.stringify(apps), () => process.exit(0))
"""


def test_seeded_cases_are_nodes():
    payload = {"now": SEED_NOW, "count": SEED_COUNT}
    for source, _, expected in golden.expectations(MODULE, "seeded-cases", payload, lambda: node(SEED_SCRIPT, SEED_NOW, SEED_COUNT, extra_env={"LOS_DEMO_ENABLED": "true"})):
        check_seeded_cases(expected, source)


def check_seeded_cases(expected, source):
    assert len(expected) == SEED_COUNT, source
    staff = {key: {"id": key, "email": f"demo.{key}@demo.los.local", "name": key, "role": "rm" if key == "rm" else "dsa"} for key in ("dsa", "dsa-2", "rm")}
    random = demo.rng(demo.SEED)
    slots = demo.document_slots()
    for index, want in enumerate(expected):
        case = demo.plan_case(random, index, [staff["dsa"], staff["dsa-2"]], staff["rm"], slots, SEED_NOW)
        capture = demo.plan_capture(random, case["town"])
        got = {
            "loan_type": case["loanType"], "status": case["status"], "amount": float(case["amount"]), "tenure": case["tenure"], "applicant_name": case["name"],
            "applicant_email": case["email"], "data": case["data"], "channel": case["sourcedBy"]["role"] if case["sourcedBy"] else "self",
            "submitted": str(case["submittedMs"]), "decided": str(case["decidedMs"]) if case["decided"] else None,
            "sourced": case["sourcedBy"]["email"] if case["sourcedBy"] else None,
        }
        assert got == {key: want[key] for key in got}, (source, index)
        assert {d["slot"]: (d["docType"], d["aiAnalysis"]) for d in case["documents"]} == {d["slot"]: (d["doc_type"], d["ai_analysis"]) for d in want["documents"]}, (source, index)
        assert sorted([("crb", capture["crb"]), ("data_processing", True), ("location", capture["hasLocation"])]) == [(c["type"], c["granted"]) for c in want["consents"]], (source, index)
        point = capture["point"]
        assert ([{"latitude": point["latitude"], "longitude": point["longitude"], "accuracy_meters": point["accuracyMeters"]}] if point else []) == want["locations"], (source, index)


@pytest.mark.parametrize("raw, count", [(None, 60), ("", 60), (0, 60), ("twelve", 60), (3, 10), (500, 120), (25, 25), ("25", 25), (25.5, 26), (True, 10), ("Infinity", 120), ("-Infinity", 10)])
def test_count_is_nodes_clamp_and_loop(raw, count):
    assert demo.wanted_count(raw) == count


def test_js_round_halves_up_exactly():
    assert [demo.js_round(x) for x in (0.5, 1.5, 2.5, -0.5, -1.5, 0.49999999999999994, 4.4999999)] == [1, 2, 3, 0, -1, 0, 4]


# ---------------------------------------------------------------------------
# Switched off: no data is read and nothing is written
# ---------------------------------------------------------------------------

@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/api/v1/demo/seed", "/api/v1/demo/clear"])
def test_demo_refused_when_demo_access_is_off(monkeypatch, path):
    monkeypatch.setenv("LOS_DEMO_ENABLED", "false")
    before = fetch_one("SELECT count(*)::int AS n FROM applications")["n"]
    r = Client().post(path, data="{}", content_type="application/json")
    assert r.status_code == 403 and r.json()["code"] == "demo_disabled"
    assert fetch_one("SELECT count(*)::int AS n FROM applications")["n"] == before


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["get", "post"])
def test_wipe_is_not_found_when_switched_off(monkeypatch, admin_client, method):
    monkeypatch.setenv("LOS_DATA_WIPE_ENABLED", "false")
    client = admin_client(password=None)
    marker = notification()
    r = client.get("/api/v1/admin/wipe") if method == "get" else client.post("/api/v1/admin/wipe", data=json.dumps({"categories": ["notifications"], "confirm": "WIPE"}), content_type="application/json")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    assert fetch_one("SELECT 1 AS found FROM notifications WHERE id = %s", [marker])


@pytest.mark.django_db
def test_wipe_is_off_in_production_unless_switched_on(monkeypatch, admin_client):
    client = admin_client()
    monkeypatch.delenv("LOS_DATA_WIPE_ENABLED", raising=False)
    with override_settings(IS_PRODUCTION=True, IS_LOCAL=False):
        assert client.get("/api/v1/admin/wipe").status_code == 404
        monkeypatch.setenv("LOS_DATA_WIPE_ENABLED", "true")
        assert client.get("/api/v1/admin/wipe").status_code == 200


# ---------------------------------------------------------------------------
# Confirmation
# ---------------------------------------------------------------------------

def notification():
    marker = str(uuid.uuid4())
    user = fetch_one("SELECT id FROM users LIMIT 1")
    execute("INSERT INTO notifications (id, user_id, type, title) VALUES (%s, %s, 'unit', 'Unit')", [marker, user["id"]])
    return marker


@pytest.fixture
def admin_client(monkeypatch):
    """A signed-in built-in admin; password=None is a sample (password-less, demo) account."""
    monkeypatch.setenv("LOS_DATA_WIPE_ENABLED", "true")

    def make(password="unit-wipe-password-1", role="admin"):
        email = f"wipe-{uuid.uuid4().hex[:10]}@unit.test"
        user = fetch_one(
            "INSERT INTO users (email, name, role, status, is_demo, password_hash, totp_enabled_at) VALUES (%s, 'Unit Admin', %s, 'active', %s, %s, %s) RETURNING *",
            [email, role, password is None, hash_password(password) if password else None, None if password is None else dt.datetime.now(dt.timezone.utc)],
        )
        request = SimpleNamespace(META={"REMOTE_ADDR": "127.0.0.1"})
        made = sessions.create_session(request, user)
        client = Client()
        client.cookies[sessions.SESSION_COOKIE] = made.token
        client.user = user
        return client

    return make


def post_wipe(client, **sent):
    return client.post("/api/v1/admin/wipe", data=json.dumps(sent), content_type="application/json")


@pytest.mark.django_db
def test_passwordless_sample_admin_confirms_with_the_phrase_alone(admin_client):
    client = admin_client(password=None)
    assert client.get("/api/v1/admin/wipe").json()["needsPassword"] is False
    marker = notification()
    r = post_wipe(client, categories=["notifications"], confirm=" WIPE ")
    assert r.status_code == 200, r.content
    assert r.json()["removed"]["notifications"] >= 1
    assert not fetch_one("SELECT 1 AS found FROM notifications WHERE id = %s", [marker])
    entry = fetch_one("SELECT detail FROM audit_log WHERE action = 'data.wiped' AND actor_id = %s", [client.user["id"]])
    assert entry["detail"]["labels"] == ["Notifications"]
    # The phrase is still required.
    assert post_wipe(client, categories=["notifications"], confirm="wipe").json()["code"] == "confirmation_required"


@pytest.mark.django_db
def test_password_admin_must_give_the_password(admin_client):
    client = admin_client()
    assert client.get("/api/v1/admin/wipe").json()["needsPassword"] is True
    marker = notification()
    for sent in ({}, {"password": ""}, {"password": "wrong"}, {"password": None}):
        r = post_wipe(client, categories=["notifications"], confirm="WIPE", **sent)
        assert r.status_code == 400 and r.json()["code"] == "invalid_password"
    assert fetch_one("SELECT 1 AS found FROM notifications WHERE id = %s", [marker])
    assert post_wipe(client, categories=["notifications"], confirm="WIPE", password="unit-wipe-password-1").status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["sales_manager", "loan_officer"])
def test_only_the_builtin_admin_role(admin_client, role):
    client = admin_client(role=role)
    assert client.get("/api/v1/admin/wipe").status_code == 403


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_a_failing_wiper_rolls_back_only_itself_and_writes_no_audit(monkeypatch, admin_client):
    client = admin_client(password=None)
    customer = fetch_one("INSERT INTO users (email, name, role, status) VALUES (%s, 'Unit Customer', 'customer', 'active') RETURNING id", [f"c-{uuid.uuid4().hex[:8]}@unit.test"])
    execute("INSERT INTO audit_log (actor_id, actor_label, action) VALUES (%s, 'Unit Customer', 'unit.customer')", [customer["id"]])
    marker = notification()
    real = data_wipe.fetch_all

    def failing(sql, params=(), **kwargs):
        if sql.startswith("DELETE FROM users"):
            raise RuntimeError("disk full")
        return real(sql, params, **kwargs)

    monkeypatch.setattr(data_wipe, "fetch_all", failing)
    client.raise_request_exception = False
    r = post_wipe(client, categories=["notifications", "customers"], confirm="WIPE")
    assert r.status_code == 500
    # customers runs before notifications: its relabel was rolled back, notifications never ran.
    assert fetch_one("SELECT actor_label FROM audit_log WHERE action = 'unit.customer'")["actor_label"] == "Unit Customer"
    assert fetch_one("SELECT 1 AS found FROM users WHERE id = %s", [customer["id"]])
    assert fetch_one("SELECT 1 AS found FROM notifications WHERE id = %s", [marker])
    assert not fetch_one("SELECT 1 AS found FROM audit_log WHERE action = 'data.wiped' AND actor_id = %s", [client.user["id"]])


@pytest.mark.django_db
def test_a_failing_wiper_keeps_earlier_kinds_wiped(monkeypatch, admin_client):
    client = admin_client(password=None)
    marker = notification()
    real = data_wipe.fetch_all

    def failing(sql, params=(), **kwargs):
        if sql.startswith("DELETE FROM error_reports"):
            raise RuntimeError("disk full")
        return real(sql, params, **kwargs)

    monkeypatch.setattr(data_wipe, "fetch_all", failing)
    client.raise_request_exception = False
    assert post_wipe(client, categories=["errorReports", "notifications"], confirm="WIPE").status_code == 500
    assert not fetch_one("SELECT 1 AS found FROM notifications WHERE id = %s", [marker])


@pytest.mark.django_db
def test_a_failing_sample_case_leaves_no_partial_rows(monkeypatch):
    monkeypatch.setenv("LOS_DEMO_ENABLED", "true")
    monkeypatch.setattr(demo, "require_user", lambda request, **_: {"id": None, "role": "admin"})
    monkeypatch.setattr(demo, "body", lambda request: {"count": 10})
    monkeypatch.setattr(demo, "put_blob", lambda pathname, data, **_: {"url": f"blob:{pathname}", "pathname": pathname})
    calls = []
    real = demo.compute_facts

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("facts failed")
        return real(*args, **kwargs)

    monkeypatch.setattr(demo, "compute_facts", flaky)
    with pytest.raises(RuntimeError):
        demo.seed(object())
    rows = fetch_all("SELECT id FROM applications WHERE data->>'__demo' = 'true'")
    assert len(rows) == 1
    ids = [rows[0]["id"]]
    for table in ("application_documents", "consents", "prescreens", "application_events"):
        orphans = fetch_one(f"SELECT count(*)::int AS n FROM {table} t WHERE NOT EXISTS (SELECT 1 FROM applications a WHERE a.id = t.application_id)")["n"]
        assert orphans == 0, table
        assert fetch_one(f"SELECT count(*)::int AS n FROM {table} WHERE application_id = ANY(%s::uuid[])", [ids])["n"] > 0, table
    assert not fetch_one("SELECT 1 AS found FROM audit_log WHERE action = 'demo.seeded'")
