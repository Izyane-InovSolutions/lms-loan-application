"""PUT /settings/{key}, one key at a time: a valid write and its read-back, the key's own
write rules (partial, per-id, booleans that default to true but save false), and each
validation error (400 invalid_input with the validator's message).

Secrets are in test_settings_secrets.py; products, loan types and DELETE /settings/products
in test_settings_products.py. retention is only refused here (404): its flag is off on a
deployment (test_settings.py).
"""

import pytest

from harness import config, db, people
from harness.client import Api
from _settings_helpers import cases, API, SETTINGS, keep_settings, own_workflow_versions, scrub_stub_urls, settings_of, first_template_history  # noqa: F401


def write(api, key, body, **kwargs):
    """PUT a setting (recorded), then check GET /settings reads back exactly what PUT returned."""
    saved = api.put(f"{SETTINGS}/{key}", json=body, expect=200, **kwargs).json()
    assert list(saved) == [key]
    assert settings_of(api)[key] == saved[key]
    return saved[key]


def refused(api, key, body, message=None):
    r = api.put(f"{SETTINGS}/{key}", json=body, expect=400)
    assert r.json()["code"] == "invalid_input"
    if message:
        assert message in r.json()["message"]
    return r


# ---------------------------------------------------------------------------
# Simple keys
# ---------------------------------------------------------------------------


def test_prescreen(signed_in):
    admin = signed_in("admin")
    assert write(admin, "prescreen", {"autoDecline": "yes"}) == {"autoDecline": True}
    assert write(admin, "prescreen", {}) == {"autoDecline": False}


def test_notifications_omitted_booleans_save_false(signed_in):
    admin = signed_in("admin")
    assert write(admin, "notifications", {"customerSms": True}) == {"staffEmail": False, "customerSms": True}


def test_customer_options_and_the_public_read(signed_in, anon):
    admin = signed_in("admin")
    saved = write(admin, "customerOptions", {"helpWithFinishing": False, "verifyAtStart": 0, "prefillFromLastLoan": None})
    assert saved == {"helpWithFinishing": False, "verifyAtStart": True, "prefillFromLastLoan": True, "assistedConsentCode": True}
    assert anon.get(f"{API}/customer-options", expect=200).json() == saved


@pytest.mark.fixed("#15", snapshot=True)
def test_workflow(signed_in, own_workflow_versions, recorder):
    admin = signed_in("admin")
    saved = write(admin, "workflow", {"slaDays": "5"})
    assert saved == {"requireSecondApproval": False, "requireLegalReview": True, "requireValuation": True, "slaDays": 5}
    # Still legacy-managed: the change is published as a new workflow version.
    result = admin.get(f"{API}/admin/workflow", expect=200).json()
    assert result["history"][0]["version"] == own_workflow_versions + 1
    if config.TARGET == "django":
        actor = admin.get(f"{API}/auth/me", record=False, expect=200).json()["user"]
        assert result["history"][0]["publishedBy"] == actor["id"]
        # Only this owner-approved value differs. All other fields and exchanges still
        # compare with the unchanged Node snapshot (snapshot=True).
        recorder.exchanges[-1]["body"]["history"][0]["publishedBy"] = None
    else:
        assert result["history"][0]["publishedBy"] is None


@pytest.mark.parametrize("body", [{}, {"slaDays": 0}, {"slaDays": 61}, {"slaDays": 2.5}, {"slaDays": "soon"}])
def test_workflow_invalid(signed_in, body):
    refused(signed_in("admin"), "workflow", body, "The target days must be a whole number from 1 to 60.")


def test_offers(signed_in, own_workflow_versions):
    admin = signed_in("admin")
    saved = write(admin, "offers", {"expiryDays": 30, "requireSignature": False})
    assert saved == {"requireAcceptance": False, "expiryDays": 30, "requireSignature": False}
    assert admin.get(f"{API}/stages", expect=200).json()["requireAcceptance"] is False


