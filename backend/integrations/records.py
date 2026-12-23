"""Records: which of ours each is, the values kept here, overrides, suspensions and conflicts."""
import re

from django.db import IntegrityError, transaction
from django.utils import timezone

from applications.products import build_collateral_catalog, build_products, obj
from core.audit import record_audit
from core.http import fail
from core.settings_store import get_setting

from . import versions
from .categories import CATEGORIES, COLLATERAL, DEFAULT_KEY, INSTITUTION, Invalid, categories_of, clean, clean_value
from .changes import kind, propose
from .governance import needs_approval
from .mapping import checksum
from .models import Conflict, Override, Record, Source

PRODUCT_ID = re.compile(r"[a-z][a-z0-9-]{1,39}")


def describe(record):
    return {"id": record.id, "category": record.category, "connectionId": record.connection_id, "externalId": record.external_id, "externalCode": record.external_code, "label": record.label, "internalKey": record.internal_key, "ignored": record.ignored,
        "status": record.status, "syncStatus": record.sync_status, "syncErrors": record.sync_errors, "sourceVersion": record.source_version, "checksum": record.checksum, "missingCount": record.missing_count, "lastSyncAt": record.last_sync_at,
        "confirmedAt": record.confirmed_at, "suspended": bool(record.suspended_at), "suspendedReason": record.suspended_reason, "createdAt": record.created_at, "updatedAt": record.updated_at}


def describe_override(override):
    return {"id": override.id, "recordId": override.record_id, "category": override.record.category, "internalKey": override.record.internal_key, "field": override.field, "value": override.value, "externalValue": override.external_value, "reason": override.reason,
        "status": override.status, "expiresAt": override.expires_at, "createdByName": override.created_by_name, "approvedByName": override.approved_by_name, "createdAt": override.created_at, "endedAt": override.ended_at, "endedByName": override.ended_by_name,
        "endedReason": override.ended_reason}


def describe_conflict(conflict):
    return {"id": conflict.id, "recordId": conflict.record_id, "category": conflict.record.category, "internalKey": conflict.record.internal_key, "externalId": conflict.record.external_id, "kind": conflict.kind, "field": conflict.field or None,
        "externalValue": conflict.external_value, "localValue": conflict.local_value, "status": conflict.status, "resolution": conflict.resolution, "note": conflict.note, "resolvedByName": conflict.resolved_by_name, "resolvedAt": conflict.resolved_at,
        "createdAt": conflict.created_at}


def audit(request, actor, record, action, **detail):
    record_audit(request=request, actor=actor, action=f"integrations.record_{action}", entity_type="configuration_record", entity_id=record.id, detail={"category": record.category, "internalKey": record.internal_key, "externalId": record.external_id, **detail})


# ---------------------------------------------------------------------------
# Which of ours it is
# ---------------------------------------------------------------------------


def our_keys(scope):
    """Every product or collateral type of ours, those only another system has included."""
    if scope == INSTITUTION:
        return {DEFAULT_KEY}
    if scope == COLLATERAL:
        return {entry["key"] for entry in build_collateral_catalog(get_setting("collateral"))["types"]}
    stored = obj(get_setting("products"))
    gone = {product["id"] for product in build_products(stored) if product["deleted"]}
    return ({product["id"] for product in build_products(stored)} | set(Record.objects.filter(category="loan_products", internal_key__isnull=False).values_list("internal_key", flat=True))) - gone


def check_key(record, key, new):
    category = CATEGORIES[record.category]
    if key in our_keys(category.scope):
        if new:
            fail(409, "That product id is already in use. Match the record to it, or choose another.", "already_exists")
        return
    if not new:
        fail(400, "Choose one of our own products or collateral types. For a product we don’t have yet, send newProduct.", "unknown_key")
    if record.category != "loan_products":
        fail(400, "Only a record of a loan product can be a new product of ours.", "unknown_key")
    if not PRODUCT_ID.fullmatch(key) or key.startswith("match-") or obj(get_setting("products")).get(key):
        fail(400, "A product id is 2 to 40 lower-case letters, numbers and dashes, starting with a letter, and not one that was used before.", "invalid_input")


