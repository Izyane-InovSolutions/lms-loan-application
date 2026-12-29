"""Versioned document wording, shared merge fields and read-only template descriptions."""
import functools
import json
from pathlib import Path
import re

from django.db import connection, transaction

from core.json import dumps
from core.security._js import js_string, js_trim, js_truthy, _JS_WHITESPACE
from core.settings_store import merge_deep, setting_default
from staff.db import execute, fetch_all, fetch_one, now

COLUMNS = '''id, kind, version, status, source, title, body, pdf_pathname AS "pdfPathname", pdf_url AS "pdfUrl",
    pdf_filename AS "pdfFilename", fields, created_by AS "createdBy", published_by AS "publishedBy",
    published_at AS "publishedAt", created_at AS "createdAt", updated_at AS "updatedAt"'''
PLACEHOLDER = re.compile(r"\{\{" + "[" + re.escape(_JS_WHITESPACE) + r"]*([a-zA-Z0-9_ ]+?)[" + re.escape(_JS_WHITESPACE) + r"]*\}\}")


@functools.lru_cache(maxsize=1)
def vocabulary():
    return json.loads(Path(__file__).with_name("template-vocabulary.json").read_text(encoding="utf-8"))


def field_key_for(value):
    raw = js_string(value) if js_truthy(value) else ""
    return re.sub(r"[^a-z0-9]+", "_", js_trim(re.sub(r"[{}]", "", raw)).lower()).strip("_")


def unknown_placeholders(value):
    known = {field["key"] for field in vocabulary()["fields"]} | {vocabulary()["signatureField"]}
    keys = dict.fromkeys(field_key_for(match[1]) for match in PLACEHOLDER.finditer(js_string(value) if js_truthy(value) else ""))
    return [key for key in keys if key not in known]


def fill_placeholders(value, values):
    def replace(match):
        key = field_key_for(match[1])
        if key not in values:
            return match[0]
        value = "" if values[key] is None else js_string(values[key])
        return value if key in ("conditions", "charges", "repayment_schedule") else re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", value)
    return PLACEHOLDER.sub(replace, js_string(value) if js_truthy(value) else "")


def document_kinds(*, include_retired=False, db=None):
    built_in = [{"key": key, **kind, "requiresSignature": True, "builtIn": True, "retired": False} for key, kind in vocabulary()["kinds"].items()]
    row = fetch_one("SELECT value FROM settings WHERE key = 'documents'", db=db)
    value = merge_deep(setting_default("documents"), row["value"] if row else {})
    custom = [{"key": kind.get("key"), "label": kind.get("label"), "description": kind.get("description") or "",
               "requiresSignature": js_truthy(kind.get("requiresSignature")), "acceptsOffer": js_truthy(kind.get("acceptsOffer")), "builtIn": False, "retired": js_truthy(kind.get("retired"))} for kind in value.get("kinds", [])]
    return [kind for kind in [*built_in, *custom] if include_retired or not kind["retired"]]


def starter_template(meta):
    label = meta["label"]
    ending = "## Signature\nPlease sign below.\n\n{{customer_signature}}" if js_truthy(meta.get("requiresSignature")) else "Yours sincerely,\n\nFor {{lender_name}}"
    return {"title": label, "body": "{{today}}\n\n{{customer_name}}\n{{company_name}}\n{{customer_address}}\n\nReference: {{reference}}\n\nDear {{customer_name}},\n\n"
            + f"Replace this with the wording of the {js_string(label).lower()}. Use the fields on the right to fill in details from the application.\n\n" + ending}


def placeholder_for(meta):
    return vocabulary()["placeholders"].get(meta["key"]) or starter_template(meta)


def describe(template, kind):
    if template is None:
        return None
    known = {entry["key"] for entry in vocabulary()["fields"]}
    signature = vocabulary()["signatureField"]
    return {**{key: value for key, value in template.items() if key not in ("pdfPathname", "pdfUrl")},
            "placeholder": template["source"] == "text" and template["body"] == placeholder_for(kind)["body"],
            "unknownPlaceholders": unknown_placeholders(template["title"] + "\n" + template["body"]) if template["source"] == "text" else [],
            "recognisedFields": [name for name in template["fields"] if field_key_for(name) in known or field_key_for(name) == signature],
            "otherFields": [name for name in template["fields"] if field_key_for(name) not in known and field_key_for(name) != signature],
            "hasSignatureField": any(field_key_for(name) == signature for name in template["fields"])}


