"""Versions of a record: filing one, deciding one, and what follows from a decision.

A version's values never change. Approved ones stay approved: the one in force is the newest whose time has come
(effective.py), so one that takes effect next month can be approved today and the earlier one applies until then."""
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from core.audit import record_audit
from core.http import HttpError, fail

from .categories import CATEGORIES, number_of
from .models import Override, Record, RecordVersion, Source


def changes_between(before, after):
    """{field: {from, to}}, for whoever decides and for the audit trail."""
    before, after = before or {}, after or {}
    return {name: {"from": before.get(name), "to": after.get(name)} for name in dict.fromkeys([*before, *after]) if before.get(name) != after.get(name)}


def approved_version(record):
    return record.versions.filter(status="approved").order_by("-number").first()


def file_version(record, values, checksum, *, effective_from=None, effective_to=None, actor=None, first=False, **about):
    """A pending version of what a record now says. One that was waiting is replaced: only the latest can be decided.
    ``first`` is for a record created in the same transaction, which has no versions yet: nothing to replace, number
    1, and every value is a change. It saves three queries a record when a synchronisation brings thousands of new
    ones (PERFORMANCE.md §6)."""
    if first:
        number, current = 1, None
    else:
        record.versions.filter(status="pending").update(status="replaced", decided_at=timezone.now(), decision_note="Replaced by a newer version")
        number = (record.versions.aggregate(last=Max("number"))["last"] or 0) + 1
        current = approved_version(record)
    return RecordVersion.objects.create(record=record, number=number, values=values, checksum=checksum, changes=changes_between(current.values if current else None, values), effective_from=effective_from, effective_to=effective_to,
        status="pending", created_by=actor["id"] if actor else None, created_by_name=actor["name"] if actor else None, **about)


def describe(version, record=None):
    record = record or version.record
    return {"id": version.id, "recordId": record.id, "category": record.category, "connectionId": record.connection_id, "externalId": record.external_id, "externalCode": record.external_code, "label": record.label, "internalKey": record.internal_key,
        "number": version.number, "status": version.status, "values": version.values, "changes": version.changes, "sourceVersion": version.source_version, "effectiveFrom": version.effective_from, "effectiveTo": version.effective_to,
        "createdByName": version.created_by_name, "createdAt": version.created_at, "decidedByName": version.decided_by_name, "decidedAt": version.decided_at, "decisionNote": version.decision_note}


def audit(request, actor, version, action, **more):
    record = version.record
    record_audit(request=request, actor=actor, action=f"integrations.version_{action}", entity_type="configuration_record", entity_id=record.id,
        detail={"category": record.category, "internalKey": record.internal_key, "externalId": record.external_id, "version": version.number, "changes": version.changes, **more})


def settle(version, status, actor, note):
    version.status, version.decided_by, version.decided_by_name, version.decided_at, version.decision_note = status, actor["id"] if actor else None, actor["name"] if actor else "System", timezone.now(), note
    version.save(update_fields=["status", "decided_by", "decided_by_name", "decided_at", "decision_note"])


def approve(version, actor, note, *, request=None):
    """Puts a version in line to be in force. With no actor, the category's approved policy did it."""
    record, before = version.record, approved_version(version.record)
    settle(version, "approved", actor, note)
    source = Source.objects.filter(category=record.category, connection_id=record.connection_id).first() if record.connection_id else None
    ended = []
    if source and source.conflicts == "external_wins":
        moved = changes_between(before.values if before else None, version.values)
        for override in Override.objects.filter(record=record, status="active", field__in=list(moved)):
            end_override(override, "System", "The source’s value changed, and the policy is that it wins")
            ended.append(override.field)
    record.status, record.sync_status, record.confirmed_at, record.updated_at = "active", "conflict" if record.conflicts.filter(status="open").exists() else "synced", record.last_sync_at or timezone.now(), timezone.now()
    record.save(update_fields=["status", "sync_status", "confirmed_at", "updated_at"])
    audit(request, actor, version, "approved", note=note, **({"overridesEnded": ended} if ended else {}))
    if CATEGORIES[record.category].effect == "proposed" and source:
        propose_rules(record.category, actor, {**version.values, **ours(record, source)}, source.connection.name, request=request)


