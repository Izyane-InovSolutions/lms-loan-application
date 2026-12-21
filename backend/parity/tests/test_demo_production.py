"""Fix #19 over real HTTP: in production Django has no demo access, and a sample user's session
already in the database (one the retired Node backend made, which shared it) is no way in. The stack
runs as production with LOS_DEMO_ENABLED=true (stack.env), the settings Node allowed all of it with.

Nothing is recorded: Node answered differently by design."""

import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import pytest

from harness import config, db, people
from harness.client import Api, Recorder

pytestmark = pytest.mark.skipif(config.DEMO_ACCESS, reason="demo access is on here: Django as a test environment (PARITY_ZRA_UAT=1)")

ROLES = ["admin", "loan_officer", "sales_manager", "rm", "dsa", "legal_officer", "customer"]
DISABLED = "demo_disabled"


@pytest.fixture
def visitor():
    return Api(Recorder(), "visitor")


def stored_session(conn, user_id: str) -> str:
    """A session row as either backend writes it (sha256 hex of the cookie token), and its cookie."""
    token = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    conn.execute("INSERT INTO sessions (id, user_id, expires_at) VALUES (%s, %s, %s)",
                 (hashlib.sha256(token.encode()).hexdigest(), user_id, datetime.now(timezone.utc) + timedelta(hours=12)))
    return f"los_session={token}"


@pytest.mark.parametrize("role", ["admin", "loan_officer", "customer"])
def test_a_demo_session_in_the_database_is_refused(baseline, visitor, role):
    conn = baseline[0]
    user_id = db.create_user(conn, email=f"demo-{role}@parity.test", name=f"Demo {role}", role=role, password=None, is_demo=True)
    cookie = {"Cookie": stored_session(conn, user_id)}
    sessions = "SELECT count(*) FROM sessions s JOIN users u ON u.id = s.user_id WHERE u.is_demo"
    assert conn.execute(sessions).fetchone()[0] == 1

    assert visitor.get("/api/v1/users", headers=cookie, expect=401).json()["code"] == "unauthenticated"
    me = visitor.get("/api/v1/auth/me", headers=cookie, expect=200).json()
    assert me["user"] is None and me["demoEnabled"] is False
    # Signed out for good: the row is gone.
    assert conn.execute(sessions).fetchone()[0] == 0


def test_a_real_session_in_the_database_still_works(baseline, visitor):
    """What the refusal above must not touch: a real user's session row works, wherever it was made."""
    conn = baseline[0]
    user_id = conn.execute("SELECT id FROM users WHERE email = %s", (people.email("admin"),)).fetchone()[0]
    cookie = {"Cookie": stored_session(conn, str(user_id))}
    assert visitor.get("/api/v1/users", headers=cookie, expect=200)
    assert visitor.get("/api/v1/auth/me", headers=cookie, expect=200).json()["user"]["email"] == people.email("admin")


@pytest.mark.parametrize("role", ROLES)
def test_demo_sign_in_is_refused(baseline, visitor, role):
    count = "SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM sessions), (SELECT count(*) FROM audit_log)"
    before = baseline[0].execute(count).fetchone()
    r = visitor.post("/api/v1/auth/demo", json={"role": role}, expect=403)
    assert r.json()["code"] == DISABLED and "set-cookie" not in r.headers
    assert baseline[0].execute(count).fetchone() == before


@pytest.mark.parametrize("who", [None, "admin"])
@pytest.mark.parametrize("action", ["seed", "clear"])
def test_sample_data_is_refused(visitor, who, action):
    if who:
        visitor.login(people.email(who))
    assert visitor.post(f"/api/v1/demo/{action}", json={}, expect=403).json()["code"] == DISABLED


def test_a_sample_user_with_a_password_is_refused(baseline, visitor):
    db.create_user(baseline[0], email="sample-admin@parity.test", name="Sample Admin", role="admin", is_demo=True)
    r = visitor.post("/api/v1/auth/login", json={"email": "sample-admin@parity.test", "password": config.PASSWORD}, expect=403)
    assert r.json()["code"] == DISABLED and "set-cookie" not in r.headers


@pytest.mark.parametrize("path", ["/api/docs", "/api/redoc", "/api/schema", "/api/docs/assets/swagger-ui-5.33.1/swagger-ui-bundle.js",
                                  "/api/docs/assets/redoc-2.5.4/bundles/redoc.standalone.js"])
def test_there_is_no_api_documentation(visitor, path):
    """Production's default, for an administrator too (stack.sh without LOS_API_DOCS_ENABLED)."""
    visitor.login(people.email("admin"))
    assert visitor.get(path, check_contract=False, expect=404).text == "Not found"
