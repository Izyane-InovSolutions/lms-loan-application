"""Shared helpers for the auth-users group: TOTP codes, emailed links, audit reads, server caches."""

import base64
import hashlib
import hmac
import re
import struct
import time
from urllib.parse import unquote

import pytest

from harness import config, db, mail, people
from harness.client import Api, Recorder

# --------------------------------------------------------------------------------------
# Two-step sign-in (RFC 6238: SHA1, 6 digits, 30 s steps, base32 secret without padding)
# --------------------------------------------------------------------------------------


def totp(secret: str, at: float | None = None) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    counter = int((time.time() if at is None else at) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 15
    binary = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(binary % 1_000_000).zfill(6)


def wrong_totp(secret: str) -> str:
    """Six digits that are not valid in any accepted step (now, one before, one after)."""
    now = time.time()
    valid = {totp(secret, now + drift) for drift in (-30, 0, 30)}
    for candidate in ("000000", "111111", "222222", "333333"):
        if candidate not in valid:
            return candidate
    raise AssertionError("unreachable")


def enable_two_factor(api: Api, *, record: bool = False) -> tuple[str, list]:
    """Turns on two-step sign-in for `api`'s user. Returns (secret, recovery codes)."""
    secret = api.post("/api/v1/auth/2fa/setup", record=record, expect=200).json()["secret"]
    codes = api.post("/api/v1/auth/2fa/enable", json={"code": totp(secret)}, record=record, expect=200).json()["recoveryCodes"]
    return secret, codes


# --------------------------------------------------------------------------------------
# Email
# --------------------------------------------------------------------------------------

LINK = re.compile(r"/admin/set-password\?token=([A-Za-z0-9_%\-]+)")


def latest_message(address: str, *, at_least: int = 1) -> dict:
    found = mail.messages_to(address, at_least=at_least)
    assert len(found) >= at_least, f"expected {at_least} email(s) to {address}, got {len(found)}"
    return mail.body(found[0]["ID"])


def password_link_token(address: str, *, at_least: int = 1) -> str:
    """The token from the newest set-password link emailed to `address`."""
    message = latest_message(address, at_least=at_least)
    match = LINK.search(message["Text"])
    assert match, f"no set-password link in the email to {address}"
    return unquote(match.group(1))


def no_mail_to(address: str) -> bool:
    return not mail.messages_to(address, wait=0.5)


# --------------------------------------------------------------------------------------
# Requests whose URL carries a secret
# --------------------------------------------------------------------------------------


def get_with_secret(api: Api, path: str, secret: str, **kwargs):
    """GET whose query string carries a random secret (a password-link token): sent as is,
    recorded with the secret replaced by <token> so the snapshot stays stable."""
    expect = kwargs.pop("expect", None)
    response = api.get(path, record=False, **kwargs)
    if expect is not None:
        assert response.status_code == expect, f"GET {path} → {response.status_code}: {response.text[:300]}"
    api.recorder.add(api.actor, response)
    exchange = api.recorder.exchanges[-1]
    exchange["request"]["path"] = exchange["request"]["path"].replace(secret, "<token>")
    return response


# --------------------------------------------------------------------------------------
# Audit
# --------------------------------------------------------------------------------------


_baseline_audit_max = None


def baseline_audit_max() -> int:
    """The highest audit id in the baseline (the warm-up's sign-in and sign-out)."""
    global _baseline_audit_max
    if _baseline_audit_max is None:
        import pickle

        saved = pickle.loads((config.RUN_DIR / f"baseline-{config.TARGET}.pickle").read_bytes())
        rows = saved.tables.get("audit_log", b"").decode().splitlines()
        _baseline_audit_max = max((int(row.split("	", 1)[0]) for row in rows if row), default=0)
    return _baseline_audit_max


def audit(api: Api, *, record: bool = True, **filters) -> list:
    """GET /api/v1/audit with filters (action, actor, entity, q, from, to, before): the
    entries this test added (the baseline's own are left out of the answer returned)."""
    query = "&".join(f"{key}={value}" for key, value in filters.items())
    path = "/api/v1/audit" + (f"?{query}" if query else "")
    entries = api.get(path, record=record, expect=200).json()["entries"]
    return [entry for entry in entries if entry["id"] > baseline_audit_max()]


def actions(entries: list) -> list:
    return [entry["action"] for entry in entries]


# --------------------------------------------------------------------------------------
# Users made for one test
# --------------------------------------------------------------------------------------


def user_id(email: str) -> str:
    conn = db.connect()
    try:
        return str(conn.execute("SELECT id FROM users WHERE email = %s", (email,)).fetchone()[0])
    finally:
        conn.close()


def make_user(email: str, name: str, role: str, **columns) -> str:
    conn = db.connect()
    try:
        return db.create_user(conn, email=email, name=name, role=role, **columns)
    finally:
        conn.close()


def sign_in_as(recorder, email: str, actor: str, password: str = config.PASSWORD) -> Api:
    api = Api(recorder, actor)
    api.login(email, password)
    return api


def create_role(admin: Api, label: str, permissions: list, scope: str = "own") -> str:
    """A custom role made through the API (not recorded); returns its key."""
    response = admin.post("/api/v1/roles", json={"label": label, "scope": scope, "permissions": permissions}, record=False, expect=200)
    return response.json()["role"]["key"]


def require_two_factor(admin: Api, roles: list) -> None:
    admin.put("/api/v1/settings/security", json={"requireTwoFactorRoles": roles}, record=False, expect=200)


# --------------------------------------------------------------------------------------
# Server caches
# --------------------------------------------------------------------------------------


@pytest.fixture
def restores_server_caches(baseline):
    """For tests that change roles or Settings → Security. The Node server caches both for
    30 s in memory, so after the database goes back to the baseline the next test would
    still see this test's roles. Afterwards: back to the baseline, then one call that clears
    each cache (a reset of a role no test removes, and the security setting re-saved)."""
    yield
    conn, r, saved = baseline
    db.restore(conn, r, saved)
    admin = Api(Recorder(), "cleanup")
    admin.login(people.email("admin"))
    admin.post("/api/v1/roles/legal_officer/reset", record=False, check_contract=False)
    admin.put("/api/v1/settings/security", json={"requireTwoFactorRoles": []}, record=False, check_contract=False)
    db.restore(conn, r, saved)


# --------------------------------------------------------------------------------------
# Customer records (KYC): the stub in stubs/auth_users.py
# --------------------------------------------------------------------------------------

KYC_MAPPING = [
    {"field": "personalInfo.firstName", "path": "first_name"},
    {"field": "personalInfo.middleName", "path": "other_name"},
    {"field": "personalInfo.surname", "path": "surname"},
    {"field": "personalInfo.phone", "path": "mobile_number", "tidy": "phone"},
    {"field": "personalInfo.email", "path": "email", "tidy": "lower"},
    {"field": "personalInfo.gender", "path": "gender", "tidy": "choice"},
    {"field": "personalInfo.maritalStatus", "path": "marital_status", "tidy": "choice"},
    {"field": "personalInfo.birthDate", "path": "dob", "tidy": "date"},
    {"field": "employmentInfo.nationality", "path": "nationality", "tidy": "choice"},
    {"field": "employmentInfo.residentialAddress", "path": "residential_address"},
    {"field": "employmentInfo.employerName", "path": "employer_name", "tidy": "upper"},
    {"field": "employmentInfo.occupation", "path": "employment_type", "tidy": "choice"},
    {"field": "employmentInfo.nextOfKinName", "path": "next_of_kin"},
    {"field": "employmentInfo.nextOfKinPhone", "path": "next_of_kin_contact", "tidy": "phone"},
    {"field": "employmentInfo.nextOfKinRelationship", "path": "next_of_kin_relationship", "tidy": "choice"},
    {"field": "contact.mobile", "path": "mobile_number"},
    {"field": "contact.email", "path": "email"},
]


def kyc_settings(**overrides) -> dict:
    lookup = lambda kind: {"enabled": True, "method": "GET", "path": f"/customers/lookup?id_type={kind}&id_number={{id}}", "body": ""}  # noqa: E731
    settings = {
        "enabled": True,
        "preset": "standard",
        "baseUrl": f"{config.STUB_URL}/kyc",
        "timeoutSeconds": 5,
        "authType": "apiKey",
        "apiKeyHeader": "X-Api-Key",
        "apiKey": "stub-kyc-key",
        "lookups": {"nrc": lookup("nrc"), "passport": lookup("passport"), "tpin": {"enabled": False, "method": "GET", "path": "", "body": ""}},
        "foundPath": "found",
        "foundValue": "true",
        "recordPath": "customer",
        "mappings": {"personal": KYC_MAPPING, "business": []},
        "otherContact": {"policy": "none", "fields": []},
        "limits": {"perIdPerHour": 5, "perIpPerHour": 20},
    }
    settings.update(overrides)
    return settings


def turn_on_kyc(admin: Api, **overrides) -> None:
    """Points the backend at the KYC stub (setup, not recorded)."""
    admin.put("/api/v1/settings/kyc", json=kyc_settings(**overrides), record=False, expect=200)


def wait_for_error_report(count: int = 1, timeout: float = 5.0) -> None:
    """Server errors are logged after the response is sent; wait until they are in, so none
    lands in the next test's database."""
    deadline = time.monotonic() + timeout
    conn = db.connect()
    try:
        while conn.execute("SELECT count(*) FROM error_reports").fetchone()[0] < count:
            assert time.monotonic() < deadline, "the error report never arrived"
            time.sleep(0.1)
    finally:
        conn.close()
