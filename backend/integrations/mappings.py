"""Mappings: what a connection is asked for, and which of their fields are ours, category by category.

There is one draft at a time. It is checked when it is saved, tried against a sample or the system itself, and
published by somebody else than whoever wrote it. Publishing doesn't touch what was retrieved before: the next full
synchronisation reads everything again with the new mapping, and what comes out differently waits for approval."""
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from core.audit import record_audit
from core.http import fail

from .categories import CATEGORIES
from .changes import kind, propose
from .mapping import check_fields, check_record, normalise
from .models import Mapping
from .providers import ProviderError, adapter_for, adapters

MOST_SHOWN = 20


def describe(mapping):
    return {"id": mapping.id, "category": mapping.category, "number": mapping.number, "status": mapping.status, "request": mapping.request, "record": mapping.record, "fields": mapping.fields, "note": mapping.note,
        "createdByName": mapping.created_by_name, "createdAt": mapping.created_at, "activatedByName": mapping.activated_by_name, "activatedAt": mapping.activated_at} if mapping else None


def overview(connection, category):
    rows = list(Mapping.objects.filter(connection=connection, category=category.key).order_by("-number"))
    by_status = {row.status: row for row in rows if row.status in ("active", "draft")}
    return {"category": category.described(), "active": describe(by_status.get("active")), "draft": describe(by_status.get("draft")), "history": [describe(row) for row in rows if row.status in ("replaced", "withdrawn")]}


def checked(connection, category, values):
    """The three parts as they will be stored, or a 400 that says what is wrong."""
    adapter = adapters().get(connection.adapter)
    if not adapter:
        fail(409, f"This deployment has no “{connection.adapter}” adapter.", "adapter_missing")
    try:
        return {"request": adapter.check_request(values["request"]), "record": check_record(values["record"]), "fields": check_fields(category, values["fields"])}
    except ValueError as error:
        fail(400, str(error), "invalid_input")


def content(mapping):
    return {"request": mapping.request, "record": mapping.record, "fields": mapping.fields} if mapping else None


def save_draft(request, actor, connection, category, values):
    if category.key not in connection.capabilities:
        fail(409, "Add this category to the connection’s capabilities first.", "not_offered")
    kept = checked(connection, category, values)
    with transaction.atomic():
        rows = Mapping.objects.select_for_update().filter(connection=connection, category=category.key)
        draft, active = rows.filter(status="draft").first(), rows.filter(status="active").first()
        if kept == content(active):
            fail(400, "Nothing differs from the mapping in use.", "unchanged")
        if draft:
            draft.status = "withdrawn"
            draft.save(update_fields=["status"])  # kept, so what somebody is about to approve can't be edited under them
        number = (Mapping.objects.filter(connection=connection, category=category.key).aggregate(last=Max("number"))["last"] or 0) + 1
        try:
            with transaction.atomic():
                saved = Mapping.objects.create(connection=connection, category=category.key, number=number, status="draft", **kept, note=values.get("note") or None, created_by=actor["id"], created_by_name=actor["name"])
        except IntegrityError:
            fail(409, "Somebody else saved this mapping at the same moment. Refresh the page.", "stale")
        record_audit(request=request, actor=actor, action="integrations.mapping_drafted", entity_type="integration_mapping", entity_id=saved.id, detail={"connection": connection.key, "category": category.key, "number": number, "before": content(active), "after": kept})
    return saved


# ---------------------------------------------------------------------------
# Trying it
# ---------------------------------------------------------------------------


def exact(value):
    """A sample as the adapter would have read it: no binary floating point."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {key: exact(entry) for key, entry in value.items()}
    return [exact(entry) for entry in value] if isinstance(value, list) else value


def preview(request, actor, connection, category, *, which, records):
    """What the draft makes of some records: those sent along, or the first page the system gives. Nothing is saved,
    and their record is never shown back: only our fields, and what is wrong."""
    mapping = Mapping.objects.filter(connection=connection, category=category.key, status=which).first()
    if not mapping:
        fail(404, f"There is no {'draft' if which == 'draft' else 'published mapping'}.", "not_found")
    sampled = records is not None
    if not sampled:
        if not connection.tested:
            fail(409, "Test the connection first.", "not_tested")
        try:
            records = next(iter(adapter_for(connection, patient=False).pages(mapping.request)), [])
        except ProviderError as error:
            record_audit(request=request, actor=actor, action="integrations.mapping_tried", entity_type="integration_mapping", entity_id=mapping.id, detail={"connection": connection.key, "category": category.key, "code": error.code})
            fail(502, f"{connection.name}: {error.message}", error.code)
    shape, found = {"record": mapping.record, "fields": mapping.fields}, []
    for record in records[:MOST_SHOWN]:
        entry = normalise(category, shape, exact(record))
        found.append({"externalId": entry.external_id, "externalCode": entry.external_code, "label": entry.label, "sourceVersion": entry.source_version, "effectiveFrom": entry.effective_from, "effectiveTo": entry.effective_to,
            "discontinued": entry.discontinued, "values": entry.values, "errors": entry.errors})
    if not sampled:
        record_audit(request=request, actor=actor, action="integrations.mapping_tried", entity_type="integration_mapping", entity_id=mapping.id, detail={"connection": connection.key, "category": category.key, "records": len(records)})
    return {"mapping": {"number": mapping.number, "status": mapping.status}, "from": "sample" if sampled else "system", "records": len(records), "shown": found, "valid": sum(not entry["errors"] for entry in found)}


# ---------------------------------------------------------------------------
# Publishing it
# ---------------------------------------------------------------------------


def propose_publication(request, actor, connection, category, reason):
    draft = Mapping.objects.filter(connection=connection, category=category.key, status="draft").first()
    if not draft:
        fail(409, "There is no draft to publish.", "no_draft")
    active = Mapping.objects.filter(connection=connection, category=category.key, status="active").first()
    return propose(request, actor, "mapping.publish", f"{connection.id}:{category.key}", title=f"{connection.name}, {category.label}: mapping {draft.number}", reason=reason, payload={"mappingId": str(draft.id)}, before=content(active), after=content(draft),
        authors=[draft.created_by])


@kind("mapping.publish", "Publishing a mapping", "mappings")
def publish(change, actor):
    draft = Mapping.objects.select_for_update(of=("self",)).select_related("connection").filter(id=change.payload["mappingId"], status="draft").first()
    if not draft:
        fail(409, "A newer draft has replaced this one. Reject it and propose the new one.", "stale")
    category = CATEGORIES[draft.category]
    if checked(draft.connection, category, content(draft)) != content(draft):
        fail(409, "This draft no longer fits the category. Save it again.", "stale")
    Mapping.objects.filter(connection=draft.connection, category=draft.category, status="active").update(status="replaced")
    draft.status, draft.activated_by_name, draft.activated_at = "active", actor["name"], timezone.now()
    draft.save(update_fields=["status", "activated_by_name", "activated_at"])
