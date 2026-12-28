"""A connection's credentials through a change of LOS_SECRETS_KEY (SECURITY.md §8): read under the previous key while
they are written again under the new one, by a command that changes nothing else and records only counts. A key
that opens none of them is said, a credential can be taken away, and none is kept on a deployment without a key."""
import io

import pytest
from django.core.management import CommandError, call_command

from core.security import secrets
from integrations.models import Connection
from staff.db import fetch_all
from .integration_case import SECRET, desk, ok, provider, refused, text_of  # noqa: F401

FIRST, SECOND = "the key the credentials were entered with", "the key that replaces it"
HEADER = SECRET + "-header"


def rewrite(*options):
    out = io.StringIO()
    call_command("reencrypt_integration_secrets", *options, stdout=out)
    return out.getvalue()


def try_connection(desk, id):
    return ok(desk.maker.send(f"/integrations/connections/{id}/test"))


def rewritten_audits():
    return fetch_all("SELECT detail FROM audit_log WHERE action = 'integrations.connection_credentials_rewritten'")


def entered(desk, settings):
    settings.LOS_SECRETS_KEY, settings.LOS_SECRETS_PREVIOUS_KEYS = FIRST, []
    id = desk.connect(credentials={"token": SECRET, "headers": {"X-Signature": HEADER}})
    return id, Connection.objects.get(id=id)


def test_a_new_key_reads_the_old_credentials_until_they_are_written_again_under_it(desk, settings):  # noqa: F811
    id, before = entered(desk, settings)
    settings.LOS_SECRETS_KEY = SECOND

    # Without the old key nothing opens them, and the connection says so.
    answer = try_connection(desk, id)
    assert (answer["ok"], answer["code"]) == (False, "credentials_unreadable")

    # With it, the connection works as before: the same token and the same header reach the provider.
    settings.LOS_SECRETS_PREVIOUS_KEYS = [FIRST]
    assert try_connection(desk, id)["ok"]
    sent = desk.provider.requests[-1]["headers"]
    assert (sent["authorization"], sent["x-signature"]) == (f"Bearer {SECRET}", HEADER)

    # Counting changes nothing.
    said = rewrite()
    assert "lms: 0 under the current key, 2 under a previous key, 0 no key opens" in said and "Run again with --apply" in said
    assert Connection.objects.get(id=id).secrets == before.secrets and not rewritten_audits()

    said = rewrite("--apply")
    assert "lms: 0 under the current key, 2 written again, 0 no key opens" in said
    after = Connection.objects.get(id=id)
    assert after.secrets["token"] != before.secrets["token"] and after.secrets["headers"]["X-Signature"] != before.secrets["headers"]["X-Signature"]
    assert (secrets.decrypt_secret(after.secrets["token"]), secrets.decrypt_secret(after.secrets["headers"]["X-Signature"])) == (SECRET, HEADER)
    assert secrets.decrypt_with_key(after.secrets["token"], FIRST) is None  # nothing is left under the old key
    # The values are the same, so the connection stays as it was: in service, at the same version, its test still good.
    assert (after.status, after.config_version, after.tested_version) == (before.status, before.config_version, before.tested_version)
    assert [row["detail"] for row in rewritten_audits()] == [{"connection": "lms", "rewritten": 2, "unreadable": 0}]

    # Once more: nothing to do, and the old key can go.
    assert "Every credential is under the current key. LOS_SECRETS_PREVIOUS_KEYS can be emptied." in rewrite("--apply")
    assert len(rewritten_audits()) == 1
    settings.LOS_SECRETS_PREVIOUS_KEYS = []
    assert try_connection(desk, id)["ok"] and desk.provider.requests[-1]["headers"]["authorization"] == f"Bearer {SECRET}"

    shown = [rewrite(), *rewritten_audits(), ok(desk.maker.read(f"/integrations/connections/{id}")), ok(desk.maker.read("/integrations/health"))]
    for words in (SECRET, FIRST, SECOND):
        assert words not in text_of(*shown) and words not in said


def test_credentials_no_key_opens_are_left_to_be_entered_again(desk, settings):  # noqa: F811
    id, before = entered(desk, settings)
    settings.LOS_SECRETS_KEY, settings.LOS_SECRETS_PREVIOUS_KEYS = SECOND, ["a key they were never under"]

    said = rewrite("--apply")
    assert "lms: 0 under the current key, 0 written again, 2 no key opens" in said
    assert "2 credential(s) can’t be opened with LOS_SECRETS_KEY or LOS_SECRETS_PREVIOUS_KEYS: enter them again" in said
    assert Connection.objects.get(id=id).secrets == before.secrets and not rewritten_audits()
    found = ok(desk.maker.send("/integrations/sources/assessment", {"categories": ["interest_rates"], "connectionId": id, "policy": {"maxAgeMinutes": 1440}}))
    credentials = next(entry for entry in found["checks"] if entry["key"] == "credentials")
    assert (credentials["ok"], credentials["detail"]) == (False, "2 can’t be read with this deployment’s LOS_SECRETS_KEY, which has changed since they were entered. Enter them again.")

    # Entered again, they are under the new key.
    ok(desk.maker.send(f"/integrations/connections/{id}/credentials", {"token": SECRET, "headers": {"X-Signature": HEADER}}, method="put"))
    assert "Every credential is under the current key." in rewrite()


def test_a_credential_taken_away_is_gone_and_not_sent(desk, settings):  # noqa: F811
    id, _ = entered(desk, settings)
    ok(desk.maker.send(f"/integrations/connections/{id}/credentials", {"headers": None}, method="put"))
    stored = Connection.objects.get(id=id).secrets
    assert set(stored) == {"token"} and ok(desk.maker.read(f"/integrations/connections/{id}"))["secretHeaders"] == []
    ok(desk.maker.send(f"/integrations/connections/{id}/credentials", {"token": None}, method="put"))
    assert Connection.objects.get(id=id).secrets == {} and ok(desk.maker.read(f"/integrations/connections/{id}"))["credentialsSet"] == []
    asked = len(desk.provider.requests)
    assert refused(desk.maker.send(f"/integrations/connections/{id}/test"), 409, "credentials_missing") == "Give its credentials first: token."
    assert len(desk.provider.requests) == asked  # nothing is sent without them


def test_no_credential_is_kept_on_a_deployment_without_a_key(desk, settings, monkeypatch):  # noqa: F811
    id, before = entered(desk, settings)
    monkeypatch.setattr(secrets, "_is_deployed", lambda: True)
    settings.LOS_SECRETS_KEY, settings.LOS_SECRETS_PREVIOUS_KEYS = "", [FIRST]

    answer = desk.maker.send(f"/integrations/connections/{id}/credentials", {"token": "a new one"}, method="put")
    assert refused(answer, 500, "secrets_key_missing") == "Credentials can’t be kept until this deployment has LOS_SECRETS_KEY. Nothing was saved."
    after = Connection.objects.get(id=id)
    assert (after.secrets, after.config_version, after.status) == (before.secrets, before.config_version, before.status)
    assert not fetch_all("SELECT 1 FROM audit_log WHERE action = 'integrations.connection_credentials_changed' AND at > %s", [before.updated_at])

    # Nor written again under no key: the command stops and leaves them as they are.
    with pytest.raises(CommandError, match="^Set LOS_SECRETS_KEY first: credentials are only ever written under it.$"):
        rewrite("--apply")
    assert Connection.objects.get(id=id).secrets == before.secrets and not rewritten_audits()
