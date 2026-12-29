"""Fix #19 over real HTTP, on the two real backends: in production Django has no demo access, and a
demo session Node made in the database they share is no way in. Both run as production here with
LOS_DEMO_ENABLED=true (node.env), so Node, as it does today, allows all of it.

Nothing is recorded: Node answers differently by design."""

import httpx
import pytest

from harness import config, db, people
from harness.client import Api, Recorder

pytestmark = pytest.mark.skipif(config.DEMO_ACCESS, reason="demo access is on here: Node, or Django as a test environment (PARITY_ZRA_UAT=1)")

ROLES = ["admin", "loan_officer", "sales_manager", "rm", "dsa", "legal_officer", "customer"]
DISABLED = "demo_disabled"


@pytest.fixture
def visitor():
    return Api(Recorder(), "visitor")


def node_demo_cookie(role: str) -> str:
    """The session cookie of a demo sign-in on the Node backend of this slot."""
    r = httpx.post(f"{config.NODE_URL}/api/v1/auth/demo", json={"role": role}, headers={"Origin": config.NODE_URL}, timeout=30)
    assert r.status_code == 200 and r.json()["user"]["isDemo"] is True
    return f"los_session={r.cookies['los_session']}"


@pytest.mark.parametrize("role", ["admin", "loan_officer", "customer"])
def test_a_demo_session_made_by_node_is_refused(baseline, visitor, role):
    cookie = {"Cookie": node_demo_cookie(role)}
    on_node = httpx.get(f"{config.NODE_URL}/api/v1/auth/me", headers=cookie, timeout=30).json()
    assert on_node["demoEnabled"] is True and on_node["user"]["role"] == role
    sessions = "SELECT count(*) FROM sessions s JOIN users u ON u.id = s.user_id WHERE u.is_demo"
    assert baseline[0].execute(sessions).fetchone()[0] == 1

    if role == "admin":
        assert httpx.get(f"{config.NODE_URL}/api/v1/users", headers=cookie, timeout=30).status_code == 200
    assert visitor.get("/api/v1/users", headers=cookie, expect=401).json()["code"] == "unauthenticated"
    me = visitor.get("/api/v1/auth/me", headers=cookie, expect=200).json()
    assert me["user"] is None and me["demoEnabled"] is False
    # Signed out for good, on Node too: the row they share is gone.
    assert baseline[0].execute(sessions).fetchone()[0] == 0
    assert httpx.get(f"{config.NODE_URL}/api/v1/auth/me", headers=cookie, timeout=30).json()["user"] is None


def test_a_real_session_made_by_node_still_works(visitor):
    """What the refusal above must not touch: sessions are shared during the cut-over."""
    r = httpx.post(f"{config.NODE_URL}/api/v1/auth/login", json={"email": people.email("admin"), "password": config.PASSWORD},
                   headers={"Origin": config.NODE_URL}, timeout=30)
    cookie = {"Cookie": f"los_session={r.cookies['los_session']}"}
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