@pytest.mark.parametrize("body", [{}, {"expiryDays": 0}, {"expiryDays": 91}])
def test_offers_invalid(signed_in, body):
    refused(signed_in("admin"), "offers", body, "The offer period must be a whole number from 1 to 90.")


def test_lms(signed_in, own_workflow_versions):
    admin = signed_in("admin")
    assert write(admin, "lms", {"syncOn": "submit", "sendPrescreen": 1}) == {"syncOn": "submit", "sendPrescreen": True}
    admin.get(f"{API}/workflow", expect=200)


@pytest.mark.parametrize("body", [{}, {"syncOn": "never"}])
def test_lms_invalid(signed_in, body):
    refused(signed_in("admin"), "lms", body, "Choose when to send applications to the LMS.")


# ---------------------------------------------------------------------------
# Branding (partial: only the fields sent are written)
# ---------------------------------------------------------------------------


def test_branding_partial_write(signed_in, anon):
    admin = signed_in("admin")
    saved = write(admin, "branding", {"name": "  Parity   Lending  ", "colour": "#AA3300", "sidebar": "neutral", "radius": "sharp", "font": "plex"})
    assert saved["name"] == "Parity Lending"
    assert saved["colour"] == "#aa3300"
    # Only the letterhead: the name and theme stay.
    saved = write(admin, "branding", {"address": "Plot 1, Cairo Road", "phone": "+260 97 000 0000", "email": "hello@parity.test", "website": "parity.test"})
    assert saved["name"] == "Parity Lending" and saved["font"] == "plex"
    # Unknown theme choices fall back to the defaults; a logo in the body is ignored.
    saved = write(admin, "branding", {"sidebar": "rainbow", "radius": "blob", "font": "comic", "logo": {"pathname": "x"}})
    assert (saved["sidebar"], saved["radius"], saved["font"], saved["logo"]) == ("brand", "rounded", "inter", None)
    anon.get(f"{API}/branding", expect=200)


@pytest.mark.fixed("#13")
def test_branding_colour_with_spaces(signed_in):
    """Owner-approved fix #13: trim before normalization; keep Node's recorded behavior."""
    expected = "#aa3300" if config.TARGET == "django" else "#1b4f72"
    assert write(signed_in("admin"), "branding", {"colour": " #aa3300 "})["colour"] == expected


@pytest.mark.parametrize(
    "body, message",
    cases([
        ({"name": "A"}, "Give the product a name of at least two characters."),
        ({"name": "   "}, "Give the product a name of at least two characters."),
        ({"email": "not-an-email"}, "The letterhead email address doesn’t look right."),
        ({"colour": "red"}, "Give the accent colour as a hex value, like #1b4f72."),
        ({"colour": "#12345"}, "Give the accent colour as a hex value, like #1b4f72."),
    ]),
)
def test_branding_invalid(signed_in, body, message):
    refused(signed_in("admin"), "branding", body, message)


# ---------------------------------------------------------------------------
# Stages and documents
# ---------------------------------------------------------------------------


def test_stages(signed_in, own_workflow_versions):
    admin = signed_in("admin")
    body = {
        "labels": {"submitted": "Received", "in_review": "  Checking  ", "nonsense": "x"},
        "checklist": [
            {"key": "identity", "label": "Identity verified", "hint": "NRC matches.", "requiredToApprove": True},
            {"label": "Employer called"},
            {"key": "identity", "label": "Second identity check"},
        ],
        "review": [{"label": "Branch review", "roles": ["loan_officer", "nope"], "checks": ["identity", "nope"], "products": ["personal", "business"]}],
        "approval": [{"id": "credit committee", "label": "Credit committee", "products": ["business", "car"]}],
        "closing": [{"label": "Booking", "differentPerson": False}],
    }
    write(admin, "stages", body)
    admin.get(f"{API}/stages", expect=200)
    admin.get(f"{API}/workflow", expect=200)


