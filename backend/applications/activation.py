"""Switching loan buyouts on, and the checks that have to pass first (docs/loan-buyouts.md).

Node has none of these rules, so a case that settles other loans is safe only while Django answers every route that
can file, move, book or pay out an application, and runs the background work. This asks rather than assumes: it
calls the workspace's own public address, route by route, with a question only this deployment can answer
(core/middleware.py ProbeMiddleware). Anything not confirmed keeps the feature off. While it is on, the scheduled
check asks again, and suspends it if another backend has started answering. Nobody but a person switches it back on."""
import concurrent.futures
import datetime as dt
import logging
import os
import re
import secrets
import urllib.error
import urllib.request

from django.conf import settings
from django.db import transaction

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.kv import kv
from core.middleware import PROBE_HEADER, probe_signature
from core.rbac import require_user
from core.routing import standalone_router, v1_router
from core.security._js import iso_string
from core.settings_store import get_setting, set_setting
from staff.db import fetch_all, now
from staff.inputs import text
from staff.notify import credit_staff_ids, notify_users
from .lms import get_lms
from .loan_policy import PURPOSE_KEYS, SETTING, approved, get_policy, overview, saved_version, switched_on
from .products import build_products

log = logging.getLogger(__name__)
TRIGGERS = {"los_obligations_guard": 1, "los_added_only": 2, "los_payment_fixed": 1, "los_policy_fixed": 1}
BEAT_KEY, BEAT_SECONDS = "los:obligations:scheduled", 2 * 60 * 60
SAMPLE_ID = "00000000-0000-4000-8000-000000000000"


# ---------------------------------------------------------------------------
# Who answers each route
# ---------------------------------------------------------------------------


def probe_paths():
    """One address for every kind of route: each first part of a path, and each thing done to one application. The
    edge splits traffic by these (deploy/docker/Caddyfile.edge, deploy/linux/los-routes.conf). The cron address is
    left out, as the https proxy hides it from outside: `node_ran_lately` covers background work."""
    found = {}
    for router in (v1_router(), standalone_router()):
        for route in (route for route in router.routes if not route.path.startswith("/api/cron/")):
            path = re.sub(r"\{[^}]+\}", SAMPLE_ID, route.path)
            parts = path.strip("/").split("/")
            kind = tuple(part for part in parts[:6] if part != SAMPLE_ID)
            found.setdefault(kind, path)
    return sorted(found.values())


def probe_base():
    """Where the routes are tried. LOS_PROBE_URL is for a server that can't reach its own public address: it must
    still be the edge that splits the traffic, never this process."""
    return (os.environ.get("LOS_PROBE_URL", "").strip() or settings.APP_URL or "").rstrip("/")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)  # one for every question: each new one reads the certificate store again


def ask(base, path):
    """`django` when this deployment answered, `other` when something else did, or None when nothing could be asked."""
    nonce = secrets.token_hex(16)
    request = urllib.request.Request(base + path, headers={PROBE_HEADER: nonce, "User-Agent": "los-activation-check"})
    try:
        answer = OPENER.open(request, timeout=8)
    except urllib.error.HTTPError as error:
        answer = error
    except (OSError, ValueError):
        return None
    with answer:
        if answer.code in (429, 502, 503, 504):
            return None  # the edge, not a backend
        return "django" if secrets.compare_digest(answer.headers.get(PROBE_HEADER) or "", probe_signature(nonce)) else "other"


def ask_every_route():
    base, paths = probe_base(), probe_paths()
    if not base.startswith(("http://", "https://")):
        return {"asked": 0, "other": [], "unanswered": paths}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        answers = dict(zip(paths, pool.map(lambda path: ask(base, path), paths)))
    return {"asked": len(paths), "other": [path for path, answer in answers.items() if answer == "other"], "unanswered": [path for path, answer in answers.items() if answer is None]}


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------


def check(key, label, ok, detail, *, blocking=True):
    return {"key": key, "label": label, "ok": bool(ok), "blocking": blocking, "detail": detail}


