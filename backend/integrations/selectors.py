"""Reading what the endpoints list: filtered, a page at a time, and without a query for each row."""
from django.conf import settings
from django.db.models import Q
from django.db.models.expressions import RawSQL

from applications.products import obj
from applications.records import find_visible_application
from applications.visibility import scope_for
from core.http import fail
from core.settings_store import get_setting
from staff.db import is_uuid

from . import records, versions
from .categories import CATEGORIES, PRODUCT, categories_of
from .changes import KINDS, may_decide, present
from .effective import PROBLEMS, Configuration
from .governance import VIEW, permissions_of
from .models import Change, Conflict, Override, Record, RecordVersion, SyncItem, SyncRun

USUAL, MOST = 25, 200
AMENDMENT = "application.amendment"


def page_of(query, rows, describe, name):
    """One page, as the other lists of the LOS give theirs."""
    def number(key, usual, high):
        written = query.get(key)
        return min(max(int(written), 1), high) if written and written.isascii() and written.isdigit() and len(written) < 10 else usual
    page, size = number("page", 1, 10**6), number("pageSize", USUAL, MOST)
    return {name: [describe(row) for row in rows[(page - 1) * size:page * size]], "total": rows.count(), "page": page, "pageSize": size}


def chosen(query, key, allowed, usual=None):
    value = query.get(key)
    if value and value != "all" and value not in allowed:
        fail(400, f"{key} is one of: {', '.join(allowed)}, all.", "invalid_input")
    return None if value == "all" else value or usual


def with_id(rows, query, key, column):
    value = query.get(key)
    if value and not is_uuid(value):
        fail(400, f"{key} isn’t an id.", "invalid_input")
    return rows.filter(**{column: value}) if value else rows


def narrowed(rows, query, prefix=""):
    category = chosen(query, "category", CATEGORIES)
    return with_id(rows.filter(**{f"{prefix}category": category}) if category else rows, query, "connectionId", f"{prefix}connection_id")


def found(model, id, words, *related):
    rows = model.objects.select_related(*related) if related else model.objects
    row = rows.filter(id=id).first() if is_uuid(id) else None
    if not row:
        fail(404, words, "not_found")
    return row


# ---------------------------------------------------------------------------
# Synchronisations
# ---------------------------------------------------------------------------


def describe_run(run):
    return {"id": run.id, "connectionId": run.connection_id, "connection": run.connection.key, "category": run.category, "kind": run.kind, "trigger": run.trigger, "externalId": run.external_id, "status": run.status, "attempt": run.attempt,
        "nextAttemptAt": run.next_attempt_at, "acceptLosses": run.accept_losses, "counts": run.counts, "errorCode": run.error_code, "errorMessage": run.error_message, "requestedByName": run.requested_by_name, "createdAt": run.created_at,
        "startedAt": run.started_at, "finishedAt": run.finished_at}


def list_runs(query):
    rows, status = narrowed(SyncRun.objects.select_related("connection"), query), chosen(query, "status", SyncRun.STATUSES)
    return page_of(query, (rows.filter(status=status) if status else rows).order_by("-created_at", "id"), describe_run, "syncs")


def run_detail(id, query):
    run = found(SyncRun, id, "That synchronisation doesn’t exist.", "connection")
    outcome = chosen(query, "outcome", SyncItem.OUTCOMES)
    items = SyncItem.objects.filter(run=run, **({"outcome": outcome} if outcome else {})).order_by("id")
    return {"sync": describe_run(run), **page_of(query, items, lambda item: {"recordId": item.record_id, "externalId": item.external_id, "outcome": item.outcome, "detail": item.detail, "at": item.created_at}, "items")}


# ---------------------------------------------------------------------------
# Records, versions, overrides and conflicts
# ---------------------------------------------------------------------------


def list_records(query):
    rows = narrowed(Record.objects.all(), query)
    for key, allowed, column in (("status", Record.STATUSES, "status"), ("syncStatus", Record.SYNC, "sync_status")):
        if value := chosen(query, key, allowed):
            rows = rows.filter(**{column: value})
    if matched := chosen(query, "matched", ("yes", "no", "ignored")):
        rows = rows.filter(ignored=True) if matched == "ignored" else rows.filter(ignored=False, internal_key__isnull=matched == "no")
    if key := query.get("internalKey"):
        rows = rows.filter(internal_key=key[:60])
    if words := (query.get("q") or "").strip()[:100]:
        rows = rows.filter(Q(label__icontains=words) | Q(external_id__icontains=words) | Q(external_code__icontains=words) | Q(internal_key__icontains=words))
    return page_of(query, rows.order_by("category", "label", "id"), records.describe, "records")