def published(kind, *, db=None):
    result = fetch_one(f"SELECT {COLUMNS} FROM document_templates WHERE kind = %s AND status = 'published' ORDER BY version DESC LIMIT 1", [kind], db=db)
    if result is None:
        raise RuntimeError("Template defaults are missing. Run manage.py migrate or ensure_defaults.")
    return result


def draft(kind):
    return fetch_one(f"SELECT {COLUMNS} FROM document_templates WHERE kind = %s AND version = 0 LIMIT 1", [kind])


def history(kind):
    return fetch_all('''SELECT id, version, status, source, title, published_at AS "publishedAt" FROM document_templates
        WHERE kind = %s AND status <> 'draft' ORDER BY version DESC''', [kind])


def save_draft(kind, values, actor):
    existing = draft(kind)
    pdf = values["source"] == "pdf"
    row = {"title": values["title"], "source": values["source"], "body": None if pdf else values["body"],
           "pdf_pathname": values.get("pdfPathname") if pdf else None, "pdf_url": values.get("pdfUrl") if pdf else None,
           "pdf_filename": values.get("pdfFilename") if pdf else None, "fields": dumps(values.get("fields") or [] if pdf else [])}
    if existing:
        setters = ", ".join(f"{key} = %s" + ("::jsonb" if key == "fields" else "") for key in row)
        return fetch_one(f"UPDATE document_templates SET {setters}, updated_at = %s WHERE id = %s RETURNING {COLUMNS}", [*row.values(), now(), existing["id"]])
    columns = ", ".join(row)
    params = ", ".join("%s::jsonb" if key == "fields" else "%s" for key in row)
    return fetch_one(f"INSERT INTO document_templates (kind, version, status, created_by, {columns}) VALUES (%s, 0, 'draft', %s, {params}) RETURNING {COLUMNS}", [kind, (actor or {}).get("id"), *row.values()])


def discard_draft(kind):
    return fetch_one(f"DELETE FROM document_templates WHERE kind = %s AND status = 'draft' RETURNING {COLUMNS}", [kind])


def publish_draft(kind, actor):
    published(kind)
    with transaction.atomic():
        execute("LOCK TABLE document_templates IN SHARE ROW EXCLUSIVE MODE")
        existing = draft(kind)
        if not existing:
            return None
        version = fetch_one("SELECT coalesce(max(version), 0)::int AS max FROM document_templates WHERE kind = %s", [kind])["max"] + 1
        stamp = now()
        execute("UPDATE document_templates SET status = 'retired', updated_at = %s WHERE kind = %s AND status = 'published'", [stamp, kind])
        return fetch_one(f"UPDATE document_templates SET status = 'published', version = %s, published_by = %s, published_at = %s, updated_at = %s WHERE id = %s RETURNING {COLUMNS}", [version, (actor or {}).get("id"), stamp, stamp, existing["id"]])


def prepare_templates(db=None):
    """Create/upgrade default wording during setup or document-kind saves (#3)."""
    db = db if db is not None else connection
    with transaction.atomic(using=db.alias):
        execute("LOCK TABLE document_templates IN SHARE ROW EXCLUSIVE MODE", db=db)
        for kind in document_kinds(include_retired=True, db=db):
            current = fetch_one(f"SELECT {COLUMNS} FROM document_templates WHERE kind = %s AND status = 'published' ORDER BY version DESC LIMIT 1", [kind["key"]], db=db)
            older = vocabulary()["earlierBodies"].get(kind["key"], [])
            if current and not (current["source"] == "text" and current["body"] in older):
                continue
            version = 1
            if current:
                execute("UPDATE document_templates SET status = 'retired', updated_at = %s WHERE id = %s", [now(), current["id"]], db=db)
                version = fetch_one("SELECT coalesce(max(version), 0)::int AS max FROM document_templates WHERE kind = %s", [kind["key"]], db=db)["max"] + 1
            wording = placeholder_for(kind)
            execute("INSERT INTO document_templates (kind, version, status, source, title, body, published_at) VALUES (%s, %s, 'published', 'text', %s, %s, %s)", [kind["key"], version, wording["title"], wording["body"], now()], db=db)