def routes_check():
    found = ask_every_route()
    listed = lambda paths: ", ".join(path.replace(SAMPLE_ID, ":id") for path in paths[:6]) + (f" and {len(paths) - 6} more" if len(paths) > 6 else "")  # noqa: E731
    if found["other"]:
        detail = "Another backend, or a page in front of this one, answers: " + listed(found["other"]) + "."
    elif found["unanswered"]:
        detail = "Couldn’t be confirmed: " + listed(found["unanswered"]) + ". Set APP_URL, or LOS_PROBE_URL where the server can’t reach its own public address."
    else:
        detail = f"This backend answers all {found['asked']} kinds of route."
    return {**check("routes", "Every route is served by this backend", not found["other"] and not found["unanswered"], detail), "other": found["other"], "unanswered": found["unanswered"]}


def database_check():
    rows = fetch_all("SELECT tgname AS name, count(*)::int AS found FROM pg_trigger WHERE tgname=ANY(%s) AND tgenabled<>'D' GROUP BY 1", [list(TRIGGERS)])
    missing = [name for name, wanted in TRIGGERS.items() if not any(row["name"] == name and row["found"] >= wanted for row in rows)]
    return check("database", "The database keeps its own checks", not missing, f"Missing or switched off: {', '.join(missing)}. Run the migrations." if missing else "The approval, payout and history checks are in place.")


def node_ran_lately():
    """Node claims each day's maintenance without a `source` (staff/scheduler.py), so a claim of its own gives it away."""
    claims = [kv.get(f"los:cron:daily:{(now() - dt.timedelta(days=ago)).date().isoformat()}") for ago in (-1, 0, 1)]
    return any(claim is not None and (not isinstance(claim, dict) or "source" not in claim) for claim in claims)


def background_checks():
    yield check("nodeJobs", "The other backend runs no background work", not node_ran_lately(), "The previous backend ran the daily maintenance in the last two days. Stop its scheduler or cron job first." if node_ran_lately() else "No sign of it in the last two days.")
    if getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
        yield check("worker", "Background work runs", True, "Background work runs inside each request in this environment.")
        return
    from celery import current_app
    try:
        workers = len(current_app.control.ping(timeout=2) or [])
    except Exception:  # noqa: BLE001 - no broker is an answer too
        workers = 0
    yield check("worker", "Background work runs", workers, f"{workers} worker{'' if workers == 1 else 's'} answered." if workers else "No worker answered. Start the worker service.")
    beat = kv.get(BEAT_KEY)
    yield check("schedule", "Scheduled checks run", beat, f"Last ran {beat}." if beat else "The scheduled check hasn’t run in the last two hours. Start the beat service.")


def people_check():
    counts = {permission: len(credit_staff_ids(permission=permission)) for permission in ("obligations.verify", "cases.decide", "cases.disburse")}
    short = [words for permission, least, words in (("obligations.verify", 1, "somebody who can verify settlement figures and letters"), ("cases.decide", 1, "somebody who can approve"), ("cases.disburse", 2, "two people who can pay out, as one starts a payment and another confirms it"))
        if counts[permission] < least]
    return check("people", "Enough people for the separate steps", not short, "Missing: " + "; ".join(short) + ". Set this under Team and Roles." if short else "Verifying, approving and paying can each be done by a different person.")


def policy_check(policy):
    version = saved_version("current")
    done = approved(version)
    return check("policy", "The rules are approved", done, f"Version {version['version']}, approved by {version['decidedByName']}." if done else "Save the rules and have somebody else approve them. The starting values were never approved by anybody.")


def lms_checks(policy):
    methods = [key for key in ("loansMethod", "balanceMethod") if policy["lms"][key]]
    try:
        connected = bool(get_lms())
    except RuntimeError:
        connected = False
    if methods or policy["lms"]["bookBeforeTopUp"] == "always" and not policy["lms"]["manualBooking"]:
        yield check("lms", "The LMS is connected", connected, "Connected." if connected else "The rules read from or book in the LMS, but none is connected.")
    if not connected or not policy["lms"]["balanceMethod"]:
        yield check("lmsManual", "Balances of your own loans come from the LMS", False, "They don’t yet: an officer records what the LMS shows and somebody else verifies it.", blocking=False)


