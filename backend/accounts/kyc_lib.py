"""Customer records (KYC) on the institution's platform.

Ports of src/config/kyc.js (the mapping helpers), api/_lib/kyc/client.js (the outbound lookup),
api/_lib/kyc/lookups.js (looked-up records kept under a reference) and
api/_lib/kyc/earlierApplication.js (the agent's fallback to an earlier application).
"""

from __future__ import annotations

import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from django.conf import settings
from django.db import connection

from core.http import report_error
from core.json import js_datetime
from core.kv import kv
from core.security._js import js_string, js_trim, now_ms
from core.security.tokens import generate_token, sha256_hex
from core.settings_store import get_setting

from .people import now

# ---------------------------------------------------------------------------
# src/config/kyc.js
# ---------------------------------------------------------------------------

KYC_ID_TYPES = {
    "nrc": {"label": "NRC", "form": "personal"},
    "passport": {"label": "Passport", "form": "personal"},
    "tpin": {"label": "TPIN", "form": "business"},
}
ID_FIELDS = {"nrc": "personalInfo.nrc", "passport": "personalInfo.passportNumber", "tpin": "businessInfo.tpin"}
KYC_PRESET_LABELS = {"izyane": "iZyane KYC hub", "standard": "Standard format"}

GENDER_OPTIONS = ["Male", "Female"]
MARITAL_STATUS_OPTIONS = ["Single", "Married", "Widowed", "Divorced", "Separated"]
NATIONALITY_OPTIONS = ["Kenya", "Malawi", "Rwanda", "Uganda", "Zambia", "Zimbabwe"]
RELATIONSHIP_OPTIONS = ["Parent", "Sibling", "Spouse", "Child", "Grandparent", "Grandchild", "Uncle/Aunt", "Nephew/Niece", "Cousin", "Guardian", "Friend"]
EMPLOYMENT_VALUES = ["Employed", "Civil servant", "Self-employed", "Business owner", "Retired", "Unemployed"]
BUSINESS_TYPE_OPTIONS = ["Sole Proprietorship", "Partnership", "Limited Liability Company (LLC)", "Corporation"]

FORM_TARGETS = {
    "personal": {
        "personalInfo.firstName": None,
        "personalInfo.middleName": None,
        "personalInfo.surname": None,
        "personalInfo.phone": None,
        "personalInfo.email": None,
        "personalInfo.tpin": None,
        "personalInfo.gender": GENDER_OPTIONS,
        "personalInfo.maritalStatus": MARITAL_STATUS_OPTIONS,
        "personalInfo.birthDate": None,
        "employmentInfo.nationality": NATIONALITY_OPTIONS,
        "employmentInfo.residentialAddress": None,
        "employmentInfo.occupation": EMPLOYMENT_VALUES,
        "employmentInfo.employerName": None,
        "employmentInfo.nextOfKinName": None,
        "employmentInfo.nextOfKinPhone": None,
        "employmentInfo.nextOfKinEmail": None,
        "employmentInfo.nextOfKinRelationship": RELATIONSHIP_OPTIONS,
    },
    "business": {
        "businessInfo.companyName": None,
        "businessInfo.brn": None,
        "businessInfo.businessType": BUSINESS_TYPE_OPTIONS,
        "businessInfo.establishedDate": None,
        "businessInfo.natureOfBusiness": None,
        "businessInfo.registeredOffice": None,
        "directorInfo.applicantEmail": None,
        "directorInfo.applicantPhone": None,
    },
}

