"""GET /api/v1/products (what applicants can choose) and POST /api/v1/match ("we'll match you")."""

from tests._applications_helpers import bearer, personal_data, put_setting, start_draft, upload_all


def test_products_for_applicants(anon):
    r = anon.get("/api/v1/products", expect=200).json()
    assert [p["id"] for p in r["products"]] == ["personal", "business"]
    assert r["applicantVerification"] == {"required": True, "sms": False}
    assert r["assistedConsentCode"] is True and r["branches"] == [] and r["kyc"] is None


def test_products_follow_the_settings(anon, signed_in):
    admin = signed_in("admin")
    put_setting(admin, "branches", {"list": [{"id": "lusaka", "name": "Lusaka", "town": "Lusaka"}, {"id": "old", "name": "Old", "active": False}]})
    put_setting(admin, "customerOptions", {"assistedConsentCode": False, "verifyAtStart": False})
    crb = admin.get("/api/v1/settings", record=False, check_contract=False, expect=200).json()["settings"]["crb"]
    put_setting(admin, "crb", {**crb, "askConsent": True})
    r = anon.get("/api/v1/products", expect=200).json()
    assert r["branches"] == [{"id": "lusaka", "name": "Lusaka", "town": "Lusaka"}]
    assert r["assistedConsentCode"] is False and r["applicantVerification"]["required"] is False
    assert r["creditCheck"] == {"bureau": True, "askConsent": True}


def test_match_without_a_draft(anon):
    r = anon.post("/api/v1/match", json={"loanType": "personal", "data": personal_data(), "income": "25000", "commitments": "1000"}, expect=200).json()
    assert [p["id"] for p in r["products"]] == ["personal"]
    anon.post("/api/v1/match", json={"loanType": "business", "data": {}}, expect=200)
    anon.post("/api/v1/match", json={"loanType": "personal", "data": "not an object", "income": 300}, expect=200)


def test_match_with_the_drafts_documents(anon):
    token = start_draft(anon)
    upload_all(anon, token)
    anon.post("/api/v1/match", json={"loanType": "personal", "data": personal_data(), "income": "25000"}, headers=bearer(token), expect=200)


def test_match_is_refused(anon):
    r = anon.post("/api/v1/match", json={"loanType": "personal", "data": {}}, headers=bearer("a" * 48), expect=401)
    assert r.json()["code"] == "invalid_token"
    for loan_type in ("mortgage", None):
        r = anon.post("/api/v1/match", json={"loanType": loan_type, "data": {}}, expect=404)
        assert r.json() == {"code": "not_found", "message": "That loan type isn’t offered."}
