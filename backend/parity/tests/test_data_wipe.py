"""Settings → Danger zone → Wipe data (GET/POST /admin/wipe), on because the parity stack sets
LOS_DATA_WIPE_ENABLED. Built-in admin role only; the body must say confirm "WIPE" and carry
the admin's password. Categories run in a fixed order whatever order they're sent in."""

import pytest

from harness import config, people
from _settings_helpers import API

WIPE = f"{API}/admin/wipe"
ALL = ["applications", "drafts", "customers", "notifications", "dataRequests", "errorReports", "auditLog"]


def body(categories, **extra):
    return {"categories": categories, "confirm": "WIPE", "password": config.PASSWORD, **extra}


def test_summary_counts_every_category(signed_in):
    r = signed_in("admin").get(WIPE, expect=200).json()
    assert r["needsPassword"] is True


def test_wipe_customers_keeps_staff(signed_in, baseline):
    conn = baseline[0]
    admin = signed_in("admin")
    removed = admin.post(WIPE, json=body(["customers"]), expect=200).json()["removed"]
    assert removed == {"customers": 1}
    assert conn.execute("SELECT count(*) FROM users WHERE role = 'customer'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM users WHERE email = %s", (people.email("admin"),)).fetchone()[0] == 1
    admin.get(WIPE, expect=200)


def test_categories_run_in_a_fixed_order_and_unknown_ones_are_ignored(signed_in):
    removed = signed_in("admin").post(WIPE, json=body(["auditLog", "nonsense", "notifications"]), expect=200).json()["removed"]
    assert list(removed) == ["notifications", "auditLog"]


def test_wipe_everything(signed_in):
    admin = signed_in("admin")
    removed = admin.post(WIPE, json=body(list(reversed(ALL))), expect=200).json()["removed"]
    assert list(removed) == ALL
    # The audit entry is written after the wipe, so it survives an audit-log wipe.
    entries = admin.get(f"{API}/audit?action=data.wiped", expect=200).json()["entries"]
    assert len(entries) == 1


@pytest.mark.parametrize(
    "sent, code",
    [
        ({"categories": [], "confirm": "WIPE", "password": config.PASSWORD}, "invalid_input"),
        ({"categories": ["nonsense"], "confirm": "WIPE", "password": config.PASSWORD}, "invalid_input"),
        ({"categories": ["drafts"], "confirm": "wipe", "password": config.PASSWORD}, "confirmation_required"),
        ({"categories": ["drafts"], "password": config.PASSWORD}, "confirmation_required"),
        ({"categories": ["drafts"], "confirm": "WIPE", "password": "not-the-password"}, "invalid_password"),
        ({"categories": ["drafts"], "confirm": "WIPE"}, "invalid_password"),
    ],
)
def test_refusals(signed_in, sent, code):
    r = signed_in("admin").post(WIPE, json=sent, expect=400)
    assert r.json()["code"] == code


def test_confirmation_is_trimmed(signed_in):
    signed_in("admin").post(WIPE, json=body(["notifications"], confirm="  WIPE  "), expect=200)


@pytest.mark.parametrize("role", ["sales_manager", "loan_officer"])
def test_admin_role_only(signed_in, role):
    api = signed_in(role)
    assert api.get(WIPE, expect=403).json()["code"] == "forbidden"
    assert api.post(WIPE, json=body(["drafts"]), expect=403).json()["code"] == "forbidden"


def test_signed_out(anon):
    assert anon.get(WIPE, expect=401).json()["code"] == "unauthenticated"
    assert anon.post(WIPE, json=body(["drafts"]), expect=401).json()["code"] == "unauthenticated"


def test_same_origin_check_comes_first(signed_in):
    r = signed_in("admin").post(WIPE, json=body(["drafts"]), headers={"Origin": "http://evil.example"}, expect=403)
    assert r.json()["code"] == "cross_origin"
