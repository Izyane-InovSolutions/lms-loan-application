"""Cross-application ID/contact checks (api/_lib/identityFlags.js)."""
import re

from core.security._js import js_string, js_trim, js_truthy
from staff.db import fetch_all
from .applicant_rules import is_zambian
from .products import obj

ID_SQL = """CASE WHEN loan_type = 'business' THEN
    CASE WHEN coalesce(data->'directorInfo'->>'applicantNationality', '') IN ('', 'Zambia')
      THEN lower(regexp_replace(coalesce(data->'directorInfo'->>'applicantNrc', ''), '[^a-zA-Z0-9]', '', 'g'))
      ELSE lower(regexp_replace(coalesce(data->'directorInfo'->>'applicantPassportNumber', ''), '[^a-zA-Z0-9]', '', 'g')) END
    ELSE CASE WHEN coalesce(data->'employmentInfo'->>'nationality', '') IN ('', 'Zambia')
      THEN lower(regexp_replace(coalesce(data->'personalInfo'->>'nrc', ''), '[^a-zA-Z0-9]', '', 'g'))
      ELSE lower(regexp_replace(coalesce(data->'personalInfo'->>'passportNumber', ''), '[^a-zA-Z0-9]', '', 'g')) END END"""
PHONE_SQL = "right(regexp_replace(coalesce(applicant_phone, ''), '[^0-9]', '', 'g'), 9)"
COLUMNS = 'id, reference, applicant_email AS email, applicant_phone AS phone, contact_verification AS "contactVerification"'


def string(value):
    return js_string(value if js_truthy(value) else "")


def normalise_id(value):
    return re.sub(r"[^a-z0-9]", "", string(value).lower())


def phone_key(value):
    digits = re.sub(r"[^0-9]", "", string(value))
    return digits[-9:] if len(digits) >= 9 else ""


def applicant_id(loan_type, data):
    data, business = obj(data), loan_type == "business"
    source = obj(data.get("directorInfo" if business else "personalInfo"))
    nationality = source.get("applicantNationality") if business else obj(data.get("employmentInfo")).get("nationality")
    field = ("applicantNrc" if business else "nrc") if is_zambian(nationality) else "applicantPassportNumber" if business else "passportNumber"
    return normalise_id(source.get(field))


def mask_email(email):
    parts = string(email).split("@")
    return f"{parts[0][0]}…@{parts[1]}" if len(parts) > 1 and parts[0] and parts[1] else "…"


def mask_phone(phone):
    key = phone_key(phone)
    return f"+260 {key[0]}…{key[-3:]}" if key else "…"


def mask_id(id):
    return "…" + js_string(id)[-4:] if js_truthy(id) else "…"


def verified_with(row, channel, value):
    verification = obj(row.get("contactVerification"))
    return verification.get("channel") == channel and (verification.get("value") == value if channel == "email" else phone_key(verification.get("value")) == phone_key(value))


def identity_flags(*, loan_type, data, email, phone):
    id, mail, tel = applicant_id(loan_type, data), js_trim(string(email)).lower(), phone_key(phone)
    flags = []
    if id:
        rows = fetch_all(f"SELECT {COLUMNS} FROM applications WHERE ({ID_SQL}) = %s AND (lower(applicant_email) <> %s OR (%s <> '' AND {PHONE_SQL} <> '' AND {PHONE_SQL} <> %s)) ORDER BY submitted_at DESC LIMIT 5", [id, mail, tel, tel])
        for row in rows:
            other_email = row["email"].lower() != mail if row.get("email") is not None else True
            channel = "email" if other_email else "phone"
            flags.append({"kind": "id_other_contact", "applicationId": row["id"], "reference": row["reference"], "contact": mask_email(row["email"]) if other_email else mask_phone(row["phone"]), "channel": channel, "verified": verified_with(row, channel, row["email"].lower() if other_email and row.get("email") else row.get("phone"))})
    if mail or tel:
        condition = f"(lower(applicant_email) = %s OR {PHONE_SQL} = %s)" if tel else "lower(applicant_email) = %s"
        params = [mail, tel] if tel else [mail]
        rows = fetch_all(f'''SELECT {COLUMNS}, ({ID_SQL}) AS "otherId" FROM applications WHERE {condition} AND ({ID_SQL}) <> '' AND ({ID_SQL}) <> %s ORDER BY submitted_at DESC LIMIT 5''', [*params, id])
        for row in rows:
            by_email = row["email"].lower() == mail if row.get("email") is not None else False
            channel = "email" if by_email else "phone"
            flags.append({"kind": "contact_other_id", "applicationId": row["id"], "reference": row["reference"], "id": mask_id(row["otherId"]), "channel": channel, "contact": mask_email(row["email"]) if by_email else mask_phone(row["phone"]), "verified": verified_with(row, channel, mail if by_email else row["phone"])})
    return flags[:5]


def describe_flags(flags):
    return "; ".join((f"this ID was used on {flag['reference']} with {'the email' if flag['channel'] == 'email' else 'the phone'} {flag['contact']}" if flag["kind"] == "id_other_contact" else f"this {'email' if flag['channel'] == 'email' else 'phone'} was used on {flag['reference']} with the ID {flag['id']}") + (" (verified)" if js_truthy(flag.get("verified")) else "") for flag in flags)
