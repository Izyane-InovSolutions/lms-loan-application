"""Read-only remote connection checks, including unsaved form secret isolation."""
import re
import time
from urllib.parse import urlsplit

from accounts.kyc_lib import KYC_ID_TYPES, KycConfigError, kyc_lookup
from accounts.sms import get_sms, to_zambian_e164
from ai.engine import test_service
from applications.crb_provider import CrbError, config_of, provider_for, settings_config
from applications.lms import Frappe, get_lms
from applications.zra import ZraClient, ZraError, get_config as get_zra_config, read_config as read_zra_config, missing_config as missing_zra_config
from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.rbac import require_user
from core.security._js import js_string, js_truthy
from core.settings_store import get_setting
from staff.inputs import text
from staff.integrations import resolve_crb
from .branding import brand_name
from .connection_validators import ai_field_values, crb, lms_connection, zra
from .kyc_settings import validate as validate_kyc


def validated(validator, value):
    try:
        return validator(value)
    except (ValueError, KycConfigError) as error:
        fail(400, str(error), "invalid_input")


def tested(request, actor, service, detail, **kwargs):
    record_audit(request=request, actor=actor, action=f"settings.{service}_tested", detail=detail, **kwargs)


@documented("POST", "/api/v1/settings/lms/test")
def test_lms(request):
    actor = require_user(request, permission="settings.manage")
    value = body(request)
    if value:
        form = validated(lms_connection, {**value, "enabled": True})
        saved = get_setting("lmsConnection")
        same_host = bool(saved.get("baseUrl")) and form["baseUrl"] == saved["baseUrl"]
        if not same_host and not form["apiSecret" if form["authMethod"] == "token" else "password"]:
            fail(400, "Enter the secret or password again to test a new LMS address.", "secret_required")
        client = Frappe({**form, **{key: form[key] or (saved.get(key) if same_host else "") for key in ("apiSecret", "password")}})
    else:
        client = get_lms()
        if not client:
            fail(400, "No LMS connection is set up yet.", "lms_not_configured")
    try:
        result = client.test_connection()
    except Exception as error:
        tested(request, actor, "lms", {"ok": False})
        return {"ok": False, "message": str(error) or "The LMS could not be reached."}
    tested(request, actor, "lms", {"ok": True})
    return {"ok": True, "message": f"Connected in {result['milliseconds']} ms."}


@documented("POST", "/api/v1/settings/crb/test")
def test_crb(request):
    actor = require_user(request, permission="settings.manage")
    value = body(request)
    if value:
        form = validated(crb, value)
        if form["provider"] == "environment":
            resolved = resolve_crb(None)
            resolved["config"] = config_of(resolved)
        else:
            saved, environment = get_setting("crb"), resolve_crb(None)["config"]
            fallback = saved if saved.get("wsdlUrl") and form["wsdlUrl"] == saved["wsdlUrl"] else environment if environment.get("wsdlUrl") and form["wsdlUrl"] == environment["wsdlUrl"] else {}
            form = {**form, **{key: form[key] or fallback.get(key) or "" for key in ("transportPassword", "messagePassword")}}
            resolved = {"source": "settings", "provider": form["provider"], "config": settings_config(form)}
    else:
        resolved = resolve_crb(get_setting("crb"))
        resolved["config"] = config_of(resolved)
    try:
        provider = provider_for(resolved)
    except Exception as error:
        fail(400, str(error), "invalid_input")
    if not provider:
        fail(400, "No credit bureau is selected.", "crb_not_configured")
    if provider.sample:
        return {"ok": True, "message": "Sample data needs no connection: credit checks will return made-up scores."}
    try:
        result = provider.test_connection()
    except Exception as error:
        tested(request, actor, "crb", {"ok": False, "source": resolved["source"], "code": getattr(error, "code", None)})
        return {"ok": False, "message": str(error) if isinstance(error, CrbError) else "The credit bureau could not be reached."}
    tested(request, actor, "crb", {"ok": True, "source": resolved["source"]})
    return {"ok": True, "message": f"Reached the bureau and its Product 109 service in {result['milliseconds']} ms. The message username and password are only checked by a real credit check."}


