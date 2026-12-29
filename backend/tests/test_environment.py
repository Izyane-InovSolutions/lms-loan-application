"""Which environment Django runs in (los/settings.py), and what each one opens: the API documentation,
demo access (fix #19) and the other development conveniences.

An environment is a process's variables, so most of these tests start a fresh Python with them and
make requests through the whole middleware stack, or check that it never starts at all."""
import json
import os
import socket
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.test import Client, override_settings

from applications.crb_provider import CrbError, test_identity as crb_test_identity
from core.api_docs import ASSETS
from core.security import sessions
from core.security.passwords import hash_password
from staff.db import fetch_one

BACKEND = Path(__file__).resolve().parent.parent
DOCUMENTATION = ("/api/docs", "/api/docs?script=", "/api/redoc", "/api/schema", *ASSETS)
SITE = {"APP_URL": "https://loans.example.com", "LOS_SECRETS_KEY": "unit-test-key-only"}
HERE = {**SITE, "APP_URL": "http://localhost:3001"}
EVERYTHING_ON = {"LOS_DEMO_ENABLED": "true", "LOS_API_DOCS_ENABLED": "true"}
# What these tests decide; the rest (database, Redis) is inherited from the test run.
DECIDED = ("DJANGO_ENV", "NODE_ENV", "DJANGO_DEBUG", "APP_URL", "LOS_SECRETS_KEY", "DJANGO_SECRET_KEY", "LOS_API_DOCS_ENABLED",
           "LOS_DEMO_ENABLED", "LOS_DATA_WIPE_ENABLED", "LOS_RETENTION_SETTINGS_ENABLED", "VERCEL")


def python(*arguments, environment, **options):
    env = {key: value for key, value in os.environ.items() if key not in DECIDED}
    return subprocess.run([sys.executable, *arguments], env={**env, "DJANGO_SETTINGS_MODULE": "los.settings", **environment},
                          cwd=BACKEND, capture_output=True, text=True, encoding="utf-8", timeout=120, **options)


# --- Django starts only in an environment it was told -----------------------------------------------

UNNAMED = {
    "nothing set": {},
    "set but empty": {"DJANGO_ENV": "", "NODE_ENV": ""},
    "unknown": {"NODE_ENV": "staging"},
    "abbreviated": {"NODE_ENV": "prod"},
    "wrong case": {"NODE_ENV": "Production"},
    "trailing space": {"DJANGO_ENV": "production "},
    "one unknown": {"DJANGO_ENV": "live", "NODE_ENV": "production"},
    "contradictory": {"DJANGO_ENV": "production", "NODE_ENV": "development"},
    "contradictory the other way": {"DJANGO_ENV": "test", "NODE_ENV": "production"},
}


@pytest.mark.parametrize("environment", UNNAMED.values(), ids=UNNAMED)
def test_django_does_not_start_in_an_environment_it_was_not_told(environment):
    ran = python("-c", "import los.wsgi", environment={**SITE, **EVERYTHING_ON, **environment})
    assert ran.returncode != 0 and "ImproperlyConfigured: Name this server's environment" in ran.stderr
    # The message says what it found, so the mistake can be seen.
    for name, value in environment.items():
        assert not value or f'{name}="{value}"' in ran.stderr
    assert any(environment.values()) or "neither DJANGO_ENV nor NODE_ENV is set" in ran.stderr


def test_the_server_never_listens_without_an_environment():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    ran = python("-m", "waitress", f"--listen=127.0.0.1:{port}", "los.wsgi:application", environment=EVERYTHING_ON)
    assert ran.returncode != 0 and "Name this server's environment" in ran.stderr + ran.stdout
    with socket.socket() as client:
        assert client.connect_ex(("127.0.0.1", port)) != 0


@pytest.mark.parametrize("command", [("manage.py", "migrate", "--plan"), ("-m", "celery", "-A", "los", "worker"), ("-m", "celery", "-A", "los", "beat")],
                         ids=["manage.py", "worker", "beat"])
