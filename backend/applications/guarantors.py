"""Guarantor validation and filing (src/domain/guarantors.js)."""
import re

from core.security._js import js_string, js_trim, js_truthy
from .products import obj

RELATIONSHIPS = ("Spouse", "Parent", "Sibling", "Other relative", "Employer", "Business partner", "Friend", "Other")
MAX_GUARANTORS = 3


def string(value):
    return js_string(value if js_truthy(value) else "")


def phone(value):
    return re.sub(r"^260", "", re.sub(r"[^0-9]", "", string(value)))


def asks_for_guarantors(product):
    return obj(obj(product).get("guarantors")).get("requirement") in ("optional", "required")


def guarantors_of(data):
    people = obj(data).get("guarantors")
    return [person for person in people if js_truthy(person) and any(js_trim(string(obj(person).get(key))) for key in ("name", "nrc", "phone", "relationship"))] if isinstance(people, list) else []


def guarantor_errors(product, data):
    errors = {}
    requirement = obj(obj(product).get("guarantors")).get("requirement") or "none"
    if requirement == "none":
        return errors
    people = guarantors_of(data)
    if requirement == "required" and not people:
        errors["guarantors"] = "This loan needs a guarantor. Add someone who will repay if you can’t."
    if len(people) > MAX_GUARANTORS:
        errors["guarantors"] = f"Name at most {MAX_GUARANTORS} guarantors."
    for index, person in enumerate(people):
        person = obj(person)
        at = f"guarantors.{index}."
        if len(js_trim(string(person.get("name")))) < 3:
            errors[at + "name"] = "Enter their full name."
        if not re.fullmatch(r"[0-9]{6}/[0-9]{2}/[0-9]", js_trim(string(person.get("nrc")))):
            errors[at + "nrc"] = "Enter their NRC as 123456/78/9."
        if not re.fullmatch(r"[0-9]{9}", phone(person.get("phone"))):
            errors[at + "phone"] = "Enter their 9-digit phone number."
        if person.get("relationship") not in RELATIONSHIPS:
            errors[at + "relationship"] = "Choose how they know you."
        if len(js_trim(string(person.get("address")))) < 3:
            errors[at + "address"] = "Enter where they live."
    return errors


def clean_guarantors(data):
    return [{"name": js_trim(js_string(person.get("name", "undefined")))[:120], "nrc": js_trim(js_string(person.get("nrc", "undefined"))),
             "phone": phone(person.get("phone", "undefined")), "email": js_trim(string(person.get("email")))[:200],
             **({"relationship": person["relationship"]} if "relationship" in person else {}), "address": js_trim(js_string(person.get("address", "undefined")))[:300]} for person in guarantors_of(data)]


def describe_guarantors(data):
    return "; ".join(f"{js_trim(string(person.get('name')))} (NRC {js_trim(string(person.get('nrc')))}, {string(person.get('relationship')).lower()})" for person in guarantors_of(data))