SYNONYMS = {
    "zambian": "Zambia", "kenyan": "Kenya", "malawian": "Malawi", "rwandan": "Rwanda", "ugandan": "Uganda",
    "zimbabwean": "Zimbabwe", "employment": "Employed", "employment (salaried)": "Employed", "salaried": "Employed",
    "employed (salaried)": "Employed", "government employee": "Civil servant", "public servant": "Civil servant",
    "self employed": "Self-employed", "self-employment": "Self-employed", "self employment": "Self-employed",
    "business": "Business owner", "business owner": "Business owner", "unemployed": "Unemployed",
    "not working": "Unemployed", "pensioner": "Retired", "son": "Child", "daughter": "Child", "father": "Parent",
    "mother": "Parent", "brother": "Sibling", "sister": "Sibling", "husband": "Spouse", "wife": "Spouse",
    "grandfather": "Grandparent", "grandmother": "Grandparent", "grandson": "Grandchild", "granddaughter": "Grandchild",
    "uncle": "Uncle/Aunt", "aunt": "Uncle/Aunt", "auntie": "Uncle/Aunt", "nephew": "Nephew/Niece", "niece": "Nephew/Niece",
}

_JS_SPACE = "\t\n\v\f\r    -     　﻿"
_SPACES = re.compile(f"[{_JS_SPACE}]+")
_NON_DIGIT = re.compile(r"[^0-9]")
_EMAIL = re.compile(rf"[^{_JS_SPACE}@]+@[^{_JS_SPACE}@]+\.[^{_JS_SPACE}@]+\Z")


class _Undefined:
    def __repr__(self):
        return "undefined"


UNDEFINED = _Undefined()


def _string(value: Any) -> str:
    """String(value), with JS `undefined` and arrays as JS prints them."""
    if value is UNDEFINED:
        return "undefined"
    if isinstance(value, list):
        return ",".join("" if item is None or item is UNDEFINED else _string(item) for item in value)
    return js_string(value)


def read_path(record: Any, path: Any) -> Any:
    """The value at a dotted path (numbers index lists), or UNDEFINED."""
    if not path:
        return record
    value = record
    for key in (part for part in str(path).split(".") if part):
        if value is None or value is UNDEFINED:
            return UNDEFINED
        if isinstance(value, dict):
            value = value.get(key, UNDEFINED)
        elif isinstance(value, (list, str)):
            if re.fullmatch(r"[0-9]+", key):
                index = int(key)
                value = value[index] if index < len(value) else UNDEFINED
            elif key == "length":
                value = len(value)
            else:
                value = UNDEFINED
        else:
            value = UNDEFINED
    return value


def tidy_value(value: Any, tidy: str, options: list | None = None) -> str | None:
    if value is None or value is UNDEFINED:
        return None
    if isinstance(value, list):
        value = ", ".join(_string(entry) for entry in value if entry is not None and entry is not UNDEFINED)
    if isinstance(value, dict):
        return None
    text = js_trim(_string(value))
    if not text:
        return None
    if tidy == "phone":
        digits = _NON_DIGIT.sub("", text)
        return digits[-9:] if len(digits) >= 9 else None
    if tidy == "date":
        iso = re.match(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", text)
        if iso:
            return f"{iso.group(1)}-{iso.group(2)}-{iso.group(3)}"
        dmy = re.fullmatch(r"([0-9]{1,2})[/.-]([0-9]{1,2})[/.-]([0-9]{4})", text)
        if dmy:
            return f"{dmy.group(3)}-{dmy.group(2).zfill(2)}-{dmy.group(1).zfill(2)}"
        return None
    if tidy == "choice":
        if not options:
            return text
        wanted = SYNONYMS.get(_SPACES.sub(" ", text.lower())) or text
        return next((option for option in options if option.lower() == wanted.lower()), None)
    if tidy == "upper":
        return text.upper()
    if tidy == "lower":
        return text.lower()
    return text


def apply_mapping(record: Any, mapping: Any, form: str = "personal") -> dict:
    targets = FORM_TARGETS.get(form) or {}
    values: dict = {}
    contacts: dict = {}
    for row in mapping if isinstance(mapping, list) else []:
        if not isinstance(row, dict) or not row.get("field") or not row.get("path"):
            continue
        if row["field"] == "contact.mobile":
            phone = tidy_value(read_path(record, row["path"]), "phone")
            if phone:
                contacts["mobile"] = f"+260{phone}"
            continue
        if row["field"] == "contact.email":
            address = tidy_value(read_path(record, row["path"]), "lower")
            if address and _EMAIL.match(address):
                contacts["email"] = address
            continue
        if not isinstance(row["field"], str) or row["field"] not in targets:
            continue
        value = tidy_value(read_path(record, row["path"]), row.get("tidy") or "none", targets[row["field"]])
        if value is not None:
            values[row["field"]] = value
    return {"values": values, "contacts": contacts}


def mask_mobile(mobile: Any) -> str | None:
    digits = _NON_DIGIT.sub("", _string(mobile) if mobile else "")[-9:]
    return f"+260 {digits[:2]}…{digits[-3:]}" if len(digits) == 9 else None


def mask_contact_email(address: Any) -> str | None:
    parts = (_string(address) if address else "").split("@")
    local = parts[0]
    domain = parts[1] if len(parts) > 1 else ""
    return f"{local[0]}…@{domain}" if local and domain else None


# ---------------------------------------------------------------------------
# IDs (src/config/partners.js, src/config/applicantRules.js)
# ---------------------------------------------------------------------------

_NRC = re.compile(r"[0-9]{6}/[0-9]{2}/[0-9]\Z")


def normalise_nrc(value: Any) -> str:
    return _SPACES.sub("", "" if value is None else _string(value))


def is_nrc(value: Any) -> bool:
    return bool(_NRC.match(normalise_nrc(value)))


def is_valid_passport_number(value: Any) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9]{6,12}", re.sub(f"[{_JS_SPACE}]", "", _string(value) if value else "")))