def end_override(override, who, why):
    override.status, override.ended_at, override.ended_by_name, override.ended_reason = "ended", timezone.now(), who, why
    override.save(update_fields=["status", "ended_at", "ended_by_name", "ended_reason"])


def decide(request, actor, ids, decision, note):
    """Approves or rejects some versions together: all of them, or none."""
    with transaction.atomic():
        locked = {record.id: record for record in Record.objects.select_for_update().filter(versions__id__in=ids).order_by("id")}
        versions = list(RecordVersion.objects.select_for_update(of=("self",)).filter(id__in=ids).select_related("record", "run", "mapping").order_by("record_id", "number"))
        if len(versions) != len(set(ids)):
            fail(404, "One of those versions doesn’t exist.", "not_found")
        for version in versions:
            version.record, words = locked[version.record_id], version.record.label or version.record.external_id or version.record.internal_key
            if version.status != "pending":
                fail(409, f"{words}: that version isn’t waiting for a decision any more. Refresh the page.", "stale")
            if decision == "reject":
                settle(version, "rejected", actor, note)
                # Somebody chose to keep what was approved, so it is confirmed as much as if the source still said it.
                Record.objects.filter(id=version.record_id, confirmed_at__isnull=False).update(confirmed_at=version.record.last_sync_at or timezone.now())
                audit(request, actor, version, "rejected", note=note)
                continue
            if not version.record.internal_key:
                fail(409, f"{words}: say which of our products or types this is first.", "not_matched")
            wrote = {str(id) for id in (version.created_by, version.run and version.run.requested_by, version.mapping and version.mapping.created_by) if id}
            if str(actor["id"]) in wrote:
                fail(403, f"{words}: a different person must approve this. You entered it, started the synchronisation that brought it, or wrote its mapping.", "four_eyes")
            approve(version, actor, note, request=request)
    return versions


# ---------------------------------------------------------------------------
# Buyout and consolidation rules, which have rules of their own about who changes them
# ---------------------------------------------------------------------------


def ours(record, source, at=None):
    """The values of ours a record is read with, as effective.Overlay.find reads them: none unless the source's policy
    lets us set our own, and none that has expired."""
    if not source or source.ownership != "local_override":
        return {}
    at = at or timezone.now()
    rows = record.overrides.filter(status="active").filter(Q(expires_at__isnull=True) | Q(expires_at__gt=at)).order_by("created_at")
    return {row.field: row.value for row in rows}


def refile_rules(record, actor, *, request=None):
    """After a value of ours starts or ends for buyout or consolidation rules: what is in force now, the source's
    approved rules with ours, filed as a draft of the loan buyout rules. Only for the record its source uses."""
    if CATEGORIES[record.category].effect != "proposed" or not record.connection_id or record.internal_key is None or record.ignored or record.status != "active":
        return False
    source, current = Source.objects.select_related("connection").filter(category=record.category, connection_id=record.connection_id).first(), approved_version(record)
    if not source or not current:
        return False
    return propose_rules(record.category, actor, {**current.values, **ours(record, source)}, source.connection.name, request=request)


def propose_rules(category, actor, values, source_name, *, request=None):
    """Files approved outside rules as a draft of the loan buyout rules. They come into force when somebody approves
    that draft, where those rules have always been approved. Nothing is filed when they already say the same."""
    from applications.loan_policy import save_draft
    entry, sections = CATEGORIES[category], {}
    for name, value in values.items():
        section, field = entry.by_name[name].path
        sections.setdefault(section, {})[field] = number_of(value) if entry.by_name[name].type in ("amount", "integer") else value
    try:
        save_draft(request, actor or {"id": None, "name": "System"}, {**sections, "note": f"{entry.label}, from {source_name}"[:500]})
    except HttpError as error:
        if error.code == "unchanged":
            return False
        fail(409, f"The loan buyout rules don’t accept this: {error.message}", "rules_refused")
    return True