def test_nothing_else_of_django_runs_without_an_environment(command):
    ran = python(*command, environment={})
    assert ran.returncode != 0 and "Name this server's environment" in ran.stderr + ran.stdout


@pytest.mark.parametrize("missing, message", [
    ({"APP_URL": ""}, "Set APP_URL"), ({"LOS_SECRETS_KEY": ""}, "Set DJANGO_SECRET_KEY"), ({"DJANGO_DEBUG": "true"}, "Remove DJANGO_DEBUG"),
], ids=["no address", "no key", "debug pages"])
def test_production_does_not_start_unsafely(missing, message):
    ran = python("-c", "import los.wsgi", environment={"NODE_ENV": "production", **SITE, **missing})
    assert ran.returncode != 0 and message in ran.stderr


# --- What each environment opens, over HTTP -----------------------------------------------------------

REQUESTS = """
import json, os, sys
import django
django.setup()
from django.test import Client
out = []
for method, path, body, variables in json.load(sys.stdin):
    for name, value in variables.items():
        os.environ.pop(name, None) if value is None else os.environ.__setitem__(name, value)
    r = getattr(Client(raise_request_exception=False), method)(path, **({"data": body, "content_type": "application/json"} if method == "post" else {}))
    out.append([r.status_code, r.get("Content-Type"), r.content.decode("utf-8", "replace")[:400], sorted(r.cookies)])
print(json.dumps(out))
"""


def answers(environment, requests):
    ran = python("-c", REQUESTS, environment=environment, input=json.dumps(requests))
    assert ran.returncode == 0, ran.stderr[-3000:]
    return json.loads(ran.stdout.splitlines()[-1])


def documentation(environment):
    return dict(zip(DOCUMENTATION, answers(environment, [["get", path, None, {}] for path in DOCUMENTATION])))


ROLES = ("admin", "loan_officer", "sales_manager", "rm", "dsa", "customer")
PRODUCTION = {
    "NODE_ENV": {"NODE_ENV": "production", **SITE},
    "DJANGO_ENV": {"DJANGO_ENV": "production", **SITE},
    "both": {"DJANGO_ENV": "production", "NODE_ENV": "production", **SITE},
    # APP_URL left at a local address is a mistake a real server can have: it opens nothing.
    "local address": {"NODE_ENV": "production", **HERE},
}


@pytest.mark.parametrize("environment", PRODUCTION.values(), ids=PRODUCTION)
def test_production_has_no_documentation_by_default(environment):
    for path, answer in documentation(environment).items():
        # Exactly server.js's answer for an address it doesn't have.
        assert answer == [404, None, "Not found", []], path


@pytest.mark.parametrize("environment", PRODUCTION.values(), ids=PRODUCTION)
def test_production_documentation_switched_on_still_needs_a_sign_in(environment):
    for path, (status, _, text, _) in documentation({**environment, **EVERYTHING_ON}).items():
        assert status == 401 and json.loads(text)["code"] == "unauthenticated", path


@pytest.mark.parametrize("value", ["", "false", "maybe"])
def test_only_a_clear_yes_switches_the_documentation_on(value):
    assert {answer[0] for answer in documentation({**PRODUCTION["NODE_ENV"], "LOS_API_DOCS_ENABLED": value}).values()} == {404}


@pytest.mark.fixed("#19")
@pytest.mark.parametrize("environment", PRODUCTION.values(), ids=PRODUCTION)
def test_production_has_no_demo_access_whatever_is_set(environment):
    flags = [{"LOS_DEMO_ENABLED": value} for value in (None, "", "true", "TRUE", "1", "false")]
    requests = [["post", "/api/v1/auth/demo", json.dumps({"role": role}), flag] for flag in flags for role in ROLES]
    requests += [["post", f"/api/v1/demo/{action}", "{}", flag] for flag in flags for action in ("seed", "clear")]
    visits = [["get", "/api/v1/auth/me", None, flag] for flag in flags]
    for (method, *asked), (status, _, text, cookies) in zip(requests + visits, answers(environment, requests + visits)):
        if method == "post":
            assert status == 403 and json.loads(text)["code"] == "demo_disabled" and cookies == [], asked
        else:
            assert status == 200 and json.loads(text) == {"user": None, "demoEnabled": False, "features": {"dataWipe": False, "retentionSettings": False}}, asked


