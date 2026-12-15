"""The API documentation pages (core/api_docs.py) and demo sign-in (fix #19), over HTTP: what they
answer, where their files come from, and who may see them in each environment.

The environment tests start a fresh Python with that environment's variables, so los/settings.py
itself decides, and request the pages through the whole middleware stack."""
import json
import os
import re
import subprocess
import sys
import uuid
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from django.test import Client, override_settings
from drf_spectacular.validation import validate_schema

from core.api_docs import ASSETS
from core.security import sessions
from staff.db import fetch_one

BACKEND = Path(__file__).resolve().parent.parent
EVERY_ADDRESS = ("/api/docs", "/api/docs?script=", "/api/redoc", "/api/schema", *ASSETS)
METHODS = ("get", "post", "put", "patch", "delete")


def linked(html):
    """Every address a page's tags load."""
    return re.findall(r'<(?:script|link|img|iframe)\b[^>]*?\b(?:src|href)="([^"]*)"', html)


# --- The pages, where they are on (these tests run in development) ---------------------------------


def test_swagger_page():
    r = Client().get("/api/docs")
    html = r.content.decode()
    assert r.status_code == 200 and r["Content-Type"].startswith("text/html")
    assert "<title>Loan Origination System API</title>" in html and '<div id="swagger-ui"></div>' in html
    script = Client().get("/api/docs?script=")
    assert script.status_code == 200 and script["Content-Type"].startswith("application/javascript")
    start = script.content.decode()
    assert 'url: "/api/schema"' in start and "SwaggerUIBundle({" in start
    assert json.loads(re.search(r"swaggerSettings = (\{.*?\});", start, re.S)[1]) == {"deepLinking": True, "validatorUrl": None}


def test_redoc_page():
    r = Client().get("/api/redoc")
    html = r.content.decode()
    assert r.status_code == 200 and r["Content-Type"].startswith("text/html")
    assert "<title>Loan Origination System API</title>" in html and '<redoc spec-url="/api/schema"></redoc>' in html


@pytest.mark.parametrize("page, pinned", [
    ("/api/docs", {"/api/docs/assets/swagger-ui-5.33.1/swagger-ui.css", "/api/docs/assets/swagger-ui-5.33.1/swagger-ui-bundle.js",
                   "/api/docs/assets/swagger-ui-5.33.1/swagger-ui-standalone-preset.js", "/api/docs/assets/swagger-ui-5.33.1/favicon-32x32.png", "/api/docs?script="}),
    ("/api/redoc", {"/api/docs/assets/redoc-2.5.4/bundles/redoc.standalone.js"}),
])
def test_pages_load_only_pinned_files_from_this_site(page, pinned):
    r = Client().get(page)
    html = r.content.decode()
    assert set(linked(html)) == pinned
    assert "//" not in html.replace("<!DOCTYPE html>", ""), "an address on another site"
    for address in pinned:
        assert Client().get(address).status_code == 200, address
    # And the browser is told to refuse anything else: no other site, no inline script, no eval.
    policy = dict(part.strip().split(" ", 1) for part in r["Content-Security-Policy"].split(";"))
    assert policy["default-src"] == "'none'" and policy["script-src"] == "'self'" and policy["connect-src"] == "'self'"
    assert not re.search(r"<script(?![^>]*\bsrc=)", html) and "http" not in r["Content-Security-Policy"]


def test_the_files_are_the_pinned_versions():
    """The versions in the addresses are those of the files served, and of the pinned package."""
    files = {address: Client().get(address) for address in ASSETS}
    assert {r.status_code for r in files.values()} == {200}
    swagger = files["/api/docs/assets/swagger-ui-5.33.1/swagger-ui-bundle.js"]
    assert b'PACKAGE_VERSION:"5.33.1"' in swagger.content and b"SwaggerUIBundle" in swagger.content
    redoc = files["/api/docs/assets/redoc-2.5.4/bundles/redoc.standalone.js"]
    assert b'" ReDoc Version: ","2.5.4"' in redoc.content
    for address, r in files.items():
        kind = {"css": "text/css", ".js": "application/javascript", "png": "image/png"}[address[-3:]]
        assert r["Content-Type"].startswith(kind) and r["X-Content-Type-Options"] == "nosniff", address
        assert r["Cache-Control"] == "private, max-age=31536000, immutable", address
    assert f"drf-spectacular-sidecar=={version('drf-spectacular-sidecar')}" in (BACKEND / "requirements.txt").read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("name", ["", "nope.js", "swagger-ui-5.33.1/swagger-ui-bundle.js.map", "swagger-ui-5.33.1/../../../../__init__.py",
                                  "swagger-ui-5.33.1/%2e%2e/%2e%2e/%2e%2e/%2e%2e/__init__.py", "redoc-9.9.9/bundles/redoc.standalone.js"])
