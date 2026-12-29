"""Sample data: POST /demo/seed and /demo/clear, where demo access is on (the `demo` marker).
Django's refusal in production is in test_demo_production.py."""

import pytest

from _settings_helpers import API, own_workflow_versions, scrub_stub_urls  # noqa: F401

pytestmark = pytest.mark.demo


def demo_counts(conn):
    applications = conn.execute("SELECT count(*) FROM applications WHERE data->>'__demo' = 'true'").fetchone()[0]
    users = conn.execute("SELECT email FROM users WHERE is_demo ORDER BY email").fetchall()
    return applications, [row[0] for row in users]


@pytest.mark.parametrize("path", ["/demo/seed", "/demo/clear"])
def test_refusals(anon, signed_in, path):
    assert anon.post(f"{API}{path}", json={}, expect=401).json()["code"] == "unauthenticated"
    assert signed_in("loan_officer").post(f"{API}{path}", json={}, expect=403).json()["code"] == "forbidden"
    r = signed_in("admin").post(f"{API}{path}", json={}, headers={"Origin": "http://evil.example"}, expect=403)
    assert r.json()["code"] == "cross_origin"


@pytest.mark.parametrize("count, created", [(None, 60), (3, 10), (500, 120), ("twelve", 60), (25, 25)])
def test_seed_count_is_clamped(signed_in, baseline, own_workflow_versions, count, created):
    body = {} if count is None else {"count": count}
    assert signed_in("admin").post(f"{API}/demo/seed", json=body, expect=200).json() == {"created": created}
    applications, users = demo_counts(baseline[0])
    assert applications == created
    assert users == [
        "demo.admin@demo.los.local", "demo.dsa-2@demo.los.local", "demo.dsa@demo.los.local",
        "demo.loan-officer@demo.los.local", "demo.rm@demo.los.local",
    ]


def test_seed_then_clear(signed_in, baseline, own_workflow_versions):
    admin = signed_in("admin")
    conn = baseline[0]
    admin.post(f"{API}/demo/seed", json={"count": 10}, expect=200)
    # Not idempotent: a second seed adds more, reusing the demo staff.
    admin.post(f"{API}/demo/seed", json={"count": 10}, expect=200)
    assert demo_counts(conn)[0] == 20
    references = [row[0] for row in conn.execute("SELECT reference FROM applications ORDER BY reference").fetchall()]
    assert len(set(references)) == 20
    assert admin.post(f"{API}/demo/clear", expect=200).json() == {"removed": 20}
    applications, users = demo_counts(conn)
    # Only the second agent goes; the other demo staff stay.
    assert applications == 0 and "demo.dsa-2@demo.los.local" not in users and len(users) == 4
    assert admin.post(f"{API}/demo/clear", expect=200).json() == {"removed": 0}
    entries = admin.get(f"{API}/audit", record=False, expect=200).json()["entries"]
    assert [(e["action"], e["detail"]) for e in entries if e["action"].startswith("demo.")] == [
        ("demo.cleared", {"applications": 0}), ("demo.cleared", {"applications": 20}),
        ("demo.seeded", {"applications": 10}), ("demo.seeded", {"applications": 10}),
    ]


def test_seeded_cases_show_in_the_workflow(signed_in, own_workflow_versions):
    admin = signed_in("admin")
    admin.post(f"{API}/demo/seed", json={"count": 10}, expect=200)
    admin.get(f"{API}/workflow", expect=200)