@pytest.mark.parametrize(
    "body, message",
    cases([
        ({"checklist": [{"label": "x"}]}, "Checklist item 1 needs a name."),
        ({"checklist": [{"label": f"Check {n}"} for n in range(21)]}, "The checklist can have at most 20 items."),
        ({"review": [{"label": "ok"}, {"label": ""}]}, "Stage 2 needs a name."),
        ({"approval": [{"label": f"Stage {n}"} for n in range(11)]}, "Each part of the flow can have at most 10 stages."),
    ]),
)
def test_stages_invalid(signed_in, body, message):
    refused(signed_in("admin"), "stages", body, message)


@pytest.mark.fixed("#16", snapshot=True)
def test_documents(signed_in):
    admin = signed_in("admin")
    body = {
        "kinds": [
            {"label": "Welcome  pack", "description": "What to expect.", "requiresSignature": False, "acceptsOffer": True},
            {"key": "Debit Order!", "label": "Debit order mandate", "requiresSignature": True, "acceptsOffer": True},
        ]
    }
    saved = write(admin, "documents", body)
    assert [kind["key"] for kind in saved["kinds"]] == ["welcome_pack", "debit_order"]
    # A stored kind keeps its key, can be retired, and can't be removed.
    saved = write(admin, "documents", {"kinds": [{**saved["kinds"][0], "retired": True}, saved["kinds"][1]]})
    refused(admin, "documents", {"kinds": [saved["kinds"][1]]}, "“Welcome pack” can’t be deleted once added. Retire it instead.")
    first_template_history(admin, admin.get(f"{API}/admin/templates", expect=200))


@pytest.mark.parametrize(
    "body, message",
    cases([
        ({"kinds": [{"label": "x"}]}, "Give each document a name of at least two characters."),
        ({"kinds": [{"label": "Offer letter"}]}, "There is already a document called “Offer letter”."),
        ({"kinds": [{"label": "Pack"}, {"label": "pack"}]}, "There is already a document called “pack”."),
        (
            {"kinds": [{"label": "One", "requiresSignature": True, "acceptsOffer": True}, {"label": "Two", "requiresSignature": True, "acceptsOffer": True}]},
            "Only one document can accept the offer when signed.",
        ),
    ]),
)
def test_documents_invalid(signed_in, body, message):
    refused(signed_in("admin"), "documents", body, message)


def test_documents_cannot_retire_a_kind_the_workflow_sends(signed_in, own_workflow_versions):
    admin = signed_in("admin")
    admin.put(f"{SETTINGS}/documents", json={"kinds": [{"label": "Welcome pack"}]}, record=False, expect=200)
    admin.put(f"{API}/admin/workflow/documents/welcome_pack", json={"stages": [{"stateId": "approved", "required": True}]}, record=False, expect=200)
    refused(admin, "documents", {"kinds": [{"key": "welcome_pack", "label": "Welcome pack", "retired": True}]}, "is sent at “Offer Issuance” in the workflow.")


# ---------------------------------------------------------------------------
# Partners and branches
# ---------------------------------------------------------------------------

PARTNER = {"name": "Zambia Sugar", "mouReference": "MOU-2026-01", "mouEndsOn": "2027-06-30"}


def test_partners(signed_in):
    admin = signed_in("admin")
    saved = write(admin, "partners", {"list": [PARTNER, {"id": "zesco", "name": "ZESCO Limited", "mouReference": "M-2", "mouEndsOn": "2028-01-01", "active": False}]})
    assert [entry["id"] for entry in saved["list"]] == ["zambia-sugar", "zesco"]
    assert write(admin, "partners", {"list": [PARTNER]})["list"][0]["staffList"] == {"version": 0, "uploadedAt": None, "uploadedByName": None, "count": 0}


@pytest.mark.parametrize(
    "entry, message",
    cases([
        ({**PARTNER, "name": "Z"}, "Every partner needs a name."),
        ({**PARTNER, "id": "Bad Id"}, "Zambia Sugar: the partner id can only use lower-case letters, numbers and dashes."),
        ({**PARTNER, "mouReference": ""}, "Zambia Sugar: give the MoU reference."),
        ({**PARTNER, "mouEndsOn": "30/06/2027"}, "Zambia Sugar: give the date the MoU ends."),
        ({**PARTNER, "mouEndsOn": "2027-13-45"}, "Zambia Sugar: give the date the MoU ends."),
    ]),
)
def test_partners_invalid(signed_in, entry, message):
    refused(signed_in("admin"), "partners", {"list": [entry]}, message)


