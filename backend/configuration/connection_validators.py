"""Settings validators from api/_handlers/settings.js; secrets are saved by settings_store."""
import json
import math
import re
from pathlib import Path
from urllib.parse import urlsplit

from core.security._js import js_string, js_trim, js_truthy
from staff.inputs import js_slice, text
from staff.views.users import js_to_number

MISSING = object()
AI = json.loads(Path(__file__).with_name("ai-vocabulary.json").read_text(encoding="utf-8"))


def number(value=MISSING, *, minimum, maximum, label, integer=True):
    parsed = math.nan if value is MISSING else js_to_number(value)
    if not math.isfinite(parsed) or parsed < minimum or parsed > maximum or (integer and not parsed.is_integer()):
        kind = "a whole number" if integer else "a number"
        lower = f" from {minimum}" if math.isfinite(minimum) else ""
        upper = f" to {maximum}" if math.isfinite(maximum) else ""
        raise ValueError(f"{label} must be {kind}{lower}{upper}.")
    return int(parsed) if integer else parsed


def method_path(value, label):
    cleaned = text(value, 300)
    if not cleaned.startswith("/") or cleaned.startswith("//") or "\\" in cleaned:
        raise ValueError(f"{label} must be a path starting with /.")
    return cleaned


def raw_secret(value, field):
    raw = value.get(field)
    return None if field in value and raw is None else js_slice(js_string(raw if js_truthy(raw) else ""), 500)


def lms_connection(value):
    base = text(value.get("baseUrl"), 300).rstrip("/")
    if js_truthy(value.get("enabled")) and not re.fullmatch(r"https://[^\s]+", base, re.I) and not re.match(r"http://(localhost|127\.0\.0\.1)(:\d+)?", base):
        raise ValueError("The LMS address must start with https:// (http:// only for localhost).")
    methods = value.get("methods") if isinstance(value.get("methods"), dict) else {}
    statuses = value.get("disbursedStatuses")
    if not isinstance(statuses, list):
        statuses = js_string(statuses if js_truthy(statuses) else "").split(",")
    return {"enabled": js_truthy(value.get("enabled")), "provider": "frappe", "baseUrl": base,
            "authMethod": "password" if value.get("authMethod") == "password" else "token",
            "apiKey": text(value.get("apiKey"), 200),
            "apiSecret": None if "apiSecret" in value and value["apiSecret"] is None else text(value.get("apiSecret"), 500),
            "username": text(value.get("username"), 200), "password": raw_secret(value, "password"),
            "methods": {key: method_path(methods.get(key), label) for key, label in (
                ("login", "The login method"), ("upload", "The upload method"), ("create", "The create-application method"), ("byEmail", "The find-by-email method"))},
            "referenceField": text(value.get("referenceField"), 100), "statusField": text(value.get("statusField"), 100) or "status",
            "disbursedStatuses": [cleaned for entry in statuses if (cleaned := text(entry, 60))],
            "timeoutSeconds": number(value.get("timeoutSeconds", MISSING), minimum=5, maximum=300, label="The timeout"),
            "sendSecurity": js_truthy(value.get("sendSecurity"))}


def parsed_url(raw, message):
    # WHATWG special schemes treat backslashes as slashes and normalize scheme/host.
    cleaned = raw.replace("\\", "/") if re.match(r"https?:", raw, re.I) else raw
    try:
        url = urlsplit(cleaned)
        if not url.scheme or (url.scheme in ("http", "https") and not url.hostname) or any(c in url.netloc for c in " \t\r\n"):
            raise ValueError()
        _ = url.port
        return url
    except ValueError:
        raise ValueError(message) from None


def zra(value):
    base = text(value.get("baseUrl"), 300).rstrip("/")
    if base:
        url = parsed_url(base, "The ZRA address must be a valid HTTPS origin.")
        if url.scheme != "https" or url.username or url.password or url.path not in ("", "/") or url.query or url.fragment:
            raise ValueError("The ZRA address must be an HTTPS origin without a path or credentials.")
    return {"enabled": js_truthy(value.get("enabled")), "baseUrl": base,
            **{key: None if key in value and value[key] is None else text(value.get(key), limit) for key, limit in (("apiKey", 500), ("username", 200))},
            "password": raw_secret(value, "password"),
            "timeoutSeconds": number(value.get("timeoutSeconds", MISSING), minimum=5, maximum=120, label="The ZRA timeout")}