@documented("POST", "/api/v1/settings/zra/test")
def test_zra(request):
    actor = require_user(request, permission="settings.manage")
    value = body(request)
    if value:
        form = validated(zra, {**value, "enabled": True})
        saved, environment = get_setting("zra"), read_zra_config()
        fallback = saved if saved.get("baseUrl") and form["baseUrl"] == saved["baseUrl"] else environment if environment.get("baseUrl") and form["baseUrl"] == environment["baseUrl"] else {}
        config = {**form, **{key: form[key] or fallback.get(key) or "" for key in ("apiKey", "username", "password")}}
    else:
        config = get_zra_config()["config"]
    missing = missing_zra_config(config)
    if missing:
        fail(400, f"Configure the ZRA connection first (missing {', '.join(missing)}).", "zra_not_configured")
    start = time.monotonic()
    try:
        ZraClient(config).authenticate()
    except Exception as error:
        tested(request, actor, "zra", {"ok": False})
        return {"ok": False, "message": str(error) if isinstance(error, ZraError) else "ZRA could not be reached."}
    tested(request, actor, "zra", {"ok": True})
    return {"ok": True, "message": f"Authenticated with ZRA in {int((time.monotonic() - start) * 1000)} ms."}


@documented("POST", "/api/v1/settings/sms/test")
def test_sms(request):
    require_user(request, permission="settings.manage")
    sender = get_sms()
    if not sender:
        fail(400, "Save an SMS provider first.", "sms_not_configured")
    to = to_zambian_e164(body(request).get("phone"))
    if not to:
        fail(400, "Enter a Zambian mobile number, e.g. 0971234567.", "invalid_input")
    try:
        sender.send(to, f"Test message from the {brand_name()} workspace.")
        return {"ok": True, "message": f"Sent to {to}."}
    except Exception as error:
        return {"ok": False, "message": str(error)}


@documented("POST", "/api/v1/settings/ai/test")
def test_ai(request):
    actor = require_user(request, permission="settings.manage")
    value = body(request)
    service = js_string(value.get("service") if js_truthy(value.get("service")) else "")
    values = validated(lambda v: ai_field_values(v, only_present=True), value.get("values") or {})
    result = test_service(service, values)
    tested(request, actor, "ai", {"service": service, "ok": result["ok"]})
    return result


def redact_raw(value, depth=0):
    if depth > 8:
        return "…"
    if isinstance(value, list):
        return [redact_raw(entry, depth + 1) for entry in value[:50]]
    if not isinstance(value, dict):
        return value
    return {key: "[hidden]" if re.search(r"secret|token|password|api[_-]?key|signature", key, re.I) else redact_raw(entry, depth + 1) for key, entry in value.items()}


def url_host(value):
    url = urlsplit(value)
    if not url.scheme or not url.hostname:
        raise ValueError("Invalid URL")
    port = url.port
    return url.hostname.lower(), None if port == {"http": 80, "https": 443}.get(url.scheme) else port


@documented("POST", "/api/v1/settings/kyc/test")
def test_kyc(request):
    actor = require_user(request, permission="settings.manage")
    value, saved = body(request), get_setting("kyc")
    config = saved
    if js_truthy(value.get("form")):
        config = validated(validate_kyc, {**value["form"], "enabled": False})
        try:
            same_host = url_host(config["baseUrl"]) == url_host(saved["baseUrl"]) and (not config["tokenUrl"] or config["tokenUrl"] == saved["tokenUrl"])
        except ValueError:
            same_host = False
        for key in ("apiKey", "bearerToken", "password", "clientSecret"):
            if not config[key]:
                config[key] = saved[key] if same_host else ""
    id_type = value.get("idType") if value.get("idType") in KYC_ID_TYPES else "nrc"
    id = text(value.get("id"), 60)
    if not id:
        fail(400, "Enter an ID number to look up.", "invalid_input")
    result = kyc_lookup(config, id_type, id)
    tested(request, actor, "kyc", {"idType": id_type, "status": result["status"], "httpStatus": result.get("httpStatus")}, entity_type="setting", entity_id="kyc")
    return {"status": result["status"], "httpStatus": result.get("httpStatus"), "ms": result["ms"], "error": result.get("error") or None,
            "raw": redact_raw(result.get("raw")), "values": result.get("values") or {}, "contacts": result.get("contacts") or {}}


ROUTES = [("POST", f"/settings/{name}/test", view) for name, view in (
    ("lms", test_lms), ("zra", test_zra), ("crb", test_crb), ("sms", test_sms), ("kyc", test_kyc), ("ai", test_ai))]
