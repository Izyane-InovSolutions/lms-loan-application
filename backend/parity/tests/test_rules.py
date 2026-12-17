"""The credit rules: read, draft, simulate against recent cases, publish, versions, restore, discard."""

import copy

from tests import _workflow_helpers as h


def _tightened(policies):
    """The published policies with the debt-to-income limit lowered from 40% to 10%."""
    changed = copy.deepcopy(policies)
    for policy in changed:
        for rule in policy["rules"]:
            if rule["id"] == "r11":
                rule["value"] = 0.1
                rule["outcome"] = "decline"
                rule["message"] = "The instalment is more than 10% of net pay."
    return changed


def test_reading_the_rules(anon, signed_in):
    r = signed_in("loan_officer").get("/api/v1/rules", expect=200).json()
    assert r["published"]["version"] == 1 and r["draft"] is None
    assert [entry["version"] for entry in r["history"]] == [1]
    assert {"debt_to_income", "net_monthly_pay"} <= {fact["key"] if isinstance(fact, dict) else fact for fact in r["facts"]}
    signed_in("admin").get("/api/v1/rules", expect=200)
    signed_in("loan_officer").get("/api/v1/rules/versions", expect=200)
    signed_in("legal_officer").get("/api/v1/rules", expect=403)
    signed_in("legal_officer").get("/api/v1/rules/versions", expect=403)
    anon.get("/api/v1/rules", expect=401)


def test_draft_simulate_publish_restore(anon, signed_in):
    admin, officer = signed_in("admin"), signed_in("loan_officer")
    # A case with figures, so the simulation has a prescreen to replay.
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    h.to_appraisal(officer, cid)
    officer.post(h.case_path(cid, "/figures"), json={"netPay": 6000}, record=False, expect=200)

    published = admin.get("/api/v1/rules", expect=200).json()["published"]
    policies = _tightened(published["policies"])

    # Only rules.manage writes.
    officer.put("/api/v1/rules/draft", json={"policies": policies}, expect=403)
    officer.post("/api/v1/rules/simulate", json={"policies": policies}, expect=403)
    officer.post("/api/v1/rules/publish", json={}, expect=403)
    officer.post("/api/v1/rules/restore", json={"version": 1}, expect=403)
    officer.delete("/api/v1/rules/draft", expect=403)

    r = admin.post("/api/v1/rules/publish", json={"note": "Nothing yet"}, expect=400).json()
    assert r == {"code": "no_draft", "message": "There is no draft to publish."}
    r = admin.put("/api/v1/rules/draft", json={"policies": "all of them"}, expect=400).json()
    assert r["code"] == "invalid_rules"
    r = admin.post("/api/v1/rules/simulate", json={"policies": [{"id": "x"}]}, expect=400).json()
    assert r["code"] == "invalid_rules"

    r = admin.post("/api/v1/rules/simulate", json={"policies": policies}, expect=200).json()
    assert r["sample"] == 1
    assert r["current"] == {"pass": 0, "refer": 1, "decline": 0}
    assert r["proposed"] == {"pass": 0, "refer": 0, "decline": 1}
    assert r["changedCount"] == 1 and r["changed"][0]["from"] == "refer" and r["changed"][0]["to"] == "decline"
    assert r["firing"]["r11"] == 1

    r = admin.put("/api/v1/rules/draft", json={"policies": policies, "note": "Tighter affordability"}, expect=200).json()
    assert r["draft"]["note"] == "Tighter affordability"
    rules = admin.get("/api/v1/rules", expect=200).json()
    assert rules["draft"]["note"] == "Tighter affordability" and rules["published"]["version"] == 1

    r = admin.post("/api/v1/rules/publish", json={"note": "Tighter affordability"}, expect=200).json()
    assert (r["published"]["version"], r["published"]["status"]) == (2, "published")
    versions = admin.get("/api/v1/rules/versions", expect=200).json()["versions"]
    assert [(v["version"], v["status"]) for v in versions] == [(2, "published"), (1, "archived")]

    # Re-running the rules on the case uses version 2.
    r = officer.post(h.case_path(cid, "/prescreen"), expect=200, mask=h.CASE_MASK).json()
    assert r["prescreen"]["rulesetVersion"] == 2 and r["prescreen"]["outcome"] == "decline"

    r = admin.post("/api/v1/rules/restore", json={"version": "one"}, expect=400).json()
    assert r == {"code": "invalid_version", "message": "Choose a version to restore."}
    r = admin.post("/api/v1/rules/restore", json={"version": 9}, expect=404).json()
    assert r == {"code": "not_found", "message": "That version does not exist."}
    r = admin.post("/api/v1/rules/restore", json={"version": 1}, expect=200).json()
    assert r["draft"]["note"] == "Restored from version 1"
    assert r["draft"]["policies"] == published["policies"]

    assert admin.delete("/api/v1/rules/draft", expect=200).json() == {"ok": True}
    assert admin.get("/api/v1/rules", expect=200).json()["draft"] is None
    # Discarding nothing is fine too.
    admin.delete("/api/v1/rules/draft", expect=200)


def test_a_draft_keeps_its_eligibility_rules_unless_sent(signed_in):
    admin = signed_in("admin")
    published = admin.get("/api/v1/rules", record=False, expect=200).json()["published"]
    r = admin.put("/api/v1/rules/draft", json={"policies": published["policies"]}, expect=200).json()
    assert r["draft"]["eligibility"] == published["eligibility"] and r["draft"]["note"] is None
    r = admin.put("/api/v1/rules/draft", json={"policies": published["policies"], "eligibility": [{"nonsense": True}]}, expect=400).json()
    assert r["code"] == "invalid_rules"