def record_detail(id):
    record = found(Record, id, "That record doesn’t exist.")
    in_force = Configuration().overlay.find(record.category, record.internal_key) if record.internal_key else None
    uses = bool(in_force and in_force.record and in_force.record.id == record.id)
    return {"record": records.describe(record), "inForce": {"values": in_force.values, "problem": in_force.problem, "detail": PROBLEMS.get(in_force.problem), "source": in_force.provenance()} if uses else None,
        "versions": [versions.describe(version, record) for version in record.versions.order_by("-number")[:50]],
        "overrides": [records.describe_override(override) for override in record.overrides.select_related("record").order_by("-created_at")[:50]],
        "conflicts": [records.describe_conflict(conflict) for conflict in record.conflicts.select_related("record").order_by("-created_at")[:50]]}


def list_versions(query):
    rows = with_id(with_id(narrowed(RecordVersion.objects.select_related("record"), query, "record__"), query, "recordId", "record_id"), query, "syncId", "run_id")
    status = chosen(query, "status", RecordVersion.STATUSES, None if query.get("recordId") or query.get("syncId") else "pending")
    return page_of(query, (rows.filter(status=status) if status else rows).order_by("-created_at", "id"), versions.describe, "versions")


def list_overrides(query):
    rows, status = with_id(narrowed(Override.objects.select_related("record"), query, "record__"), query, "recordId", "record_id"), chosen(query, "status", Override.STATUSES, "active")
    return page_of(query, (rows.filter(status=status) if status else rows).order_by("-created_at", "id"), records.describe_override, "overrides")


def list_conflicts(query):
    rows, status = with_id(narrowed(Conflict.objects.select_related("record"), query, "record__"), query, "recordId", "record_id"), chosen(query, "status", Conflict.STATUSES, "open")
    return page_of(query, (rows.filter(status=status) if status else rows).order_by("-created_at", "id"), records.describe_conflict, "conflicts")


# ---------------------------------------------------------------------------
# Changes
# ---------------------------------------------------------------------------


def kinds_for(user):
    """Which kinds of change somebody may read: all of them with integrations.view, else those they may decide."""
    return list(KINDS) if VIEW in permissions_of(user) else [key for key in KINDS if may_decide(user, Change(kind=key))]


def list_changes(user, query):
    kinds = kinds_for(user)
    kind, status = chosen(query, "kind", kinds), chosen(query, "status", Change.STATUSES)
    rows = Change.objects.filter(kind__in=[kind] if kind else kinds)
    if AMENDMENT in kinds and user["role"] != "admin":  # each is about one case, so only for somebody who may see that case
        scope, params = scope_for(user)  # our own text, with its values as parameters (applications/visibility.py)
        rows = rows.filter(~Q(kind=AMENDMENT) | Q(subject__in=RawSQL(f"SELECT id::text FROM applications WHERE ({scope})", params)))
    return page_of(query, (rows.filter(status=status) if status else rows).order_by("-created_at", "id"), present, "changes")


def one_change(user, id):
    change = found(Change, id, "That change doesn’t exist.")
    if change.kind not in kinds_for(user):
        fail(404, "That change doesn’t exist.", "not_found")
    if change.kind == AMENDMENT:
        find_visible_application(user, change.subject)
    return change


# ---------------------------------------------------------------------------
# One product
# ---------------------------------------------------------------------------


def product_detail(id, query):
    """A product as it is in force, which source each part came from, and every version there has been of it."""
    configuration = Configuration()
    product = configuration.product(id)
    if not product:
        fail(404, "We have no such product.", "not_found")
    history = RecordVersion.objects.filter(record__internal_key=id, record__category__in=[entry.key for entry in categories_of(PRODUCT)]).select_related("record").order_by("-created_at", "-number", "id")
    return {"product": product, "rules": configuration.rules(id), "sources": configuration.overlay.provenance(PRODUCT, id), "problems": [{**problem, "detail": PROBLEMS[problem["problem"]]} for problem in configuration.problems.get(id, [])],
        "inSettings": bool(obj(get_setting("products")).get(id)) or id in ("personal", "business"), "history": page_of(query, history, versions.describe, "versions")}


PUBLIC_RULES = {"penalties": "penalties", "grace_periods": "gracePeriod", "insurance_requirements": "insurance", "repayment_methods": "repaymentMethods", "terms_and_conditions": "terms"}


def public_rules(id):
    """What an applicant may know about a product beyond GET /products. Where it came from isn't part of it."""
    configuration = Configuration()
    product = configuration.product(id)
    if not product or not product["enabled"]:
        fail(404, "That product isn’t available.", "not_found")
    rules = configuration.rules(id)
    return {"id": product["id"], "name": product["name"], "currency": obj(rules.get("currencies")).get("currency") or settings.LOS_CURRENCY, "frequencies": obj(rules.get("repayment_frequencies")).get("frequencies"),
        "calculations": obj(rules.get("interest_methods")).get("calculations"), **{name: rules.get(key) for key, name in PUBLIC_RULES.items()}}