def clean_kyc_id(id_type: Any, value: Any) -> str | None:
    if id_type == "nrc":
        digits = _NON_DIGIT.sub("", normalise_nrc(value))
        nrc = f"{digits[:6]}/{digits[6:8]}/{digits[8:]}" if len(digits) == 9 else normalise_nrc(value)
        return nrc if is_nrc(nrc) else None
    if id_type == "passport":
        passport = re.sub(f"[{_JS_SPACE}]", "", _string(value) if value else "").upper()
        return passport if is_valid_passport_number(passport) else None
    if id_type == "tpin":
        tpin = _NON_DIGIT.sub("", _string(value) if value else "")
        return tpin if len(tpin) == 10 else None
    return None


# ---------------------------------------------------------------------------
# api/_lib/kyc/client.js
# ---------------------------------------------------------------------------

MAX_BODY_BYTES = 512 * 1024
TOKEN_CACHE_PREFIX = "los:cache:kyc-token:"


class KycConfigError(Exception):
    pass


def _is_deployed() -> bool:
    import os

    return bool(os.environ.get("VERCEL")) or bool(getattr(settings, "IS_PRODUCTION", False))


def request_url(config: dict, path: Any, id_value: str) -> str:
    base_url = config.get("baseUrl")
    if not base_url:
        raise KycConfigError("No base URL is set.")
    try:
        base = urllib.parse.urlsplit(str(base_url))
        if not base.scheme or not base.netloc:
            raise ValueError
    except ValueError:
        raise KycConfigError("The base URL isn’t a valid address.") from None
    host = (base.hostname or "").lower()
    local = host in ("localhost", "127.0.0.1", "::1")
    if base.scheme != "https" and not (base.scheme == "http" and (not _is_deployed() or local)):
        raise KycConfigError("The base URL must start with https://.")
    filled = str(path or "").replace("{id}", urllib.parse.quote(id_value, safe="-_.!~*'()"))
    href = urllib.parse.urlunsplit((base.scheme, base.netloc, base.path or "/", base.query, ""))
    return urllib.parse.urljoin(href if href.endswith("/") else f"{href}/", re.sub(r"^/", "", filled))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - fetch(redirect: 'error')
        raise urllib.error.URLError("redirect")


_opener = urllib.request.build_opener(_NoRedirect)


class _Timeout(Exception):
    pass