def opened(environment):
    """(documentation, demo access, admin tools): whether each is open to a signed-out visitor.

    An unknown role is refused with 400 only where demo access is on, and creates nothing."""
    *pages, demo, me = answers(environment, [["get", path, None, {}] for path in DOCUMENTATION]
                               + [["post", "/api/v1/auth/demo", "{}", {}], ["get", "/api/v1/auth/me", None, {}]])
    (documentation_status,), me = {page[0] for page in pages}, json.loads(me[2])
    assert (demo[0], me["demoEnabled"]) in ((400, True), (403, False)) and documentation_status in (200, 404)
    return documentation_status == 200, me["demoEnabled"], me["features"]["dataWipe"] and me["features"]["retentionSettings"]


@pytest.mark.parametrize("environment", ["development", "test"])
def test_development_and_test_on_this_machine_are_open(environment):
    assert opened({"DJANGO_ENV": environment}) == (True, True, True)
    assert opened({"NODE_ENV": environment, "APP_URL": "http://localhost:4317"}) == (True, True, True)


@pytest.mark.parametrize("environment", ["development", "test"])
def test_each_can_be_switched_off(environment):
    off = {"LOS_DEMO_ENABLED": "false", "LOS_API_DOCS_ENABLED": "false", "LOS_DATA_WIPE_ENABLED": "false", "LOS_RETENTION_SETTINGS_ENABLED": "false"}
    assert opened({"DJANGO_ENV": environment, **off}) == (False, False, False)


@pytest.mark.parametrize("environment", ["development", "test"])
def test_at_another_address_they_have_to_be_asked_for(environment):
    """A server named development or test by mistake opens nothing on its own."""
    assert opened({"DJANGO_ENV": environment, **SITE}) == (False, False, False)
    assert opened({"DJANGO_ENV": environment, **SITE, "APP_URL": "loans.example.com"}) == (False, False, False)
    assert opened({"DJANGO_ENV": environment, **SITE, **EVERYTHING_ON}) == (True, True, False)


# --- Who gets in, in production -------------------------------------------------------------------------

in_production = override_settings(IS_PRODUCTION=True, IS_LOCAL=False)
PASSWORD = "unit-environment-password"


@pytest.fixture
def person():
    """A new user, and a browser signed in as them by a session made outside this request (as Node's
    are: the same table, token and hash)."""
    def make(role, demo=False, password=None):
        user = fetch_one("INSERT INTO users (email, name, role, status, is_demo, password_hash) VALUES (%s, 'Unit Environment', %s, 'active', %s, %s) RETURNING *",
                         [f"environment-{uuid.uuid4().hex[:10]}@unit.test", role, demo, hash_password(password) if password else None])
        client = Client()
        client.cookies[sessions.SESSION_COOKIE] = sessions.create_session(SimpleNamespace(META={"REMOTE_ADDR": "127.0.0.1"}), user).token
        client.user = user
        return client

    return make


def sessions_of(user):
    return fetch_one("SELECT count(*)::int AS n FROM sessions WHERE user_id = %s", [user["id"]])["n"]


@pytest.mark.django_db
@in_production
@override_settings(LOS_API_DOCS_ENABLED=True)
@pytest.mark.parametrize("role, demo, status", [("admin", False, 200), ("loan_officer", False, 403), ("customer", False, 403), ("admin", True, 401)],
                         ids=["administrator", "staff", "customer", "sample administrator"])