def test_no_other_file_is_served(name):
    r = Client().get(f"/api/docs/assets/{name}")
    assert r.status_code == 404 and r.content == b"Not found"


def test_schema_is_valid_and_describes_every_operation():
    r = Client().get("/api/schema")
    assert r.status_code == 200 and r["Content-Type"].startswith("application/vnd.oai.openapi") and r["Cache-Control"] == "no-store"
    schema = yaml.safe_load(r.content)
    validate_schema(schema)
    served = {(method, path) for path, item in schema["paths"].items() for method in item if method in METHODS}
    contract = yaml.safe_load((BACKEND / "contract" / "openapi.node.yaml").read_text(encoding="utf-8"))
    assert served == {(method, path) for path, item in contract["paths"].items() for method in item if method in METHODS}
    assert len(served) == 169


# --- Who may see them, by environment --------------------------------------------------------------

REQUESTS = """
import json, sys
import django
django.setup()
from django.test import Client
client, out = Client(raise_request_exception=False), []
for method, path, body in json.load(sys.stdin):
    r = getattr(client, method)(path, **({"data": body, "content_type": "application/json"} if method == "post" else {}))
    out.append([r.status_code, r.get("Content-Type"), r.content.decode("utf-8", "replace")[:400], sorted(r.cookies)])
print(json.dumps(out))
"""
LIVE = {"NODE_ENV": "production", "APP_URL": "https://loans.example.com", "LOS_SECRETS_KEY": "unit-test-key-only"}
# What these tests decide; the rest (database, Redis) is inherited from the test run.
DECIDED = ("NODE_ENV", "DJANGO_ENV", "APP_URL", "LOS_SECRETS_KEY", "DJANGO_SECRET_KEY", "LOS_API_DOCS_ENABLED", "LOS_DEMO_ENABLED", "VERCEL")