def _fetch(url: str, *, method: str, headers: dict, data: bytes | None, timeout: float):
    """(status, text). HTTP errors are answers; transport failures raise."""
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _opener.open(request, timeout=timeout) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (socket.timeout, TimeoutError) as error:
        raise _Timeout() from error
    except urllib.error.URLError as error:
        if isinstance(error.reason, (socket.timeout, TimeoutError)):
            raise _Timeout() from error
        raise


def _oauth_token(config: dict, timeout: float) -> str:
    key = f"{TOKEN_CACHE_PREFIX}{sha256_hex(f'{_string(config.get('tokenUrl'))}|{_string(config.get('clientId'))}|{_string(config.get('scope'))}')}"
    cached = kv.get(key)
    if isinstance(cached, dict) and (cached.get("expiresAt") or 0) > now_ms() + 30000:
        return cached["token"]
    form = {"grant_type": "client_credentials", "client_id": _string(config.get("clientId")), "client_secret": _string(config.get("clientSecret"))}
    if config.get("scope"):
        form["scope"] = _string(config["scope"])
    status, raw = _fetch(
        str(config.get("tokenUrl")),
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        data=urllib.parse.urlencode(form).encode(),
        timeout=timeout,
    )
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = {}
    if not (200 <= status < 300) or not isinstance(payload, dict) or not payload.get("access_token"):
        raise RuntimeError(f"The token service answered {status}.")
    try:
        lifetime = float(payload.get("expires_in") or 300)
    except (TypeError, ValueError):
        lifetime = 300
    kv.set(key, {"token": payload["access_token"], "expiresAt": now_ms() + int(lifetime * 1000)}, ex=max(1, int(lifetime)))
    return payload["access_token"]


def auth_headers(config: dict, timeout: float) -> dict:
    headers = {"Accept": "application/json"}
    for header in config.get("headers") or []:
        if isinstance(header, dict) and header.get("name"):
            value = header.get("value")
            headers[str(header["name"])] = "" if value is None else _string(value)
    auth = config.get("authType")
    if auth == "apiKey":
        headers[config.get("apiKeyHeader") or "X-API-Key"] = _string(config.get("apiKey", UNDEFINED))
    if auth == "bearer":
        headers["Authorization"] = f"Bearer {_string(config.get('bearerToken', UNDEFINED))}"
    if auth == "basic":
        import base64

        pair = f"{_string(config.get('username', UNDEFINED))}:{_string(config.get('password', UNDEFINED))}"
        headers["Authorization"] = f"Basic {base64.b64encode(pair.encode()).decode()}"
    if auth == "oauth":
        headers["Authorization"] = f"Bearer {_oauth_token(config, timeout)}"
    return headers


def _is_found(config: dict, data: Any) -> bool:
    if not config.get("foundPath"):
        return True
    found_value = config.get("foundValue")
    return _string(read_path(data, config["foundPath"])).lower() == _string("" if found_value is None else found_value).lower()


def _timeout_seconds(config: dict) -> float:
    try:
        seconds = float(config.get("timeoutSeconds") or 0)
    except (TypeError, ValueError):
        seconds = 0
    if seconds != seconds or not seconds:
        seconds = 10
    return min(max(seconds, 1), 60)