def readiness():
    """Every check, the slow ones last. The feature can be switched on when no blocking one fails."""
    policy = get_policy()
    products = {product["id"] for product in build_products(get_setting("products")) if product["enabled"]}
    offered = [key for key in PURPOSE_KEYS if policy["purposes"][key]["enabled"] and (not policy["purposes"][key]["products"] or products & set(policy["purposes"][key]["products"]))]
    checks = [policy_check(policy), check("purposes", "At least one purpose is offered", offered, f"{len(offered)} of {len(PURPOSE_KEYS)} purposes are offered." if offered else "Every purpose is off, or its products are."),
        people_check(), *lms_checks(policy), database_check(), *background_checks(), routes_check()]
    return {"ready": all(entry["ok"] for entry in checks if entry["blocking"]), "checks": checks, "checkedAt": iso_string(now())}


# ---------------------------------------------------------------------------
# On, off and suspended
# ---------------------------------------------------------------------------


@documented("GET", "/api/v1/settings/loanPurposes/readiness")
def read_readiness(request):
    require_user(request, permission="settings.manage")
    return readiness()


@documented("POST", "/api/v1/settings/loanPurposes/activation")
def activate(request):
    """Off is always possible and takes effect at once. On runs every check again and refuses if one fails."""
    actor, value = require_user(request, permission="settings.manage"), body(request)
    wanted, why = value.get("enabled"), text(value.get("note"), 1000)
    if not isinstance(wanted, bool):
        fail(400, "Choose on or off.", "invalid_input")
    if len(why) < 3:
        fail(400, "Say who authorised this, or why it is being switched off.", "reason_required")
    if wanted is switched_on():
        fail(409, f"This is already {'on' if wanted else 'off'}.", "invalid_state")
    found = readiness() if wanted else None
    if found and not found["ready"]:
        failed = [entry for entry in found["checks"] if entry["blocking"] and not entry["ok"]]
        fail(409, "Not switched on. " + " ".join(f"{entry['label']}: {entry['detail']}" for entry in failed), "not_ready", {"checks": found["checks"]})
    with transaction.atomic():
        set_setting(SETTING, {"enabled": wanted, "suspended": None}, actor)
        record_audit(request=request, actor=actor, action="settings.loan_purposes_on" if wanted else "settings.loan_purposes_off", entity_type="setting", entity_id=SETTING, detail={"note": why, **({"checks": found["checks"]} if found else {})})
    return overview()


def recheck():
    """The scheduled check. New applications stop taking these purposes once another backend is seen answering, or
    the database's own checks are gone. Cases in progress stay guarded by the database either way. A route that
    doesn't answer at all proves nothing, and is left for the next time."""
    policy = get_policy()
    if not switched_on(policy):
        return None
    failed = [entry for entry in (database_check(), routes_check()) if not entry["ok"] and (entry["key"] == "database" or entry["other"])]
    if node_ran_lately():
        failed.append(check("nodeJobs", "The other backend runs no background work", False, "The previous backend ran the daily maintenance."))
    if not failed:
        return None
    reason = " ".join(entry["detail"] for entry in failed)
    log.error("[buyout] suspended: %s", reason)
    with transaction.atomic():
        set_setting(SETTING, {"suspended": {"at": iso_string(now()), "reason": reason}})
        record_audit(action="settings.loan_purposes_suspended", entity_type="setting", entity_id=SETTING, detail={"reason": reason})
    admins = [row["id"] for row in fetch_all("SELECT id FROM users WHERE role='admin' AND status='active'")]
    notify_users(admins, type="system", title="Loan buyouts are suspended", body=f"{reason} New applications can’t use them until this is fixed and somebody switches them on again.", origin=os.environ.get("APP_URL"))
    return reason


ROUTES = [("GET", "/settings/loanPurposes/readiness", read_readiness), ("POST", "/settings/loanPurposes/activation", activate)]