def answers(environment, requests):
    env = {key: value for key, value in os.environ.items() if key not in DECIDED}
    ran = subprocess.run([sys.executable, "-c", REQUESTS], input=json.dumps(requests), env={**env, "DJANGO_SETTINGS_MODULE": "los.settings", **environment},
                         cwd=BACKEND, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert ran.returncode == 0, ran.stderr[-3000:]
    return json.loads(ran.stdout.splitlines()[-1])


def documentation(environment):
    return dict(zip(EVERY_ADDRESS, answers(environment, [["get", path, None] for path in EVERY_ADDRESS])))


@pytest.mark.parametrize("environment", [
    LIVE,
    {**LIVE, "LOS_API_DOCS_ENABLED": "false"},
    {**LIVE, "LOS_API_DOCS_ENABLED": ""},
    # An environment this code doesn't know is treated like production, not like development.
    {**LIVE, "NODE_ENV": "staging"},
    {**LIVE, "DJANGO_ENV": "production", "NODE_ENV": "development"},
    # Production settings on this machine (the parity stacks): off there too unless asked for.
    {**LIVE, "APP_URL": "http://127.0.0.1:53002"},
], ids=["production", "switched off", "set but empty", "unknown environment", "DJANGO_ENV wins", "production on this machine"])
def test_documentation_does_not_exist_by_default_outside_development(environment):
    for path, answer in documentation(environment).items():
        # Exactly server.js's answer for an address it doesn't have.
        assert answer == [404, None, "Not found", []], path


def test_switched_on_for_a_live_site_it_still_needs_a_sign_in():
    for path, (status, _, text, _) in documentation({**LIVE, "LOS_API_DOCS_ENABLED": "true"}).items():
        assert status == 401 and json.loads(text)["code"] == "unauthenticated", path


@pytest.mark.parametrize("environment", [
    {},
    {"NODE_ENV": "development"},
    {"NODE_ENV": "test"},
    {**LIVE, "APP_URL": "http://127.0.0.1:53002", "LOS_API_DOCS_ENABLED": "true"},
], ids=["nothing set", "development", "test", "production on this machine, switched on"])
def test_open_in_development_and_test(environment):
    assert {path: answer[0] for path, answer in documentation(environment).items()} == dict.fromkeys(EVERY_ADDRESS, 200)


def test_it_can_be_switched_off_in_development():
    assert {answer[0] for answer in documentation({"LOS_API_DOCS_ENABLED": "false"}).values()} == {404}


@pytest.fixture
def signed_in():
    """A browser signed in as a new (password-less) user of that role."""
    def make(role, demo=False):
        user = fetch_one("INSERT INTO users (email, name, role, status, is_demo) VALUES (%s, 'Unit Docs', %s, 'active', %s) RETURNING *",
                         [f"docs-{uuid.uuid4().hex[:10]}@unit.test", role, demo])
        client = Client()
        client.cookies[sessions.SESSION_COOKIE] = sessions.create_session(SimpleNamespace(META={"REMOTE_ADDR": "127.0.0.1"}), user).token
        return client

    return make


@pytest.mark.django_db
@override_settings(LOS_API_DOCS_ENABLED=True, LIVE_SITE=True)
@pytest.mark.parametrize("role, status", [("admin", 200), ("loan_officer", 403), ("customer", 403)])
def test_on_a_live_site_only_an_administrator_sees_it(signed_in, role, status):
    client = signed_in(role)
    for path in EVERY_ADDRESS:
        r = client.get(path)
        assert r.status_code == status, path
        if status == 403:
            assert r.json()["code"] == "forbidden", path


@pytest.mark.django_db
@override_settings(LOS_API_DOCS_ENABLED=False, LIVE_SITE=True)
def test_switched_off_not_even_an_administrator_sees_it(signed_in):
    client = signed_in("admin")
    assert {client.get(path).status_code for path in EVERY_ADDRESS} == {404}


# --- Demo sign-in (fix #19) -------------------------------------------------------------------------

DEMO_REQUESTS = [["post", "/api/v1/auth/demo", '{"role":"admin"}'], ["post", "/api/v1/demo/seed", "{}"], ["post", "/api/v1/demo/clear", "{}"], ["get", "/api/v1/auth/me", None]]


@pytest.mark.fixed("#19")
@pytest.mark.parametrize("environment", [LIVE, {**LIVE, "LOS_DEMO_ENABLED": "true"}, {**LIVE, "NODE_ENV": "staging", "LOS_DEMO_ENABLED": "true"}],
                         ids=["by default", "even when switched on", "unknown environment"])
def test_demo_sign_in_is_refused_on_a_live_site(environment):
    *refused, me = answers(environment, DEMO_REQUESTS)
    for status, _, text, cookies in refused:
        assert status == 403 and json.loads(text)["code"] == "demo_disabled" and cookies == []
    assert me[0] == 200 and json.loads(me[2])["user"] is None and json.loads(me[2])["demoEnabled"] is False


@pytest.mark.fixed("#19")
@pytest.mark.django_db
@override_settings(LIVE_SITE=True)
def test_a_refused_demo_sign_in_creates_nothing(monkeypatch):
    monkeypatch.setenv("LOS_DEMO_ENABLED", "true")
    count = "SELECT (SELECT count(*) FROM users)::int AS users, (SELECT count(*) FROM sessions)::int AS sessions, (SELECT count(*) FROM audit_log)::int AS audit"
    before = fetch_one(count)
    client = Client()
    r = client.post("/api/v1/auth/demo", data='{"role":"admin"}', content_type="application/json")
    assert r.status_code == 403 and r.json() == {"code": "demo_disabled", "message": "Demo access is turned off."}
    assert sessions.SESSION_COOKIE not in client.cookies and fetch_one(count) == before


@pytest.mark.fixed("#19")
@pytest.mark.django_db
@pytest.mark.parametrize("live, demo, status", [(True, True, 401), (True, False, 200), (False, True, 200)],
                         ids=["sample administrator on a live site", "real administrator on a live site", "sample administrator in development"])
def test_a_sample_users_existing_session_does_not_work_on_a_live_site(signed_in, live, demo, status):
    """One that Node made in the shared database, where demo access was on."""
    client = signed_in("admin", demo=demo)
    sessions_left = "SELECT count(*)::int AS n FROM sessions WHERE id = %s"
    session = sessions.hash_token(client.cookies[sessions.SESSION_COOKIE].value)
    with override_settings(LIVE_SITE=live):
        assert client.get("/api/v1/users").status_code == status
        assert (client.get("/api/v1/auth/me").json()["user"] is None) == (status == 401)
    assert fetch_one(sessions_left, [session])["n"] == (status == 200)


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["admin", "loan_officer"])
def test_demo_sign_in_still_works_for_development_and_tests(monkeypatch, role):
    monkeypatch.delenv("LOS_DEMO_ENABLED", raising=False)
    monkeypatch.setenv("NODE_ENV", "development")
    client = Client()
    r = client.post("/api/v1/auth/demo", data=json.dumps({"role": role}), content_type="application/json")
    assert r.status_code == 200 and r.json()["user"]["role"] == role and r.json()["user"]["isDemo"] is True
    me = client.get("/api/v1/auth/me").json()
    assert me["user"]["id"] == r.json()["user"]["id"] and me["demoEnabled"] is True