def test_partners_listed_twice(signed_in):
    refused(signed_in("admin"), "partners", {"list": [PARTNER, PARTNER]}, "The partner \"Zambia Sugar\" is listed twice.")


def test_partners_in_use_by_a_product(signed_in):
    admin = signed_in("admin")
    admin.put(f"{SETTINGS}/partners", json={"list": [PARTNER]}, record=False, expect=200)
    personal = settings_of(admin)["products"]["personal"]
    admin.put(
        f"{SETTINGS}/products",
        json={"personal": {**personal, "name": "Personal loan", "preApproval": {"enabled": True, "partnerId": "zambia-sugar", "maxAmount": 20000}}},
        record=False,
        expect=200,
    )
    refused(admin, "partners", {"list": []}, "Zambia Sugar is still set on the loan product “Personal loan”. Turn its pre-approval off first.")


BRANCH = {"name": "Lusaka Main", "town": "Lusaka", "phone": "0211 000000"}


def test_branches(signed_in):
    admin = signed_in("admin")
    saved = write(admin, "branches", {"list": [BRANCH, {"id": "ndola", "name": "Ndola", "active": False}]})
    assert [entry["id"] for entry in saved["list"]] == ["lusaka-main", "ndola"]
    assert write(admin, "branches", {"list": [BRANCH]})["list"] == [{"id": "lusaka-main", "name": "Lusaka Main", "town": "Lusaka", "phone": "0211 000000", "active": True}]


@pytest.mark.parametrize(
    "entries, message",
    cases([
        ([{"name": "L"}], "Every branch needs a name."),
        ([{**BRANCH, "id": "Main Branch"}], "Lusaka Main: the branch id can only use lower-case letters, numbers and dashes."),
        ([{**BRANCH, "id": "none"}], "Lusaka Main: \"none\" is reserved. Choose another name or id."),
        ([{"name": "None"}], "None: \"none\" is reserved. Choose another name or id."),
        ([BRANCH, BRANCH], "The branch \"Lusaka Main\" is listed twice."),
    ]),
)
def test_branches_invalid(signed_in, entries, message):
    refused(signed_in("admin"), "branches", {"list": entries}, message)


def test_branches_in_use_by_staff(signed_in, baseline):
    admin = signed_in("admin")
    admin.put(f"{SETTINGS}/branches", json={"list": [BRANCH]}, record=False, expect=200)
    db.create_user(baseline[0], email="branch.officer@parity.test", name="Bwalya Branch", role="loan_officer", branch_id="lusaka-main")
    refused(admin, "branches", {"list": []}, "A branch that staff or applications still use can’t be removed. Retire it instead.")
    write(admin, "branches", {"list": [{**BRANCH, "id": "lusaka-main", "active": False}]})


@pytest.fixture
def manager_with_settings(recorder):
    """The sales manager's role given settings.manage for this test, reset afterwards
    (the roles list is cached in Node's memory; resetting clears it)."""
    admin = Api(recorder, "admin")
    admin.login(people.email("admin"))
    role = admin.get(f"{API}/roles", record=False, expect=200).json()
    roles = role["roles"] if isinstance(role, dict) else role
    manager = next(entry for entry in roles if entry["key"] == "sales_manager")
    admin.patch(f"{API}/roles/sales_manager", json={"permissions": [*manager["permissions"], "settings.manage"]}, record=False, check_contract=False, expect=200)
    try:
        yield
    finally:
        admin.post(f"{API}/roles/sales_manager/reset", record=False, check_contract=False, expect=200)