def kyc_lookup(config: dict, id_type: str, id_value: str) -> dict:
    started = time.monotonic()

    def done(**result):
        return {"ms": int((time.monotonic() - started) * 1000), "httpStatus": None, **result}

    lookup = (config.get("lookups") or {}).get(id_type)
    if id_type not in KYC_ID_TYPES or not isinstance(lookup, dict) or not lookup.get("enabled") or not lookup.get("path"):
        label = KYC_ID_TYPES.get(id_type, {}).get("label") or id_type
        return done(status="error", error=f"Lookups by {label} aren’t set up.")
    timeout = _timeout_seconds(config)
    try:
        url = request_url(config, lookup["path"], id_value)
        headers = auth_headers(config, timeout)
        post = lookup.get("method") == "POST"
        data = None
        if post:
            headers["Content-Type"] = "application/json"
            data = str(lookup.get("body") or "").replace("{id}", json.dumps(str(id_value), ensure_ascii=False)[1:-1]).encode()
        status, raw = _fetch(url, method="POST" if post else "GET", headers=headers, data=data, timeout=timeout)
    except KycConfigError as error:
        return done(status="error", error=str(error))
    except _Timeout:
        return done(status="error", error="The platform didn’t answer in time.")
    except Exception as error:  # noqa: BLE001 - the platform couldn't be reached
        detail = f" ({error})" if str(error).startswith("The token") else ""
        return done(status="error", error=f"The platform couldn’t be reached{detail}.")

    if status == 404:
        return done(status="not_found", httpStatus=404)
    text = raw.decode("utf-8", errors="replace")
    if len(text) > MAX_BODY_BYTES:
        return done(status="error", httpStatus=status, error="The platform’s answer was too large.")
    if not (200 <= status < 300):
        return done(status="error", httpStatus=status, error=f"The platform answered {status}.")
    try:
        parsed = json.loads(text)
    except ValueError:
        return done(status="error", httpStatus=status, error="The platform’s answer wasn’t JSON.")
    if not _is_found(config, parsed):
        return done(status="not_found", httpStatus=status, raw=parsed)
    record = read_path(parsed, config.get("recordPath"))
    if not isinstance(record, (dict, list)):
        return done(status="not_found", httpStatus=status, raw=parsed)
    form = KYC_ID_TYPES[id_type]["form"]
    mapped = apply_mapping(record, (config.get("mappings") or {}).get(form) or [], form)
    return done(status="found", httpStatus=status, raw=parsed, record=record, values=mapped["values"], contacts=mapped["contacts"])


# ---------------------------------------------------------------------------
# api/_lib/kyc/lookups.js
# ---------------------------------------------------------------------------

LOOKUP_TTL_SECONDS = 30 * 60
_REFERENCE = re.compile(r"[0-9a-f]{48}\Z")


def kyc_availability() -> dict | None:
    config = get_setting("kyc")
    if not config.get("enabled"):
        return None
    lookups = config.get("lookups") or {}
    return {
        kind: bool(isinstance(lookups.get(kind), dict) and lookups[kind].get("enabled") and lookups[kind].get("path"))
        for kind in KYC_ID_TYPES
    }


def look_up_and_keep(id_type: str, id_value: str, *, by: Any = None) -> dict:
    config = get_setting("kyc")
    result = kyc_lookup(config, id_type, id_value)
    if result["status"] == "error":
        # Our own wording and the HTTP status only: the answer may hold personal details.
        report_error("kyc", result["error"], route="customer lookup", detail={"idType": id_type, "httpStatus": result["httpStatus"]})
    entry = {
        "found": result["status"] == "found",
        "failed": result["status"] == "error",
        "idType": id_type,
        "id": id_value,
        "form": KYC_ID_TYPES[id_type]["form"],
        "idField": ID_FIELDS[id_type],
        "values": result.get("values") or {},
        "contacts": result.get("contacts") or {},
        "source": KYC_PRESET_LABELS.get(config.get("preset")) if isinstance(config.get("preset"), str) and config.get("preset") in KYC_PRESET_LABELS else "Custom",
        "by": by,
        "at": js_datetime(now()),
    }
    reference = generate_token()
    kv.set(f"kyc-lookup:{reference}", entry, ex=LOOKUP_TTL_SECONDS)
    return {"reference": reference, "entry": entry}


def get_lookup(reference: Any) -> Any:
    if isinstance(reference, str) and _REFERENCE.match(reference):
        return kv.get(f"kyc-lookup:{reference}")
    return None


