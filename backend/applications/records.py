"""Case rows and timeline writes on the existing Drizzle tables."""
import datetime as dt
from decimal import Decimal

from core.http import fail
from core.json import camelize, dumps
from core.security._js import js_truthy
from staff.db import execute, fetch_one, is_uuid
from workflow.runtime import case_workflow, require_holds_case, works_on_stage
from .visibility import scope_for
from .partners import held_for_partner, may_act_on_held_case


def application_row(row):
    return {key: float(value) if isinstance(value, Decimal) else value for key, value in camelize(row).items()} if row else None


def find_application(id):
    return application_row(fetch_one("SELECT * FROM applications WHERE id = %s", [id])) if is_uuid(id) else None


def find_visible_application(viewer, id, *, change=False, hold=None):
    if not is_uuid(id):
        fail(404, "Application not found.", "not_found")
    scope, params = scope_for(viewer)
    row = application_row(fetch_one(f"SELECT * FROM applications WHERE id = %s AND ({scope}) LIMIT 1", [id, *params]))
    if not row:
        fail(404, "Application not found.", "not_found")
    if change and viewer.get("role") not in ("admin", "customer"):
        located = case_workflow(row)
        if not works_on_stage(viewer, located["state"], located["flow"]["definition"]):
            fail(403, "This case is at a stage your role doesn’t work on.", "read_only")
        if (change if hold is None else hold) and not (held_for_partner(row) and not may_act_on_held_case(viewer)):
            require_holds_case(viewer, row, located["state"])
    return row


def add_event(*, application_id, actor=None, type, from_status=None, to_status=None, message=None, detail=None, visible_to_customer=False):
    execute('''INSERT INTO application_events (application_id, actor_id, actor_label, type, from_status, to_status, message, detail, visible_to_customer)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)''', [application_id, (actor or {}).get("id"), actor["name"] if actor else "System", type, from_status, to_status, message, dumps(detail if detail is not None else {}), visible_to_customer])


def next_reference():
    number = fetch_one("SELECT nextval('application_reference_seq') AS n")["n"]
    return f"LOS-{dt.datetime.now().year}-{number:06d}"