def match(request, actor, record, *, key, ignored, new, reason):
    if not record.connection_id:
        fail(409, "This record is kept here, so there is nothing to match.", "invalid_state")
    if key is not None:
        check_key(record, key, new)
    if (key, ignored) == (record.internal_key, record.ignored):
        fail(400, "That is how it is already.", "unchanged")
    payload = {"internalKey": key, "ignored": ignored}
    if record.versions.filter(status="approved").exists():  # it may be in force: moving it moves prices
        return propose(request, actor, "record.match", record.id, title=f"{CATEGORIES[record.category].label}: match {record.label or record.external_id} to {key or 'nothing'}", reason=reason or "", payload=payload,
            before={"internalKey": record.internal_key, "ignored": record.ignored}, after=payload)
    with transaction.atomic():
        before = {"internalKey": record.internal_key, "ignored": record.ignored}
        others = set_key(record, key, ignored)
        audit(request, actor, record, "matched", before=before, after=payload, alsoMatched=others)
    return None


def set_key(record, key, ignored):
    """Matches a record, and with it every record of the same code in the connection's other categories."""
    record.internal_key, record.ignored, record.updated_at = key, ignored, timezone.now()
    try:
        with transaction.atomic():
            record.save(update_fields=["internal_key", "ignored", "updated_at"])
    except IntegrityError:
        fail(409, "Another record of this category is already matched to that.", "already_matched")
    if not key or not record.external_code or CATEGORIES[record.category].scope == INSTITUTION:
        return 0
    count = 0
    same = [entry.key for entry in categories_of(CATEGORIES[record.category].scope) if entry.key != record.category]
    for other in Record.objects.select_for_update().filter(connection_id=record.connection_id, category__in=same, external_code=record.external_code, internal_key__isnull=True, ignored=False).order_by("id"):
        if not Record.objects.filter(connection_id=record.connection_id, category=other.category, internal_key=key).exists():
            Record.objects.filter(id=other.id).update(internal_key=key, updated_at=timezone.now())
            count += 1
    return count


@kind("record.match", "Matching a record that is approved", "records")
def apply_match(change, actor):
    record = Record.objects.select_for_update().get(id=change.subject)
    if {"internalKey": record.internal_key, "ignored": record.ignored} != change.before:
        fail(409, "Its match has changed since this was proposed. Reject it and propose it again.", "stale")
    set_key(record, change.payload["internalKey"], change.payload["ignored"])


# ---------------------------------------------------------------------------
# Out of use, and back
# ---------------------------------------------------------------------------


def suspend(request, actor, record, reason):
    if not Record.objects.filter(id=record.id, suspended_at__isnull=True).update(suspended_at=timezone.now(), suspended_reason=reason, suspended_by_name=actor["name"], updated_at=timezone.now()):
        fail(409, "It is suspended already.", "invalid_state")
    audit(request, actor, record, "suspended", reason=reason)


def propose_resume(request, actor, record, reason):
    if not record.suspended_at:
        fail(409, "It isn’t suspended.", "invalid_state")
    return propose(request, actor, "record.resume", record.id, title=f"{CATEGORIES[record.category].label}: {record.label or record.external_id or record.internal_key} back in use", reason=reason,
        before={"suspended": True, "reason": record.suspended_reason, "by": record.suspended_by_name}, after={"suspended": False})


@kind("record.resume", "Bringing a suspended record back", "records")
def resume(change, actor):
    if not Record.objects.filter(id=change.subject, suspended_at__isnull=False).update(suspended_at=None, suspended_reason=None, suspended_by_name=None, updated_at=timezone.now()):
        fail(409, "It isn’t suspended any more.", "stale")


# ---------------------------------------------------------------------------
# What is kept here, for the categories no setting holds
# ---------------------------------------------------------------------------