def test_branches_are_for_administrators_only(signed_in, manager_with_settings):
    manager = signed_in("sales_manager")
    manager.put(f"{SETTINGS}/prescreen", json={"autoDecline": False}, expect=200)
    r = manager.put(f"{SETTINGS}/branches", json={"list": [BRANCH]}, expect=403)
    assert r.json() == {"code": "forbidden", "message": "Only an administrator can change the branches."}


# ---------------------------------------------------------------------------
# Collateral
# ---------------------------------------------------------------------------


def test_collateral(signed_in):
    admin = signed_in("admin")
    current = settings_of(admin)["collateral"]
    types = [{**entry, "haircut": 0.25} if entry["key"] == "land_buildings" else entry for entry in current["types"]]
    types.append({"key": "livestock", "label": "Livestock", "haircut": "0.6", "ltv": 0.4})
    saved = write(admin, "collateral", {"types": types, "items": [*current["items"], {"code": "ls-cattle", "type": "livestock", "name": "Cattle"}]})
    assert saved["items"][-1] == {"code": "LS-CATTLE", "type": "livestock", "name": "Cattle", "retired": False}
    # `items` left out keeps the stored ones.
    saved = write(admin, "collateral", {"types": types})
    assert [entry["code"] for entry in saved["items"]] == [entry["code"] for entry in current["items"]] + ["LS-CATTLE"]
    # A type and its items left out (and never pledged) are deleted.
    saved = write(admin, "collateral", {"types": [t for t in types if t["key"] != "other"], "items": [i for i in saved["items"] if i["type"] != "other"]})
    assert "other" not in [entry["key"] for entry in saved["types"]]


@pytest.mark.parametrize(
    "change, message",
    cases([
        ({"types": [{"key": "Bad Key", "label": "Bad", "haircut": 0, "ltv": 1}]}, "\"Bad Key\" can’t be a collateral type key: use lower-case letters, numbers and underscores."),
        ({"types": [{"key": "gold", "label": "G", "haircut": 0, "ltv": 1}]}, "Every collateral type needs a name."),
        ({"types": [{"key": "gold", "label": "Gold", "haircut": 1, "ltv": 1}]}, "Gold: the haircut must be from 0% to 99%."),
        ({"types": [{"key": "gold", "label": "Gold", "haircut": 0, "ltv": 0}]}, "Gold: the loan-to-value ratio must be from 1% to 100%."),
        ({"types": [{"key": "gold", "label": "Gold", "haircut": "", "ltv": 1}]}, "Gold: the haircut must be from 0% to 99%."),
        ({"types": [{"key": "gold", "label": "Gold", "haircut": 0, "ltv": 1, "retired": True}]}, "Keep at least one collateral type active."),
        ({"types": [{"key": "gold", "label": "Gold", "haircut": 0, "ltv": 1}, {"key": "gold", "label": "Gold", "haircut": 0, "ltv": 1}]}, "The collateral type \"gold\" is listed twice."),
        ({"items": [{"code": "x", "type": "other", "name": "Thing"}]}, "\"X\" can’t be a collateral code: use 2 to 20 capital letters, numbers and dashes."),
        ({"items": [{"code": "AB-1", "type": "other", "name": "Thing"}, {"code": "ab-1", "type": "other", "name": "Thing"}]}, "The collateral code \"AB-1\" is used twice."),
        ({"items": [{"code": "AB-1", "type": "other", "name": "T"}]}, "Collateral AB-1 needs a name."),
        ({"items": [{"code": "AB-1", "type": "spaceships", "name": "Rocket"}]}, "Choose a collateral type for AB-1."),
    ]),
)
def test_collateral_invalid(signed_in, change, message):
    admin = signed_in("admin")
    current = settings_of(admin)["collateral"]
    refused(admin, "collateral", {**current, **change}, message)


def test_collateral_item_on_a_deleted_type(signed_in):
    admin = signed_in("admin")
    current = settings_of(admin)["collateral"]
    types = [entry for entry in current["types"] if entry["key"] != "stock"]
    refused(admin, "collateral", {"types": types, "items": current["items"]}, "ST-INV still uses the type “Stock / inventory”. Move it to another type, or delete it, first.")


