"""Advisory taxpayer verification; merges with concurrent officer checklist changes."""
import re

from core.json import dumps
from core.security._js import iso_string, js_string, js_trim, js_truthy
from staff.db import execute, fetch_all, now
from .document_checks import companies_match, names_match
from .documents import current_documents
from .products import obj
from .records import add_event, application_row, find_application
from .zra import ZraClient, ZraError, get_config, missing_config


def digits(value):
    return re.sub(r"[^0-9]", "", js_string(value if js_truthy(value) else ""))


def identifier_for(application):
    data = obj(application.get("data"))
    if application["loanType"] == "personal":
        personal = obj(data.get("personalInfo"))
        for key, kind in (("nrc", "NRC"), ("passportNumber", "PASSPORT")):
            value = personal.get(key)
            if isinstance(value, str) and js_trim(value):
                return {"lookupType": kind, "lookupValue": js_trim(value)}
        return None
    tpin = digits(obj(data.get("businessInfo")).get("tpin"))
    return {"lookupType": "TPIN", "lookupValue": tpin} if tpin else None


def declared_name(application):
    data = obj(application.get("data"))
    if application["loanType"] == "business":
        return obj(data.get("businessInfo")).get("companyName") or application.get("companyName") or ""
    personal = obj(data.get("personalInfo"))
    return " ".join(js_string(personal[key]) for key in ("firstName", "middleName", "surname") if js_truthy(personal.get(key))) or application.get("applicantName")


def message(value):
    if value["status"] == "verified":
        return f"ZRA verified the {value['lookupType']} (TPIN {value['tpin']}, {value['name']})"
    if value["status"] == "mismatch":
        differences = ([] if value.get("nameMatches") else ["the name differs from the application"]) + (["the TPIN on the documents differs"] if value.get("documentMismatches") else [])
        return f"ZRA found {value['name']} (TPIN {value['tpin']}), but {' and '.join(differences)}"
    if value["status"] == "not_found":
        return f"ZRA has no taxpayer with this {value['lookupType']}"
    return "The ZRA check could not run; verify the taxpayer manually"


def verify_application(application_id, *, client_factory=ZraClient):
    config = get_config()["config"]
    if missing_config(config):
        return None
    application = find_application(application_id)
    identifier = identifier_for(application) if application else None
    if not identifier:
        return None
    try:
        lookup = client_factory(config).lookup(identifier["lookupType"], identifier["lookupValue"])
        if not lookup["found"]:
            result = {"status": "not_found"}
        else:
            taxpayer = lookup["taxpayer"]
            name_matches = (companies_match if application["loanType"] == "business" else names_match)(declared_name(application), taxpayer["name"])
            documents = current_documents([application_row(row) for row in fetch_all("SELECT * FROM application_documents WHERE application_id=%s", [application_id])])
            printed = [{"slot": document["slot"], "label": document["label"], "tpin": obj(obj(document.get("aiAnalysis")).get("extracted")).get("tpinNumber")} for document in documents]
            mismatches = [document for document in printed if js_truthy(document["tpin"]) and digits(document["tpin"]) != digits(taxpayer["tpin"])]
            result = {"status": "verified" if name_matches and not mismatches else "mismatch", "tpin": taxpayer["tpin"], "name": taxpayer["name"], "nameMatches": name_matches, "documentMismatches": mismatches}
    except ZraError as error:
        result = {"status": "unavailable", "reason": error.code}
    stored = {**result, "lookupType": identifier["lookupType"], "at": iso_string(now())}
    execute("UPDATE applications SET checks=coalesce(checks,'{}'::jsonb) || %s::jsonb WHERE id=%s", [dumps({"zra": stored}), application_id])
    add_event(application_id=application_id, type="zra", message=message(stored), detail={"status": stored["status"], "lookupType": stored["lookupType"]})
    return stored