def test_only_an_administrator_sees_production_documentation(person, role, demo, status):
    client = person(role, demo=demo)
    for path in DOCUMENTATION:
        r = client.get(path)
        assert r.status_code == status, path
        if status != 200:
            assert r.json()["code"] == {403: "forbidden", 401: "unauthenticated"}[status], path


@pytest.mark.django_db
@in_production
@override_settings(LOS_API_DOCS_ENABLED=False)
def test_switched_off_not_even_an_administrator_sees_it(person):
    client = person("admin")
    assert {client.get(path).status_code for path in DOCUMENTATION} == {404}


@pytest.mark.fixed("#19")
@pytest.mark.django_db
@pytest.mark.parametrize("production, demo, status", [(True, True, 401), (True, False, 200), (False, True, 200)],
                         ids=["sample administrator in production", "real administrator in production", "sample administrator in test"])
def test_a_sample_users_existing_session_does_not_work_in_production(person, production, demo, status):
    """One that Node made in the shared database, where demo access was on."""
    client = person("admin", demo=demo)
    with override_settings(IS_PRODUCTION=production, IS_LOCAL=not production):
        assert client.get("/api/v1/users").status_code == status
        assert (client.get("/api/v1/auth/me").json()["user"] is None) == (status == 401)
    assert sessions_of(client.user) == (status == 200)


@pytest.mark.fixed("#19")
@pytest.mark.django_db
@pytest.mark.parametrize("production, demo, status", [(True, True, 403), (True, False, 200), (False, True, 200)],
                         ids=["sample administrator in production", "real administrator in production", "sample administrator in test"])
def test_a_sample_user_cannot_sign_in_with_a_password_in_production(person, production, demo, status):
    user = person("admin", demo=demo, password=PASSWORD).user
    before = sessions_of(user)
    with override_settings(IS_PRODUCTION=production, IS_LOCAL=not production):
        r = Client().post("/api/v1/auth/login", data=json.dumps({"email": user["email"], "password": PASSWORD}), content_type="application/json")
    assert r.status_code == status and (status == 200 or r.json()["code"] == "demo_disabled")
    assert bool(r.cookies) == (status == 200) and sessions_of(user) == before + (status == 200)


@pytest.mark.fixed("#19")
@pytest.mark.django_db
@in_production
def test_a_refused_demo_sign_in_creates_nothing(monkeypatch):
    monkeypatch.setenv("LOS_DEMO_ENABLED", "true")
    count = "SELECT (SELECT count(*) FROM users)::int AS users, (SELECT count(*) FROM sessions)::int AS sessions, (SELECT count(*) FROM audit_log)::int AS audit"
    before = fetch_one(count)
    r = Client().post("/api/v1/auth/demo", data='{"role":"admin"}', content_type="application/json")
    assert r.status_code == 403 and r.json() == {"code": "demo_disabled", "message": "Demo access is turned off."}
    assert not r.cookies and fetch_one(count) == before


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["admin", "loan_officer"])
def test_demo_sign_in_still_works_for_development_and_tests(monkeypatch, role):
    monkeypatch.delenv("LOS_DEMO_ENABLED", raising=False)
    client = Client()
    r = client.post("/api/v1/auth/demo", data=json.dumps({"role": role}), content_type="application/json")
    assert r.status_code == 200 and r.json()["user"]["role"] == role and r.json()["user"]["isDemo"] is True
    me = client.get("/api/v1/auth/me").json()
    assert me["user"]["id"] == r.json()["user"]["id"] and me["demoEnabled"] is True


def test_the_bureau_test_identity_is_refused_in_production_however_it_is_named(monkeypatch):
    """Node reads NODE_ENV; a Django server named by DJANGO_ENV alone has none."""
    monkeypatch.delenv("NODE_ENV", raising=False)
    config = {"testIdentity": "390791/99/9|Othername|Surname", "source": "settings"}
    assert crb_test_identity(config)["surname"] == "Surname"
    with in_production, pytest.raises(CrbError, match="production deployment"):
        crb_test_identity(config)