def save_internal(request, actor, category, key, values, *, effective_from, effective_to, reason):
    if category.home:
        fail(409, f"While it comes from the LOS, this is kept in Settings ({category.home}).", "managed_elsewhere")
    source = Source.objects.filter(category=category.key, connection__isnull=False).select_related("connection").first()
    if source:
        fail(409, f"This comes from {source.connection.name}. Change it there, or use an override if the policy allows it.", "externally_owned")
    if key not in our_keys(category.scope):
        fail(404, "We have no such product or collateral type.", "not_found")
    kept, errors = clean(category, values)
    if errors:
        fail(400, "; ".join(f"{name} {words}" for name, words in errors.items()) + ".", "invalid_input", {"errors": errors})
    if effective_from and effective_to and effective_to <= effective_from:
        fail(400, "It can’t end before it starts.", "invalid_input")
    with transaction.atomic():
        record, _ = Record.objects.get_or_create(category=category.key, connection=None, internal_key=key, defaults={"label": category.label})
        record = Record.objects.select_for_update().get(id=record.id)
        current = versions.approved_version(record)
        mark = checksum([kept, *(moment and moment.isoformat() for moment in (effective_from, effective_to))])
        if current and current.checksum == mark:
            fail(400, "Nothing differs from what is in force.", "unchanged")
        version = versions.file_version(record, kept, mark, effective_from=effective_from, effective_to=effective_to, actor=actor)
        versions.audit(request, actor, version, "proposed", reason=reason)
        if not needs_approval("records"):
            versions.approve(version, actor, reason, request=request)
    return record, version


# ---------------------------------------------------------------------------
# Ours in place of theirs
# ---------------------------------------------------------------------------


def overridable(record, field=None, *, lock=False):
    """The version an override of `field` would stand in for. With `lock`, the category's source stays as read until
    the transaction ends, so that a policy that would refuse it can't be approved in between (sources.change_policy)."""
    sources = Source.objects.select_for_update() if lock else Source.objects
    source = sources.filter(category=record.category, connection_id=record.connection_id).first() if record.connection_id else None
    if not source:
        fail(409, "This record isn’t in use, so there is nothing to override.", "not_in_force")
    if source.ownership != "local_override":
        fail(409, "The source owns these values. The category’s policy has to allow overrides first.", "externally_owned")
    if field is not None and source.overridable_fields is not None and field not in source.overridable_fields:
        fail(409, f"The category’s policy lets ours replace only {', '.join(source.overridable_fields)}.", "not_overridable")
    current = versions.approved_version(record)
    if not current:
        fail(409, "No version of this record is approved yet.", "not_approved")
    return current


def with_override(record, current, field, value):
    """Everything the record would say with this override, checked as a whole."""
    category = CATEGORIES[record.category]
    ours = {override.field: override.value for override in record.overrides.filter(status="active")}
    _, errors = clean(category, {**current.values, **ours, field: value})
    if errors:
        fail(400, "; ".join(f"{name} {words}" for name, words in errors.items()) + ".", "invalid_input", {"errors": errors})


def propose_override(request, actor, record, field, value, *, reason, expires_at):
    category = CATEGORIES[record.category]
    current = overridable(record, field if field in category.by_name else None)
    if field not in category.by_name:
        fail(400, f"field is one of: {', '.join(category.by_name)}.", "invalid_input")
    try:
        value = clean_value(category.by_name[field], value)
    except Invalid as error:
        fail(400, f"{field} {error}.", "invalid_input")
    if expires_at and expires_at <= timezone.now():
        fail(400, "It would have expired already.", "invalid_input")
    theirs, active = current.values.get(field), record.overrides.filter(status="active", field=field).first()
    if value == (active.value if active else theirs):
        fail(400, "That is the value in use already.", "unchanged")
    with_override(record, current, field, value)
    return propose(request, actor, "override.create", f"{record.id}:{field}", title=f"{category.label}, {record.label or record.external_id}: our own {category.by_name[field].label.lower()}", reason=reason,
        payload={"recordId": str(record.id), "field": field, "value": value, "expiresAt": expires_at and expires_at.isoformat()}, before={field: active.value if active else theirs}, after={field: value})


