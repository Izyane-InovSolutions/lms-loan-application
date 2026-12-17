"""Browser error reports and Admin → System health: checks, grouped errors, maintenance."""

from harness import config
from _auth_helpers import actions, audit

UUID_URL = "/admin/applications/0f8fad5b-d9cb-469f-a165-70867728950e"
MASK = ("milliseconds",)  # the database round trip, in ms


def report(api, record=True, **body):
    return api.post("/api/v1/client-errors", json=body, record=record, expect=200)


def test_browser_errors_are_grouped(anon, signed_in):
    assert report(anon, message="TypeError: x is undefined", stack="at f (app.js:1:2)", url=f"https://lender.example{UUID_URL}?tab=2#top").json() == {"ok": True}
    report(anon, message="TypeError: x is undefined", url=f"{config.BASE_URL}{UUID_URL}")
    report(anon)
    report(anon, message="  ", url="", stack="")
    admin = signed_in("admin")
    errors = admin.get("/api/v1/admin/health", expect=200, mask=MASK).json()["errors"]
    grouped = {(e["message"], e["route"]): e["count"] for e in errors}
    assert grouped == {("TypeError: x is undefined", "/admin/applications/:id"): 2, ("Unknown browser error", None): 2}


def test_browser_errors_are_capped_silently(anon, signed_in):
    for _ in range(30):
        report(anon, message="Boom", record=False)
    assert report(anon, message="Boom").json() == {"ok": True}
    errors = signed_in("admin").get("/api/v1/admin/health", expect=200, mask=MASK).json()["errors"]
    assert [e["count"] for e in errors] == [30]


def test_browser_errors_refuse_other_sites(anon):
    r = anon.post("/api/v1/client-errors", json={"message": "x"}, headers={"Origin": "http://evil.example"}, expect=403)
    assert r.json()["code"] == "cross_origin"


def test_health_checks(anon, signed_in):
    assert anon.get("/api/v1/admin/health", expect=401).json()["code"] == "unauthenticated"
    for role in ("sales_manager", "loan_officer", "customer"):
        assert signed_in(role).get("/api/v1/admin/health", expect=403).json()["code"] == "forbidden"
    body = signed_in("admin").get("/api/v1/admin/health", expect=200, mask=MASK).json()
    assert body["checks"]["database"]["ok"] is True and body["checks"]["redis"]["ok"] is True
    assert (body["cron"], body["errors"], body["openErrors"]) == (None, [], 0)


def test_resolve_an_error(anon, signed_in):
    report(anon, message="First")
    report(anon, message="Second")
    admin = signed_in("admin")
    errors = admin.get("/api/v1/admin/health", expect=200, mask=MASK).json()["errors"]
    first = next(e for e in errors if e["message"] == "First")
    assert admin.post(f"/api/v1/admin/health/errors/{first['id']}/resolve", expect=200).json() == {"ok": True}
    body = admin.get("/api/v1/admin/health", expect=200, mask=MASK).json()
    assert [e["message"] for e in body["errors"]] == ["Second"] and body["openErrors"] == 1
    resolved = admin.get("/api/v1/admin/health?resolved=1", expect=200, mask=MASK).json()["errors"]
    assert next(e for e in resolved if e["message"] == "First")["detail"]["resolvedBy"] == "Ada Admin"
    # It comes back if it happens again.
    report(anon, message="First")
    assert admin.get("/api/v1/admin/health", expect=200, mask=MASK).json()["openErrors"] == 2
    # Resolving is not audited, and an unknown number is quietly accepted.
    admin.post("/api/v1/admin/health/errors/999999/resolve", expect=200)
    assert audit(admin, action="system.") == []


def test_resolve_refusals(anon, signed_in):
    assert anon.post("/api/v1/admin/health/errors/1/resolve", expect=401).json()["code"] == "unauthenticated"
    assert signed_in("loan_officer").post("/api/v1/admin/health/errors/1/resolve", expect=403).json()["code"] == "forbidden"
    admin = signed_in("admin")
    for bad in ("abc", "1.5"):
        assert admin.post(f"/api/v1/admin/health/errors/{bad}/resolve", expect=404).json()["code"] == "not_found"


def test_run_maintenance(anon, signed_in):
    assert anon.post("/api/v1/admin/health/run-maintenance", expect=401).json()["code"] == "unauthenticated"
    assert signed_in("legal_officer").post("/api/v1/admin/health/run-maintenance", expect=403).json()["code"] == "forbidden"
    admin = signed_in("admin")
    summary = admin.post("/api/v1/admin/health/run-maintenance", expect=200).json()
    cron = admin.get("/api/v1/admin/health", expect=200, mask=MASK).json()["cron"]
    assert cron == {"at": cron["at"], **summary}
    entries = audit(admin, action="system.maintenance_run")
    assert actions(entries) == ["system.maintenance_run"] and entries[0]["detail"] == summary