def crb(value):
    provider = value.get("provider") if value.get("provider") in ("environment", "none", "demo", "product109") else "environment"
    wsdl = text(value.get("wsdlUrl"), 500)
    if wsdl:
        url = parsed_url(wsdl, "The WSDL address must be a valid HTTPS address.")
        local = url.hostname in ("localhost", "127.0.0.1", "::1")
        if not (url.scheme == "https" or (local and url.scheme == "http")) or url.username or url.password:
            raise ValueError("The WSDL address must use HTTPS and carry no credentials.")
    identity = text(value.get("testIdentity"), 200)
    if identity and len([part for part in identity.split("|") if js_trim(part)]) != 3:
        raise ValueError('The bureau test identity must be "NRC|other names|surname".')
    return {"provider": provider, "wsdlUrl": wsdl,
            **{key: text(value.get(key), limit) for key, limit in (("transportUsername", 200), ("messageUsername", 200), ("code", 100), ("infinityCode", 100))},
            **{key: raw_secret(value, key) for key in ("transportPassword", "messagePassword")},
            **{key: number(value.get(key, MISSING), minimum=minimum, maximum=maximum, label=label) for key, minimum, maximum, label in (
                ("reportReason", 1, 99, "The report reason"), ("reportSector", 1, 99, "The report sector"), ("timeoutSeconds", 5, 120, "The bureau timeout"))},
            "testIdentity": identity, "autoPull": value.get("autoPull") is not False, "askConsent": js_truthy(value.get("askConsent"))}


def retention(value):
    result = {}
    for key, label in (("declinedDays", "Declined applications"), ("withdrawnDays", "Withdrawn applications"),
                       ("expiredDays", "Expired offers"), ("disbursedDays", "Paid-out loans"), ("auditLogDays", "The audit log")):
        raw = value.get(key)
        # Keep Node's Boolean-to-number quirk until the owner decides otherwise.
        result[key] = None if raw is None or raw == "" else number(raw, minimum=1, maximum=3650, label=label)
    return result


def sms(value):
    return {"provider": "africastalking" if value.get("provider") == "africastalking" else "none",
            "username": text(value.get("username"), 100), "senderId": text(value.get("senderId"), 11),
            "apiKey": None if "apiKey" in value and value["apiKey"] is None else text(value.get("apiKey"), 300)}


def ai_field(field, raw, label):
    if field.get("secret") and raw is None:
        return None
    if field.get("kind") == "json":
        cleaned = js_trim(js_string(raw)) if raw is not MISSING else ""
        if len(cleaned.encode("utf-16-le", errors="surrogatepass")) // 2 > 20000:
            raise ValueError(f"{label} is too long to be a service account key.")
        if cleaned:
            try:
                account = json.loads(cleaned)
            except ValueError:
                raise ValueError("The service account key is not valid JSON. Paste the whole file Google gave you.") from None
            if not isinstance(account, dict) or account.get("type") != "service_account" or not js_truthy(account.get("client_email")) or not js_truthy(account.get("private_key")):
                raise ValueError("That JSON is not a service account key (it needs client_email and private_key).")
        return cleaned
    raw = None if raw is MISSING else raw
    if field.get("secret"):
        return text(raw, 500)
    if field.get("kind") == "model":
        cleaned = text(raw, 200)
        if cleaned and not re.fullmatch(r"[\w.:/@-]+", cleaned, re.ASCII):
            raise ValueError(f"{label} should be a model id such as gemini-3.8-flash or mistral-small-latest.")
        return cleaned
    if field.get("kind") == "url":
        cleaned = text(raw, 300).rstrip("/")
        if cleaned and not re.fullmatch(r"https://[^\s]+", cleaned, re.I) and not (field.get("allowHttp") and re.fullmatch(r"http://[^\s]+", cleaned, re.I)):
            suffix = " (or http:// on your own network)" if field.get("allowHttp") else ""
            raise ValueError(f"{label} must start with https://{suffix}.")
        return cleaned
    return text(raw, 200)


def ai_field_values(value, *, only_present=False):
    return {field["key"]: ai_field(field, value.get(field["key"], MISSING), connection["label"] + ": " + field["label"])
            for connection in AI["connections"] for field in connection["fields"] if not only_present or js_truthy(value.get(field["key"]))}


def ai(value):
    providers = [entry["id"] for entry in AI["providers"]]
    ocrs = [entry["id"] for entry in AI["ocr"]]
    fallbacks = value.get("fallbacks") if isinstance(value.get("fallbacks"), list) else []
    return {"enabled": value.get("enabled") is not False, "insights": value.get("insights") is not False,
            "provider": value.get("provider") if value.get("provider") in ["environment", "off", *providers] else "environment",
            "fallback": js_truthy(value.get("fallback")), "fallbacks": [entry for index, entry in enumerate(fallbacks) if entry in providers and entry not in fallbacks[:index]],
            "ocr": value.get("ocr") if value.get("ocr") in ["off", *ocrs] else "off", "ocrMode": "always" if value.get("ocrMode") == "always" else "when_needed",
            **ai_field_values(value)}


VALIDATORS = {"lmsConnection": lms_connection, "zra": zra, "crb": crb, "sms": sms, "retention": retention, "ai": ai,
              "prescreen": lambda value: {"autoDecline": js_truthy(value.get("autoDecline"))},
              "notifications": lambda value: {key: js_truthy(value.get(key)) for key in ("staffEmail", "customerSms")}}
