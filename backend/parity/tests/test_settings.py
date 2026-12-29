"""GET /settings, GET /stages and what every PUT /settings/{key} shares: the refusals, the
unknown keys, the audit entry. Each key's own rules are in test_settings_keys.py."""

import pytest
from harness import config

from _settings_helpers import ALL_KEYS, API, SETTINGS, WRITABLE_KEYS, scrub_stub_urls  # noqa: F401


def test_settings_read_shape(signed_in):
    r = signed_in("admin").get(SETTINGS, expect=200)
    body = r.json()
    assert sorted(body) == ["integrations", "legalPlaceholders", "settings"]
    assert sorted(body["settings"]) == sorted(ALL_KEYS)
    assert r.headers["cache-control"] == "no-store"


def test_settings_read_twice_is_identical(signed_in):
    """Keep-or-fix #3: the defaults GET /settings used to write are in the baseline, so a
    second read gives exactly the first answer (Django creates them up front)."""
    admin = signed_in("admin")
    first = admin.get(SETTINGS, expect=200).json()
    second = admin.get(SETTINGS, expect=200).json()
    assert first == second


def test_settings_refusals(anon, signed_in):
    assert anon.get(SETTINGS, expect=401).json()["code"] == "unauthenticated"
    for role in ("loan_officer", "sales_manager", "dsa", "customer"):
        assert signed_in(role).get(SETTINGS, expect=403).json()["code"] == "forbidden"


def test_stages_for_staff(signed_in):
    for role in ("loan_officer", "dsa", "legal_officer"):
        body = signed_in(role).get(f"{API}/stages", expect=200).json()
        assert sorted(body) == ["requireAcceptance", "stages"]


def test_stages_refusals(anon, signed_in):
    assert anon.get(f"{API}/stages", expect=401).json()["code"] == "unauthenticated"
    assert signed_in("customer").get(f"{API}/stages", expect=403).json()["code"] == "forbidden"


def test_stages_read_twice_is_identical(signed_in):
    admin = signed_in("admin")
    assert admin.get(f"{API}/stages", expect=200).json() == admin.get(f"{API}/stages", expect=200).json()


@pytest.mark.parametrize("key", WRITABLE_KEYS)
def test_put_refusals(anon, signed_in, key):
    """Signed out → 401, a role without settings.manage → 403, another site → 403."""
    assert anon.put(f"{SETTINGS}/{key}", json={}, expect=401).json()["code"] == "unauthenticated"
    assert signed_in("loan_officer").put(f"{SETTINGS}/{key}", json={}, expect=403).json()["code"] == "forbidden"
    r = signed_in("admin").put(f"{SETTINGS}/{key}", json={}, headers={"Origin": "http://evil.example"}, expect=403)
    assert r.json()["code"] == "cross_origin"


@pytest.mark.parametrize("key", ["removedRoles", "nonsense"])
def test_put_unknown_key(signed_in, key):
    """removedRoles has no validator. (retention is writable: the parity stack sets
    LOS_RETENTION_SETTINGS_ENABLED; see test_settings_retention.py.)"""
    r = signed_in("admin").put(f"{SETTINGS}/{key}", json={}, expect=404)
    assert r.json()["code"] == "not_found"


def test_put_unknown_key_checks_auth_first(anon):
    anon.put(f"{SETTINGS}/nonsense", json={}, expect=401)


def test_put_writes_the_audit_entry(signed_in):
    admin = signed_in("admin")
    admin.put(f"{SETTINGS}/prescreen", json={"autoDecline": True}, expect=200)
    entries = admin.get(f"{API}/audit", record=False, expect=200).json()
    rows = entries.get("entries", entries.get("items", entries)) if isinstance(entries, dict) else entries
    updated = [row for row in rows if row.get("action") == "settings.updated" and row.get("entityId") == "prescreen"]
    assert updated, "no settings.updated audit entry"
    assert updated[0]["detail"] == {"before": {"autoDecline": False}, "after": {"autoDecline": True}}


@pytest.mark.fixed("#14")
def test_invalid_json_body(signed_in):
    """server.js answers before the router, with no `code` (gotcha 16), which the shared
    Error schema doesn't allow for: not checked against the contract, and not recorded (the
    recorder reads every JSON request body)."""
    r = signed_in("admin").request(
        "PUT", f"{SETTINGS}/prescreen", data="{not json", headers={"Content-Type": "application/json"},
        expect=400, check_contract=False, record=False,
    )
    assert r.json()["message"] == "Invalid JSON body."
    if config.TARGET == "django":
        assert r.json()["code"] == "invalid_json"
        assert r.headers["cache-control"] == "no-store"
    else:
        assert r.json() == {"message": "Invalid JSON body."}
