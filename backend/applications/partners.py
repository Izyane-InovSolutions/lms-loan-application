"""Pre-approval vocabulary and staff CSV parsing (src/config/partners.js)."""
import datetime as dt
import re

from core.security._js import js_string, js_trim, js_truthy
from .products import obj

ACTIVE_STAGES = ("prescreen", "partner", "issue")
HELD_STAGES = ("prescreen", "partner")
PARTNER_DOCUMENT_SLOTS = ("nrcCopy", "passportCopy", "passportPhoto", "payslips")
STAFF_LIST_MAX_ROWS = 20000
HEADERS = {"nrc": ("nrc", "nrc number", "nrc_number", "national id"),
           "employeeNumber": ("employee_number", "employee number", "employee no", "employee no.", "staff number", "staff_number", "man number", "man_number"),
           "name": ("name", "full name", "full_name", "employee name")}


def on_pre_approval_route(application):
    return obj(obj(application).get("preApproval")).get("stage") in ACTIVE_STAGES


def held_for_partner(application):
    return obj(application).get("status") == "submitted" and obj(obj(application).get("preApproval")).get("stage") in HELD_STAGES


def may_act_on_held_case(user):
    return obj(user).get("role") == "admin"


def held_reason(application):
    info = obj(obj(application).get("preApproval"))
    partner = info.get("partnerName") or "the partner"
    return f"This pre-approved application is still being pre-screened, then goes to {partner} to confirm employment. Until {partner} answers, only their staff or a system administrator can act on it." if info.get("stage") == "prescreen" else f"Waiting for {partner} to confirm the applicant works there. Until they answer, only their staff or a system administrator can act on this case."


def normalise_nrc(value):
    return re.sub(r"\s+", "", js_string("" if value is None else value))


def is_nrc(value):
    return bool(re.fullmatch(r"[0-9]{6}/[0-9]{2}/[0-9]", normalise_nrc(value)))


def day(today=None):
    return (today or dt.datetime.now()).strftime("%Y-%m-%d")


def partner_active(partner, today=None):
    partner = obj(partner)
    return js_truthy(partner.get("active")) and js_truthy(partner.get("mouEndsOn")) and partner["mouEndsOn"] >= day(today)


def partner_inactive_reason(partner, today=None):
    if not js_truthy(partner):
        return "The partner set on the product no longer exists."
    if not js_truthy(partner.get("active")):
        return f"{partner.get('name', 'undefined')} is paused."
    if not js_truthy(partner.get("mouEndsOn")) or partner["mouEndsOn"] < day(today):
        return f"The {partner.get('name', 'undefined')} MoU has ended."
    return None


def split_line(line):
    # Node deliberately splits physical lines before CSV cells. Keep that behavior,
    # including its permissive unmatched quotes and semicolon separators.
    cells, cell, quoted, index = [], "", False, 0
    while index < len(line):
        char = line[index]
        if quoted:
            if char == '"' and index + 1 < len(line) and line[index + 1] == '"':
                cell += '"'
                index += 1
            elif char == '"':
                quoted = False
            else:
                cell += char
        elif char == '"':
            quoted = True
        elif char in ",;":
            cells.append(cell)
            cell = ""
        else:
            cell += char
        index += 1
    return [js_trim(entry) for entry in cells + [cell]]


def parse_staff_csv(value):
    text = js_string("" if value is None else value)
    lines = re.sub(r"^\ufeff", "", text).split("\n")
    lines = [line[:-1] if line.endswith("\r") else line for line in lines]
    header = [cell.lower() for cell in split_line(lines[0] or "")]
    at = {key: next((index for index, cell in enumerate(header) if cell in names), -1) for key, names in HEADERS.items()}
    if at["nrc"] < 0:
        return {"rows": [], "errors": [], "missingHeader": True}
    rows, errors, seen = [], [], set()
    for index, line in enumerate(lines[1:]):
        if not js_trim(line):
            continue
        cells = split_line(line)
        nrc = normalise_nrc(cells[at["nrc"]] if at["nrc"] < len(cells) else None)
        if not is_nrc(nrc):
            errors.append(index + 2)
            continue
        if nrc in seen:
            continue
        seen.add(nrc)
        def optional(key, limit):
            position = at[key]
            return cells[position][:limit] or None if 0 <= position < len(cells) else None
        rows.append({"nrc": nrc, "employeeNumber": optional("employeeNumber", 40), "name": optional("name", 120)})
    return {"rows": rows, "errors": errors, "missingHeader": False}
