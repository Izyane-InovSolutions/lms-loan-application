"""Settings → Data retention (PUT /settings/retention), on because the parity stack sets
LOS_RETENTION_SETTINGS_ENABLED. Each period is a whole number of days from 1 to 3650, or
null / "" / left out for "keep indefinitely"."""

import pytest

from _settings_helpers import SETTINGS, settings_of

KEY = f"{SETTINGS}/retention"
DEFAULTS = {"declinedDays": 180, "withdrawnDays": 90, "expiredDays": 90, "disbursedDays": None, "auditLogDays": None}


def test_defaults_are_readable(signed_in):
    assert settings_of(signed_in("admin"))["retention"] == DEFAULTS


def test_write_and_read_back(signed_in):
    admin = signed_in("admin")
    body = {"declinedDays": 30, "withdrawnDays": 1, "expiredDays": 3650, "disbursedDays": 365, "auditLogDays": 730}
    saved = admin.put(KEY, json=body, expect=200).json()["retention"]
    assert saved == body
    assert settings_of(admin)["retention"] == body


def test_blank_and_missing_mean_keep_indefinitely(signed_in):
    admin = signed_in("admin")
    saved = admin.put(KEY, json={"declinedDays": None, "withdrawnDays": "", "expiredDays": 10}, expect=200).json()["retention"]
    assert saved == {"declinedDays": None, "withdrawnDays": None, "expiredDays": 10, "disbursedDays": None, "auditLogDays": None}


@pytest.mark.parametrize("value", [0, 3651, -5, 1.5, "ten"])
def test_out_of_range_is_refused(signed_in, value):
    r = signed_in("admin").put(KEY, json={**DEFAULTS, "declinedDays": value}, expect=400)
    assert r.json()["code"] == "invalid_input"


def test_true_is_read_as_one_day(signed_in):
    """Node quirk (kept for now, on the suspected-bug list): the value goes through Number(),
    so `true` is saved as 1 day."""
    saved = signed_in("admin").put(KEY, json={**DEFAULTS, "declinedDays": True}, expect=200).json()["retention"]
    assert saved["declinedDays"] == 1


def test_needs_settings_manage(anon, signed_in):
    assert anon.put(KEY, json=DEFAULTS, expect=401).json()["code"] == "unauthenticated"
    assert signed_in("loan_officer").put(KEY, json=DEFAULTS, expect=403).json()["code"] == "forbidden"


def test_the_change_is_audited(signed_in):
    admin = signed_in("admin")
    admin.put(KEY, json={**DEFAULTS, "declinedDays": 45}, expect=200)
    entries = admin.get("/api/v1/audit?action=settings.updated", expect=200).json()["entries"]
    assert [e["entityId"] for e in entries][:1] == ["retention"]
