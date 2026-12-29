"""Customer record lookups (KYC) against the stand-in platform in stubs/auth_users.py."""

import pytest

from harness import stubs
from _auth_helpers import actions, audit, turn_on_kyc, wait_for_error_report

FOUND = "111111111"  # → 111111/11/1, a record with a mobile and an email


def test_lookups_are_off_until_set_up(anon, signed_in):
    r = anon.post("/api/v1/kyc/lookup", json={"idType": "nrc", "id": FOUND}, expect=404)
    assert r.json()["code"] == "kyc_off"
    assert signed_in("dsa").post("/api/v1/kyc/lookup/assisted", json={"idType": "nrc", "id": FOUND}, expect=404).json()["code"] == "kyc_off"
    assert stubs.calls("/kyc") == []


@pytest.mark.parametrize("id_type", ["tpin", "driving_licence", None, "toString"])
def test_an_id_type_not_switched_on(anon, signed_in, id_type):
    turn_on_kyc(signed_in("admin"))
    assert anon.post("/api/v1/kyc/lookup", json={"idType": id_type, "id": "1000000001"}, expect=404).json()["code"] == "kyc_off"


def test_public_lookup_finds_a_record(anon, signed_in):
    turn_on_kyc(signed_in("admin"))
    r = anon.post("/api/v1/kyc/lookup", json={"idType": "nrc", "id": " 111111 / 11 / 1 "}, expect=200)
    body = r.json()
    assert body["found"] is True and body["id"] == "111111/11/1"
    assert body["contacts"] == {"mobile": "+260 97…567", "email": "z…@example.com"}
    assert body["otherContactAllowed"] is True
    # What the platform was asked, and how.
    [call] = stubs.calls("/kyc")
    assert (call.method, call.path, call.query) == ("GET", "/kyc/customers/lookup", {"id_type": "nrc", "id_number": "111111/11/1"})
    assert call.headers["x-api-key"] == "stub-kyc-key" and call.headers["accept"] == "application/json"


@pytest.mark.parametrize(
    "id_type, value",
    [("nrc", "999999/99/9"), ("nrc", "222222/22/2"), ("nrc", "333333/33/3"), ("nrc", "444444/44/4"), ("passport", "zn 123456"), ("passport", "AB999999")],
)
def test_public_lookup_answers(anon, signed_in, id_type, value):
    """Not found, found without a contact (treated as not found), the platform failing,
    a non-JSON answer, a passport record, and an unknown passport."""
    turn_on_kyc(signed_in("admin"))
    anon.post("/api/v1/kyc/lookup", json={"idType": id_type, "id": value}, expect=200)


def test_a_failing_platform_is_reported_for_staff(anon, signed_in):
    admin = signed_in("admin")
    turn_on_kyc(admin)
    assert anon.post("/api/v1/kyc/lookup", json={"idType": "nrc", "id": "333333/33/3"}, expect=200).json()["found"] is False
    wait_for_error_report()
    errors = admin.get("/api/v1/admin/health", expect=200, mask=("milliseconds",)).json()["errors"]
    assert [(e["source"], e["message"], e["detail"]) for e in errors] == [("kyc", "The platform answered 500.", {"idType": "nrc", "httpStatus": 500})]


def test_other_contacts_can_be_refused(anon, signed_in):
    turn_on_kyc(signed_in("admin"), otherContact={"policy": "refuse", "fields": []})
    assert anon.post("/api/v1/kyc/lookup", json={"idType": "nrc", "id": FOUND}, expect=200).json()["otherContactAllowed"] is False


@pytest.mark.parametrize("id_type, value", [("nrc", "12345"), ("nrc", ""), ("passport", "x"), ("passport", "TOOLONGPASSPORT123")])
def test_invalid_id(anon, signed_in, id_type, value):
    turn_on_kyc(signed_in("admin"))
    assert anon.post("/api/v1/kyc/lookup", json={"idType": id_type, "id": value}, expect=400).json()["code"] == "invalid_id"
    assert stubs.calls("/kyc") == []


def test_lookups_per_id_are_limited(anon, signed_in):
    turn_on_kyc(signed_in("admin"), limits={"perIdPerHour": 2, "perIpPerHour": 20})
    for _ in range(2):
        anon.post("/api/v1/kyc/lookup", json={"idType": "nrc", "id": FOUND}, expect=200)
    assert anon.post("/api/v1/kyc/lookup", json={"idType": "nrc", "id": FOUND}, expect=429).json()["code"] == "rate_limited"
    # Another ID is fine; invalid ones are not counted.
    anon.post("/api/v1/kyc/lookup", json={"idType": "nrc", "id": "12"}, expect=400)
    anon.post("/api/v1/kyc/lookup", json={"idType": "nrc", "id": "999999/99/9"}, expect=200)
    assert len(stubs.calls("/kyc")) == 3


def test_lookups_per_address_are_limited(anon, signed_in):
    turn_on_kyc(signed_in("admin"), limits={"perIdPerHour": 5, "perIpPerHour": 3})
    for n in range(3):
        anon.post("/api/v1/kyc/lookup", json={"idType": "nrc", "id": f"99999{n}/99/9"}, expect=200)
    assert anon.post("/api/v1/kyc/lookup", json={"idType": "nrc", "id": "999990/99/9"}, expect=429).json()["code"] == "rate_limited"


# --- Assisted lookups (agents) -----------------------------------------------------------


def test_assisted_lookup_returns_the_values(signed_in):
    admin = signed_in("admin")
    turn_on_kyc(admin)
    agent = signed_in("dsa")
    r = agent.post("/api/v1/kyc/lookup/assisted", json={"idType": "nrc", "id": FOUND}, expect=200)
    body = r.json()
    assert (body["found"], body["failed"], body["from"], body["idField"]) == (True, False, "records", "personalInfo.nrc")
    assert body["values"]["personalInfo.firstName"] == "Zawadi"
    # Not on the records, and no earlier application with that ID.
    r = agent.post("/api/v1/kyc/lookup/assisted", json={"idType": "nrc", "id": "999999/99/9"}, expect=200)
    assert (r.json()["found"], r.json()["from"], r.json()["values"]) == (False, None, {})
    agent.post("/api/v1/kyc/lookup/assisted", json={"idType": "nrc", "id": "333333/33/3"}, expect=200)
    entries = audit(admin, action="kyc.looked_up")
    assert actions(entries) == ["kyc.looked_up"] * 3
    assert [entry["entityId"] for entry in entries] == ["nrc:33/3", "nrc:99/9", "nrc:11/1"]
    wait_for_error_report()


def test_assisted_lookup_refusals(anon, signed_in):
    turn_on_kyc(signed_in("admin"))
    assert anon.post("/api/v1/kyc/lookup/assisted", json={"idType": "nrc", "id": FOUND}, expect=401).json()["code"] == "unauthenticated"
    for role in ("loan_officer", "admin", "customer"):
        assert signed_in(role).post("/api/v1/kyc/lookup/assisted", json={"idType": "nrc", "id": FOUND}, expect=403).json()["code"] == "forbidden"
    agent = signed_in("rm")
    assert agent.post("/api/v1/kyc/lookup/assisted", json={"idType": "nrc", "id": "1"}, expect=400).json()["code"] == "invalid_id"
    assert agent.post("/api/v1/kyc/lookup/assisted", json={"idType": "tpin", "id": "1000000001"}, expect=404).json()["code"] == "kyc_off"
