"""Secrets in settings (gotchas 1 and 2): read back as "" plus <field>Set; on write, null
clears, "" or a missing field keeps, any other value replaces. Stored as enc:v1:… so the
Django port must keep the ciphertext format (checked on the row itself)."""

import json

import pytest

from _settings_helpers import SECRET_FIELDS, SETTINGS, keep_settings, scrub_stub_urls, settings_of  # noqa: F401

# A valid body for each key that has secrets (its secret fields are added per test).
BODIES = {
    "lmsConnection": {
        "enabled": False,
        "baseUrl": "https://lms.example.test",
        "authMethod": "token",
        "apiKey": "key-1",
        "username": "los-bot",
        "methods": {"login": "/login", "upload": "/upload", "create": "/create", "byEmail": "/by-email"},
        "timeoutSeconds": 60,
    },
    "zra": {"enabled": False, "baseUrl": "https://zra.example.test", "timeoutSeconds": 10},
    "crb": {"provider": "none", "reportReason": 2, "reportSector": 2, "timeoutSeconds": 30},
    "sms": {"provider": "africastalking", "username": "sandbox", "senderId": "PARITY"},
    "kyc": {"enabled": False, "baseUrl": "https://kyc.parity.test", "authType": "oauth"},
    "ai": {"provider": "environment"},
}

# Values each secret field accepts (googleServiceAccount must parse as a service account key).
SERVICE_ACCOUNT = json.dumps({"type": "service_account", "project_id": "parity", "client_email": "bot@parity.iam.gserviceaccount.com", "private_key": "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n"})


def secret(field: str, n: int) -> str:
    return SERVICE_ACCOUNT.replace("bot@", f"bot{n}@") if field == "googleServiceAccount" else f"{field}-value-{n}"


def stored(conn, key) -> dict:
    row = conn.execute("SELECT value FROM settings WHERE key = %s", (key,)).fetchone()
    return row[0] if row else {}


@pytest.mark.parametrize("key", list(SECRET_FIELDS))
def test_secret_lifecycle(signed_in, keep_settings, baseline, key):
    keep_settings(key)
    conn = baseline[0]
    admin = signed_in("admin")
    fields = SECRET_FIELDS[key]
    put = lambda body: admin.put(f"{SETTINGS}/{key}", json={**BODIES[key], **body}, expect=200).json()[key]  # noqa: E731

    # Set: masked on read, encrypted at rest.
    saved = put({field: secret(field, 1) for field in fields})
    for field in fields:
        assert saved[field] == "" and saved[f"{field}Set"] is True
    first = stored(conn, key)
    for field in fields:
        assert first[field].startswith("enc:v1:") and secret(field, 1) not in first[field]
        assert f"{field}Set" not in first
    assert settings_of(admin)[key] == saved

    # "" keeps, a missing field keeps, and <field>Set in the body is ignored.
    put({**{field: "" for field in fields}, **{f"{field}Set": False for field in fields}})
    put({})
    for field in fields:
        assert stored(conn, key)[field] == first[field]

    # A new value replaces (a new ciphertext).
    put({fields[0]: secret(fields[0], 2)})
    assert stored(conn, key)[fields[0]] != first[fields[0]]

    # null clears.
    saved = put({field: None for field in fields})
    for field in fields:
        assert saved[field] == "" and saved[f"{field}Set"] is False
        assert stored(conn, key)[field] is None


def test_plaintext_secret_reads_as_unset(signed_in, baseline):
    """A secret stored without the enc:v1: prefix reads as not set (gotcha 1)."""
    conn = baseline[0]
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('sms', %s::jsonb) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        (json.dumps({"provider": "africastalking", "username": "sandbox", "apiKey": "plain-text-key", "senderId": ""}),),
    )
    saved = settings_of(signed_in("admin"))["sms"]
    assert saved["apiKey"] == "" and saved["apiKeySet"] is False
    signed_in("admin").get(SETTINGS, expect=200)