def attach_to_draft(draft_id, reference, contact):
    entry = get_lookup(reference)
    if not entry or not draft_id:
        return None
    kv.set(f"kyc-draft:{draft_id}", {**entry, "contact": contact}, ex=7 * 24 * 60 * 60)
    return {"reference": reference, "contact": contact}


def draft_lookup(draft_id):
    return kv.get(f"kyc-draft:{draft_id}") if draft_id else None


def forget_draft_lookup(draft_id):
    return kv.delete(f"kyc-draft:{draft_id}") if draft_id else None


def application_kyc(entry, submitted_id):
    """The lookup as filed, with values only for the ID actually submitted."""
    if not entry:
        return None
    from applications.identity import normalise_id
    same_id = normalise_id(entry.get("id")) == normalise_id(submitted_id)
    return {**{key: entry[key] for key in ("found", "source", "idType", "at") if key in entry},
            "failed": entry.get("failed") or False,
            **({"contact": entry["contact"]} if same_id and "contact" in entry else {} if same_id else {"contact": "none"}),
            "idChanged": not same_id, "contactsOnRecord": masked_contacts(entry),
            **({"values": entry["values"]} if same_id and "values" in entry else {} if same_id else {"values": {}})}


def masked_contacts(entry: dict) -> dict:
    contacts = entry.get("contacts") or {}
    return {"mobile": mask_mobile(contacts.get("mobile")), "email": mask_contact_email(contacts.get("email"))}


def values_for(entry: Any, contact: str, other_contact: Any = None) -> dict:
    other_contact = other_contact if isinstance(other_contact, dict) else {"policy": "none"}
    if not isinstance(entry, dict) or not entry.get("found"):
        return {}
    if contact in ("record", "agent"):
        return entry.get("values")
    if other_contact.get("policy") == "all":
        return entry.get("values")
    if other_contact.get("policy") == "fields":
        fields = other_contact.get("fields") or []
        return {key: value for key, value in (entry.get("values") or {}).items() if key in fields}
    return {}


# ---------------------------------------------------------------------------
# api/_lib/kyc/earlierApplication.js
# ---------------------------------------------------------------------------

SOURCES = {
    "nrc": {"loan_type": "personal", "id_path": ("personalInfo", "nrc")},
    "passport": {"loan_type": "personal", "id_path": ("personalInfo", "passportNumber")},
    "tpin": {"loan_type": "business", "id_path": ("businessInfo", "tpin")},
}
SECTIONS = {
    "personal": {"personalInfo": None, "employmentInfo": ["principalObjectiveOfLoan"]},
    "business": {"businessInfo": ["collateralPledged", "purposeOfLoan"], "directorInfo": None},
}


def _clean(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", (_string(value) if value else "").lower())


def personal_details(loan_type: str, data: Any) -> dict:
    values = {}
    for section, skip in SECTIONS.get(loan_type, {}).items():
        part = data.get(section) if isinstance(data, dict) else None
        for key, value in (part.items() if isinstance(part, dict) else []):
            if (skip and key in skip) or not isinstance(value, str) or not js_trim(value):
                continue
            values[f"{section}.{key}"] = value
    return values


def earlier_application_for(id_type: str, id_value: str) -> dict | None:
    source = SOURCES.get(id_type)
    wanted = _clean(id_value)
    if not source or not wanted or KYC_ID_TYPES.get(id_type, {}).get("form") != source["loan_type"]:
        return None
    section, key = source["id_path"]
    with connection.cursor() as cursor:
        cursor.execute(
            "select data, reference, submitted_at from applications "
            "where loan_type = %s and lower(regexp_replace(coalesce(data->%s->>%s, ''), '[^a-zA-Z0-9]', '', 'g')) = %s "
            "order by submitted_at desc limit 1",
            [source["loan_type"], section, key, wanted],
        )
        found = cursor.fetchone()
    if not found:
        return None
    data, reference, submitted_at = found
    if isinstance(data, str):
        data = json.loads(data)
    return {"reference": reference, "submittedAt": submitted_at, "values": personal_details(source["loan_type"], data)}