# ---------------------------------------------------------------------------
# Connections (secrets are in test_settings_secrets.py)
# ---------------------------------------------------------------------------

LMS_METHODS = {"login": "/api/method/login", "upload": "/api/method/upload_file", "create": "/api/method/create", "byEmail": "/api/method/by_email"}


def test_lms_connection(signed_in):
    admin = signed_in("admin")
    body = {
        "enabled": True,
        "provider": "other",
        "baseUrl": "https://lms.example.test///",
        "authMethod": "password",
        "apiKey": "key-1",
        "username": "los-bot",
        "methods": LMS_METHODS,
        "referenceField": "los_ref",
        "statusField": "",
        "disbursedStatuses": "Disbursed, Paid ,",
        "timeoutSeconds": "45",
        "sendSecurity": 1,
    }
    saved = write(admin, "lmsConnection", body)
    assert (saved["baseUrl"], saved["provider"], saved["statusField"], saved["disbursedStatuses"]) == ("https://lms.example.test", "frappe", "status", ["Disbursed", "Paid"])
    # Switched off, a plain-http address is accepted.
    write(admin, "lmsConnection", {**body, "enabled": False, "baseUrl": "http://lms.example.test", "authMethod": "token"})
    admin.get(SETTINGS, expect=200)


@pytest.mark.parametrize(
    "change, message",
    cases([
        ({"baseUrl": "http://lms.example.test"}, "The LMS address must start with https:// (http:// only for localhost)."),
        ({"baseUrl": ""}, "The LMS address must start with https:// (http:// only for localhost)."),
        ({"methods": {**LMS_METHODS, "login": "api/method/login"}}, "The login method must be a path starting with /."),
        ({"methods": {**LMS_METHODS, "upload": "//elsewhere/upload"}}, "The upload method must be a path starting with /."),
        ({"methods": {**LMS_METHODS, "create": "/api\\create"}}, "The create-application method must be a path starting with /."),
        ({"methods": {k: v for k, v in LMS_METHODS.items() if k != "byEmail"}}, "The find-by-email method must be a path starting with /."),
        ({"timeoutSeconds": 4}, "The timeout must be a whole number from 5 to 300."),
        ({"timeoutSeconds": None}, "The timeout must be a whole number from 5 to 300."),
    ]),
)
def test_lms_connection_invalid(signed_in, change, message):
    body = {"enabled": True, "baseUrl": "https://lms.example.test", "methods": LMS_METHODS, "timeoutSeconds": 60}
    refused(signed_in("admin"), "lmsConnection", {**body, **change}, message)


def test_zra(signed_in):
    admin = signed_in("admin")
    saved = write(admin, "zra", {"enabled": True, "baseUrl": "https://zra.example.test/", "timeoutSeconds": 20})
    assert saved["baseUrl"] == "https://zra.example.test"
    admin.get(SETTINGS, expect=200)


@pytest.mark.parametrize(
    "change, message",
    cases([
        ({"baseUrl": "zra.example.test"}, "The ZRA address must be a valid HTTPS origin."),
        ({"baseUrl": "http://zra.example.test"}, "The ZRA address must be an HTTPS origin without a path or credentials."),
        ({"baseUrl": "https://zra.example.test/api"}, "The ZRA address must be an HTTPS origin without a path or credentials."),
        ({"baseUrl": "https://user:pw@zra.example.test"}, "The ZRA address must be an HTTPS origin without a path or credentials."),
        ({"baseUrl": "https://zra.example.test?x=1"}, "The ZRA address must be an HTTPS origin without a path or credentials."),
        ({"timeoutSeconds": 121}, "The ZRA timeout must be a whole number from 5 to 120."),
        ({"timeoutSeconds": None}, "The ZRA timeout must be a whole number from 5 to 120."),
    ]),
)
def test_zra_invalid(signed_in, change, message):
    refused(signed_in("admin"), "zra", {"baseUrl": "https://zra.example.test", "timeoutSeconds": 10, **change}, message)


