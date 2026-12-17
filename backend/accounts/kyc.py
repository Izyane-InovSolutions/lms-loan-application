"""Looking a customer up on the institution's platform as an application starts
(api/_handlers/kyc.js).

    POST /kyc/lookup           { idType, id }: public. Whether there is a record and the masked
                               contacts on it; the record stays on the server until a code is confirmed.
    POST /kyc/lookup/assisted  { idType, id }: agents (applications.assist): the values at once,
                               audited; with nobody on the records, the latest application with that ID.
"""

from __future__ import annotations

from typing import Any

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.rbac import require_user
from core.security._js import js_string
from core.security.ratelimit import ip_of, rate_key, under_limit
from core.settings_store import get_setting

from .inputs import field, text
from .kyc_lib import KYC_ID_TYPES, clean_kyc_id, earlier_application_for, kyc_availability, look_up_and_keep, masked_contacts


def _key(value: Any) -> str:
    """A property key as JS coerces it (`Object.hasOwn(obj, null)` looks up "null")."""
    return value if isinstance(value, str) else js_string(value)


def _read_request(request) -> tuple[str, str]:
    available = kyc_availability()
    id_type = field(request, "idType")
    key = _key(id_type)
    if not available or key not in KYC_ID_TYPES or not available.get(key):
        fail(404, "Customer lookups aren’t available.", "kyc_off")
    id_value = clean_kyc_id(id_type, text(field(request, "id"), 40))
    if not id_value:
        message = (
            "Enter your NRC as 123456/78/9."
            if id_type == "nrc"
            else "Enter the 10-digit TPIN."
            if id_type == "tpin"
            else "Enter your passport number: 6 to 12 letters and numbers."
        )
        fail(400, message, "invalid_id")
    return id_type, id_value


@documented("POST", "/api/v1/kyc/lookup")
def lookup(request):
    id_type, id_value = _read_request(request)
    limits = get_setting("kyc")["limits"]
    if not under_limit(rate_key("kyc-lookup-ip", ip_of(request)), limits["perIpPerHour"], 60 * 60) or not under_limit(
        rate_key("kyc-lookup-id", f"{id_type}:{id_value}"), limits["perIdPerHour"], 60 * 60
    ):
        fail(429, "Too many lookups. Please try again later, or fill the form in yourself.", "rate_limited")
    kept = look_up_and_keep(id_type, id_value)
    entry = kept["entry"]
    other_contact = get_setting("kyc")["otherContact"]
    contacts = masked_contacts(entry)
    # A record no code can reach (no contact on it) is treated as no record.
    reachable = bool(entry["found"] and (contacts["mobile"] or contacts["email"]))
    answer = {"found": reachable, "reference": kept["reference"], "id": id_value}
    if reachable:
        answer.update(contacts=contacts, otherContactAllowed=other_contact.get("policy") != "refuse")
    return answer


@documented("POST", "/api/v1/kyc/lookup/assisted")
def assisted_lookup(request):
    actor = require_user(request, permission="applications.assist")
    id_type, id_value = _read_request(request)
    kept = look_up_and_keep(id_type, id_value, by=actor["id"])
    entry = kept["entry"]
    earlier = None if entry["found"] else earlier_application_for(id_type, id_value)
    source = "records" if entry["found"] else ("application" if earlier else None)
    detail = {"idType": id_type, "found": entry["found"], "failed": entry["failed"]}
    if earlier:
        detail["fromApplication"] = earlier["reference"]
    record_audit(
        request=request,
        actor=actor,
        action="kyc.looked_up",
        entity_type="customer",
        entity_id=f"{id_type}:{id_value[-4:]}",
        detail=detail,
    )
    answer = {
        "found": bool(source),
        "failed": entry["failed"],
        "from": source,
        "reference": kept["reference"],
        "id": id_value,
        "idField": entry["idField"],
        "values": entry["values"] if entry["found"] else ((earlier or {}).get("values") or {}),
    }
    if earlier:
        answer["application"] = {"reference": earlier["reference"], "submittedAt": earlier["submittedAt"]}
    return answer


ROUTES = [
    ("POST", "/kyc/lookup", lookup),
    ("POST", "/kyc/lookup/assisted", assisted_lookup),
]

__all__ = ["ROUTES", "body"]