@kind("override.create", "Using a value of ours in place of theirs", "overrides")
def create_override(change, actor):
    from .categories import parse_moment
    payload = change.payload
    record = Record.objects.select_for_update().get(id=payload["recordId"])
    current, expires = overridable(record, payload["field"], lock=True), parse_moment(payload["expiresAt"]) if payload["expiresAt"] else None
    if expires and expires <= timezone.now():
        fail(409, "It has expired while waiting. Reject it.", "stale")
    with_override(record, current, payload["field"], payload["value"])
    for old in record.overrides.filter(status="active", field=payload["field"]):
        versions.end_override(old, actor["name"], "Replaced by a newer one")
    Override.objects.create(record=record, field=payload["field"], value=payload["value"], external_value=latest_external(record, payload["field"], current), reason=change.reason, status="active", expires_at=expires,
        created_by=change.created_by, created_by_name=change.created_by_name, approved_by=actor["id"], approved_by_name=actor["name"])
    settle_conflicts(record, payload["field"], "replaced", actor, change.reason)
    versions.refile_rules(record, actor)


def latest_external(record, field, current):
    """What the source says now, approved or not: the point from which a move of theirs is measured."""
    newest = record.versions.exclude(status="replaced").order_by("-number").first() or current
    return newest.values.get(field)


def settle_conflicts(record, field, resolution, actor, note):
    Conflict.objects.filter(record=record, kind="override", field=field, status="open").update(status="resolved", resolution=resolution, note=note, resolved_by=actor["id"], resolved_by_name=actor["name"], resolved_at=timezone.now())
    if record.sync_status == "conflict" and not record.conflicts.filter(status="open").exists():
        Record.objects.filter(id=record.id).update(sync_status="synced")


def propose_withdrawal(request, actor, override, reason):
    if override.status != "active":
        fail(409, "That override has ended already.", "stale")
    current = versions.approved_version(override.record)
    return propose(request, actor, "override.end", override.id, title=f"{CATEGORIES[override.record.category].label}, {override.record.label or override.record.external_id}: back to the source’s {override.field}", reason=reason,
        before={override.field: override.value}, after={override.field: current.values.get(override.field) if current else None})


@kind("override.end", "Going back to the source’s value", "overrides")
def end_override(change, actor):
    override = Override.objects.select_for_update(of=("self",)).select_related("record").filter(id=change.subject, status="active").first()
    if not override:
        fail(409, "That override has ended already.", "stale")
    versions.end_override(override, actor["name"], change.reason)
    settle_conflicts(override.record, override.field, "use_theirs", actor, change.reason)
    versions.refile_rules(override.record, actor)


# ---------------------------------------------------------------------------
# Conflicts
# ---------------------------------------------------------------------------


def resolve(request, actor, id, resolution, note):
    with transaction.atomic():
        conflict = Conflict.objects.select_for_update(of=("self",)).select_related("record").filter(id=id).first()
        if not conflict:
            fail(404, "That conflict doesn’t exist.", "not_found")
        if conflict.status != "open":
            fail(409, "That conflict is settled already.", "stale")
        allowed = {"override": ("keep_ours", "use_theirs"), "duplicate_code": ("keep_both",)}[conflict.kind]
        if resolution not in allowed:
            fail(400, f"Choose one of: {', '.join(allowed)}. To leave out one of two records with the same code, match it with ignored." if conflict.kind == "duplicate_code" else f"Choose one of: {', '.join(allowed)}.", "invalid_input")
        record = conflict.record
        if conflict.kind == "override":
            override = Override.objects.select_for_update().filter(record=record, field=conflict.field, status="active").first()
            if override and str(override.created_by) == str(actor["id"]):
                fail(403, "A different person must settle this: the override is yours.", "four_eyes")
            if override and resolution == "keep_ours":
                override.external_value = conflict.external_value
                override.save(update_fields=["external_value"])
            elif override:
                versions.end_override(override, actor["name"], note)
            settle_conflicts(record, conflict.field, resolution, actor, note)
        else:
            conflict.status, conflict.resolution, conflict.note, conflict.resolved_by, conflict.resolved_by_name, conflict.resolved_at = "resolved", resolution, note, actor["id"], actor["name"], timezone.now()
            conflict.save()
        audit(request, actor, record, "conflict_settled", kind=conflict.kind, field=conflict.field, resolution=resolution, note=note, theirs=conflict.external_value, ours=conflict.local_value)
    conflict.refresh_from_db()
    return conflict