CRB = {
    "provider": "product109",
    "wsdlUrl": "https://crb.example.test/service?wsdl",
    "transportUsername": " transport ",
    "messageUsername": "message",
    "code": "SUB01",
    "infinityCode": "INF01",
    "reportReason": "3",
    "reportSector": 4,
    "timeoutSeconds": 40,
    "testIdentity": "",
    "askConsent": True,
}


def test_crb(signed_in, keep_settings):
    keep_settings("crb")
    admin = signed_in("admin")
    saved = write(admin, "crb", {**CRB, "provider": "bureau-x"})
    assert (saved["provider"], saved["autoPull"], saved["transportUsername"]) == ("environment", True, "transport")
    saved = write(admin, "crb", {**CRB, "autoPull": False, "testIdentity": "111111/11/1|Test|Person", "wsdlUrl": "http://127.0.0.1:9/crb?wsdl"})
    assert saved["autoPull"] is False
    admin.get(SETTINGS, expect=200)


@pytest.mark.parametrize(
    "change, message",
    cases([
        ({"wsdlUrl": "not a url"}, "The WSDL address must be a valid HTTPS address."),
        ({"wsdlUrl": "http://crb.example.test/service?wsdl"}, "The WSDL address must use HTTPS and carry no credentials."),
        ({"wsdlUrl": "https://u:p@crb.example.test/service?wsdl"}, "The WSDL address must use HTTPS and carry no credentials."),
        ({"testIdentity": "111111/11/1|Test"}, "The bureau test identity must be \"NRC|other names|surname\"."),
        ({"reportReason": 0}, "The report reason must be a whole number from 1 to 99."),
        ({"reportSector": 100}, "The report sector must be a whole number from 1 to 99."),
        ({"timeoutSeconds": 4}, "The bureau timeout must be a whole number from 5 to 120."),
    ]),
)
def test_crb_invalid(signed_in, change, message):
    refused(signed_in("admin"), "crb", {**CRB, **change}, message)


def test_sms(signed_in):
    admin = signed_in("admin")
    saved = write(admin, "sms", {"provider": "africastalking", "username": "sandbox", "senderId": "PARITYLENDING"})
    assert saved["senderId"] == "PARITYLENDI"
    assert write(admin, "sms", {"provider": "twilio"})["provider"] == "none"


def test_security(signed_in, keep_settings):
    keep_settings("security")
    admin = signed_in("admin")
    officer = signed_in("loan_officer")
    saved = write(admin, "security", {"requireTwoFactorRoles": ["loan_officer", "nobody", "loan_officer"]})
    # Unknown roles are dropped; a repeated one is kept twice (as Node does).
    assert saved == {"requireTwoFactorRoles": ["loan_officer", "loan_officer"]}
    # A loan officer without two-step sign-in is now refused (before the role check).
    r = officer.get(f"{API}/stages", expect=403)
    assert r.json()["code"] == "two_factor_setup_required"
    officer.put(f"{SETTINGS}/prescreen", json={}, expect=403)
    assert write(admin, "security", {"requireTwoFactorRoles": "loan_officer"}) == {"requireTwoFactorRoles": []}
    officer.get(f"{API}/stages", expect=200)


def test_ai(signed_in):
    admin = signed_in("admin")
    body = {
        "enabled": False,
        "insights": 0,
        "provider": "openai-compatible",
        "fallbacks": ["mistral", "bogus", "mistral", "gemini"],
        "ocr": "nonsense",
        "ocrMode": "always",
        "openaiCompatibleBaseUrl": "http://gpu.parity.test:11434/v1//",
        "openaiCompatibleModel": "gemma3:27b",
        "azureOpenaiEndpoint": "https://parity.openai.azure.com/",
        "awsAccessKeyId": "AKIAPARITY",
        "awsRegion": "af-south-1",
    }
    saved = write(admin, "ai", body)
    assert (saved["enabled"], saved["insights"], saved["fallback"], saved["fallbacks"], saved["ocr"]) == (False, True, False, ["mistral", "gemini"], "off")
    assert saved["openaiCompatibleBaseUrl"] == "http://gpu.parity.test:11434/v1"
    assert write(admin, "ai", {"provider": "nonsense", "fallback": True})["provider"] == "environment"
    admin.get(SETTINGS, expect=200)


@pytest.mark.parametrize(
    "change, message",
    cases([
        ({"geminiModel": "gemini 3 flash"}, "should be a model id such as gemini-3.8-flash or mistral-small-latest."),
        ({"azureOpenaiEndpoint": "http://parity.openai.azure.com"}, "must start with https://."),
        ({"openaiCompatibleBaseUrl": "ftp://gpu.parity.test"}, "must start with https:// (or http:// on your own network)."),
        ({"googleServiceAccount": "{not json"}, None),
        ({"googleServiceAccount": "x" * 20001}, "is too long to be a service account key."),
    ]),
)
def test_ai_invalid(signed_in, change, message):
    refused(signed_in("admin"), "ai", change, message)


KYC = {
    "enabled": True,
    "preset": "nonsense",
    "baseUrl": " https://kyc.parity.test ",
    "timeoutSeconds": 99,
    "authType": "apiKey",
    "apiKeyHeader": "",
    "headers": [{"name": "X-Tenant", "value": "parity"}, {"name": "bad header", "value": "x"}],
    "lookups": {
        "nrc": {"enabled": True, "method": "GET", "path": "/person/{id}"},
        "passport": {"enabled": False, "method": "PUT", "path": "/passport"},
        "tpin": {"enabled": True, "method": "POST", "path": "/business/{id}", "body": "{\"tpin\":\"{id}\"}"},
    },
    "foundPath": "found",
    "foundValue": "true",
    "recordPath": "data",
    "mappings": {
        "personal": [{"field": "personalInfo.firstName", "path": "firstName"}, {"field": "contact.mobile", "path": "phone", "tidy": "phone"}, {"field": "", "path": "x"}],
        "business": [],
    },
    "limits": {"perIdPerHour": "3", "perIpPerHour": None},
    "otherContact": {"policy": "fields", "fields": ["personalInfo.firstName", "nonsense"]},
}


def test_kyc(signed_in, keep_settings):
    keep_settings("kyc")
    admin = signed_in("admin")
    saved = write(admin, "kyc", KYC)
    assert (saved["preset"], saved["baseUrl"], saved["timeoutSeconds"], saved["apiKeyHeader"]) == ("custom", "https://kyc.parity.test", 60, "X-API-Key")
    assert saved["headers"] == [{"name": "X-Tenant", "value": "parity"}]
    assert saved["limits"] == {"perIdPerHour": 3, "perIpPerHour": 20}
    assert saved["otherContact"] == {"policy": "fields", "fields": ["personalInfo.firstName"]}


@pytest.mark.parametrize(
    "change, message",
    cases([
        ({"baseUrl": "not a url"}, "The base URL isn’t a valid address."),
        ({"baseUrl": "http://kyc.parity.test"}, "The base URL must start with https://."),
        ({"baseUrl": ""}, "Enter the platform’s base URL."),
        ({"lookups": {"nrc": {"enabled": False}}}, "Turn on at least one lookup."),
        ({"lookups": {"nrc": {"enabled": True, "path": "/person"}}}, "The NRC lookup must put {id} where the number goes."),
        ({"mappings": {"personal": [{"field": "personalInfo.salary", "path": "x"}]}}, "Unknown form field: personalInfo.salary."),
        ({"limits": {"perIdPerHour": 0}}, "Lookup limits must be between 1 and 1000 an hour."),
        ({"limits": {"perIpPerHour": 1001}}, "Lookup limits must be between 1 and 1000 an hour."),
    ]),
)
def test_kyc_invalid(signed_in, change, message):
    refused(signed_in("admin"), "kyc", {**KYC, **change}, message)
