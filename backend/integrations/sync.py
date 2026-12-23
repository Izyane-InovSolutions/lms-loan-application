"""Bringing one category from one connection up to date.

A run has two halves. Retrieving and checking happens outside any transaction and writes nothing. Then everything
found goes in together, in one transaction, or not at all, so a run that fails, is stopped or is overtaken leaves
what was there. A worker holds a run by a lease: one that was presumed dead and comes back finds its lease gone and
writes nothing. Delivering the same task twice does nothing the second time.

What a source says never goes straight into force. A new or changed record is a pending version, unless the
category's approved policy is to activate them automatically. The other way round is immediate: a product the source
itself marks as discontinued stops being offered at once. A product that is merely absent from a list is not
discontinued: it was a complete list, or it wasn't, and only an administrator's policy says how many complete lists
in a row mean it is gone."""
import datetime as dt
import logging
import random
import uuid
from collections import Counter

from django.db import IntegrityError, connection as database, transaction
from django.db.models import F, Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from core.after import enqueue
from core.audit import record_audit
from core.http import HttpError, fail, report_error
from core.kv import kv

from . import governance, versions
from .categories import CATEGORIES, DEFAULT_KEY, INSTITUTION, categories_of
from .mapping import normalise
from .models import Conflict, Connection, Mapping, Override, Record, RecordVersion, Source, SyncItem, SyncRun, SyncState
from .providers import ProviderError, adapter_for, adapters

log = logging.getLogger("los.integrations")
LEASE = dt.timedelta(minutes=15)  # longer than a task may run (CELERY_TASK_TIME_LIMIT)
OVERLAP = dt.timedelta(minutes=5)  # clocks differ: an incremental run asks for a little more than it needs
MOST_ATTEMPTS = 5
TICK_KEY = "los:integrations:tick"
SCHEDULED_KEY = "los:integrations:scheduled"  # when the tick last ran: beat sent it, and a worker took it
SCHEDULER_QUIET = dt.timedelta(minutes=5)  # beat sends the tick every minute (LOS_INTEGRATIONS_SECONDS)


class LeaseLost(Exception):
    """Another worker has this run now, or somebody cancelled it."""


def active_mapping(connection, category):
    return Mapping.objects.filter(connection=connection, category=category, status="active").first()


# ---------------------------------------------------------------------------
# Asking for a run
# ---------------------------------------------------------------------------


def request_run(connection, category, kind, *, trigger="manual", actor=None, external_id=None, request_key=None, accept_losses=False):
    """Queues a run, or gives back the one this request key already made. One at a time for each category and connection."""
    if made := made_for(request_key, connection, category, kind, external_id):
        return made
    mapping = active_mapping(connection, category)
    if connection.status != "active":
        fail(409, "Put the connection into service first.", "connection_inactive")
    if not mapping:
        fail(409, "Publish a mapping for this category first.", "mapping_missing")
    adapter = adapters().get(connection.adapter)
    if not adapter or not adapter.can(mapping.request, kind):
        fail(409, "The mapping doesn’t say how to ask for that: it needs request.since for changes only, and request.single for one record.", "not_supported")
    try:
        with transaction.atomic():
            run = SyncRun.objects.create(connection=connection, category=category, kind=kind, trigger=trigger, external_id=external_id, request_key=request_key, accept_losses=accept_losses, status="queued",
                requested_by=actor["id"] if actor else None, requested_by_name=actor["name"] if actor else "Schedule")
            if actor:  # the schedule's are in the history of synchronisations, and their results in the audit trail
                record_audit(actor=actor, action="integrations.sync_requested", entity_type="integration_sync", entity_id=run.id, detail={"connection": connection.key, "category": category, "kind": kind, "externalId": external_id, "acceptLosses": accept_losses})
    except IntegrityError as error:
        # The same request sent twice at once can be refused by either index; the other's row is committed by now.
        if made := made_for(request_key, connection, category, kind, external_id):
            return made
        if "integration_sync_runs_open_key" not in str(error):
            raise
        running = SyncRun.objects.filter(connection=connection, category=category, status__in=SyncRun.OPEN).first()
        fail(409, "This category is already being synchronised from this connection.", "sync_in_progress", {"runId": str(running.id)} if running else None)
    from .tasks import synchronise
    enqueue(synchronise, str(run.id))
    return run


def made_for(request_key, connection, category, kind, external_id):
    made = SyncRun.objects.filter(request_key=request_key).first() if request_key else None
    if made and (made.connection_id, made.category, made.kind, made.external_id) != (connection.id, category, kind, external_id):
        fail(409, "That request key was used for a different synchronisation.", "request_key_reused")
    return made


def cancel(request, actor, run):
    """Stops a run from writing anything. One that is already writing finishes first."""
    with transaction.atomic():
        changed = SyncRun.objects.filter(id=run.id, status__in=SyncRun.OPEN).update(status="cancelled", lease=None, next_attempt_at=None, finished_at=timezone.now(), error_code="cancelled", error_message=f"Cancelled by {actor['name']}.")
        if not changed:
            fail(409, "That synchronisation has already finished.", "stale")
        record_audit(request=request, actor=actor, action="integrations.sync_cancelled", entity_type="integration_sync", entity_id=run.id, detail={"connection": run.connection.key, "category": run.category, "kind": run.kind})


# ---------------------------------------------------------------------------
# Running it
# ---------------------------------------------------------------------------


def run(run_id):
    """One attempt. It does nothing unless the run is waiting for one."""
    lease, at = uuid.uuid4(), timezone.now()
    claimed = SyncRun.objects.filter(Q(status="queued") | Q(status="retrying", next_attempt_at__lte=at), id=run_id).update(status="running", lease=lease, attempt=F("attempt") + 1, heartbeat_at=at,
        started_at=Coalesce(F("started_at"), at), next_attempt_at=None, error_code=None, error_message=None)
    if not claimed:
        return None
    row = SyncRun.objects.select_related("connection").get(id=run_id)
    try:
        mapping, found = retrieve(row, lease, at)
        with transaction.atomic():
            outcome = apply(row, lease, mapping, found, at)
    except LeaseLost:
        log.warning('{"event":"integration_sync","run":"%s","outcome":"lease_lost"}', run_id)
        return None
    except ProviderError as error:
        outcome = give_up(row, lease, error)
    except HttpError as error:  # a rule of ours refused what would have been activated automatically
        outcome = give_up(row, lease, ProviderError(error.code or "refused", error.message))
    except Exception as error:  # noqa: BLE001 - the time limit (SoftTimeLimitExceeded) comes this way too
        log.exception("[integrations] run %s failed", run_id)
        report_error("background", f"{type(error).__name__} in a synchronisation", route="integrations.sync", detail={"run": str(run_id)})
        outcome = give_up(row, lease, ProviderError("internal", "Something went wrong on our side.", retryable=True))
    log.info('{"event":"integration_sync","run":"%s","connection":"%s","category":"%s","kind":"%s","outcome":"%s","ms":%d}', run_id, row.connection.key, row.category, row.kind, outcome, (timezone.now() - at).total_seconds() * 1000)
    return outcome


def beat(run_id, lease):
    if not SyncRun.objects.filter(id=run_id, lease=lease, status="running").update(heartbeat_at=timezone.now()):
        raise LeaseLost


def retrieve(row, lease, at):
    """(the mapping used, every record as ours). Nothing is written but the heartbeat."""
    connection, category = row.connection, CATEGORIES[row.category]
    mapping = active_mapping(connection, row.category)
    if connection.status != "active" or not mapping:
        raise ProviderError("not_in_service", "The connection or its mapping is no longer in service.")
    state, _ = SyncState.objects.get_or_create(connection=connection, category=row.category)
    SyncState.objects.filter(id=state.id).update(last_attempt_at=at)
    since = dt.datetime.fromisoformat(state.cursor) if row.kind == "incremental" and state.cursor else None
    if row.kind == "incremental" and not since:
        raise ProviderError("no_starting_point", "Nothing has been retrieved in full yet, so there is nothing to ask for changes to.")
    shape, found = {"record": mapping.record, "fields": mapping.fields}, []
    for page in adapter_for(connection).pages(mapping.request, since=since, external_id=row.external_id if row.kind == "single" else None):
        found += [normalise(category, shape, record) for record in page]
        beat(row.id, lease)
    ids = [entry.external_id for entry in found if entry.external_id]
    times = Counter(ids)
    for entry in found:
        if times[entry.external_id] > 1:
            entry.errors["id"] = "belongs to more than one record in the same answer"
    if row.kind == "single" and ids != [row.external_id]:
        raise ProviderError("unexpected_answer", "It didn’t answer with the one record that was asked for.")
    return mapping, found


def give_up(row, lease, error):
    """Files a failure: to be tried again later when that could help. What was retrieved before stays as it is."""
    again = error.retryable and row.attempt < MOST_ATTEMPTS
    wait = max(error.retry_after or 0, 60 * 2 ** (row.attempt - 1)) * (1 + random.random() / 5)
    values = {"status": "retrying", "next_attempt_at": timezone.now() + dt.timedelta(seconds=wait)} if again else {"status": "failed", "finished_at": timezone.now()}
    with transaction.atomic():
        if not SyncRun.objects.filter(id=row.id, lease=lease, status="running").update(lease=None, error_code=error.code, error_message=error.message, **values):
            return "lease_lost"
        if again:
            return "retrying"
        state, _ = SyncState.objects.select_for_update().get_or_create(connection=row.connection, category=row.category)
        state.failures += 1
        due = not state.noticed_at or state.noticed_at + dt.timedelta(hours=governance.policy()["notifications"]["repeatHours"]) <= timezone.now()
        state.noticed_at = timezone.now() if due else state.noticed_at
        state.save(update_fields=["failures", "noticed_at"])
        record_audit(action="integrations.sync_failed", entity_type="integration_sync", entity_id=row.id, detail={"connection": row.connection.key, "category": row.category, "kind": row.kind, "attempts": row.attempt, "code": error.code})
        if due:
            label = CATEGORIES[row.category].label
            transaction.on_commit(lambda: governance.tell(governance.MANAGE, f"{label} could not be retrieved", f"{row.connection.name}: {error.message} What was approved before stays in use until it is too old."))
    return "failed"


# ---------------------------------------------------------------------------
# Putting it in
# ---------------------------------------------------------------------------


class Intake:
    """Everything one run changes, inside its transaction."""

    def __init__(self, row, mapping, source, at):
        self.row, self.mapping, self.source, self.at = row, mapping, source, at
        self.category = CATEGORIES[row.category]
        self.known = {record.external_id: record for record in Record.objects.select_for_update().filter(connection=row.connection, category=row.category).order_by("id")}
        ids = [record.id for record in self.known.values()]
        self.versions, self.overrides = {}, {}
        for version in RecordVersion.objects.filter(record_id__in=ids).exclude(status="replaced").order_by("-number"):
            self.versions.setdefault(version.record_id, []).append(version)
        for override in Override.objects.filter(record_id__in=ids, status="active"):
            self.overrides.setdefault(override.record_id, []).append(override)
        self.keys = {record.internal_key for record in self.known.values() if record.internal_key}
        self.counts, self.items = dict.fromkeys(("received", *SyncItem.OUTCOMES, "unchanged", "skipped"), 0), []

    def note(self, outcome, record=None, external_id=None, **detail):
        self.counts[outcome] += 1
        if outcome not in ("unchanged", "skipped"):
            self.items.append(SyncItem(run=self.row, record=record, external_id=external_id or (record and record.external_id), outcome=outcome, detail=detail))

    # -- which of ours it is

    def key_for(self, found):
        """Ours is never guessed from a name. The institution has one of everything; a product or a type is the one
        already matched, in any category of this connection, to the same code of theirs."""
        if self.category.scope == INSTITUTION:
            key = DEFAULT_KEY
        else:
            if not hasattr(self, "_matched"):
                same_scope = [entry.key for entry in categories_of(self.category.scope)]
                self._matched = dict(Record.objects.filter(connection=self.row.connection, category__in=same_scope, internal_key__isnull=False, external_code__isnull=False).values_list("external_code", "internal_key"))
            key = self._matched.get(found.external_code)
        return key if key not in self.keys else None

    # -- one record

    def take(self, found):
        record = self.known.get(found.external_id)
        if found.errors:
            if record:
                record.sync_status, record.sync_errors, record.last_sync_at = "invalid", found.errors, self.at
                record.save(update_fields=["sync_status", "sync_errors", "last_sync_at"])
            return self.note("invalid", record, found.external_id, errors=found.errors, label=found.label)
        if found.discontinued:
            return self.discontinue(record, found, "The source says it is no longer offered")
        if not record:
            return self.add(found)
        saved = self.versions.get(record.id, [])
        latest, approved = saved[0] if saved else None, next((version for version in saved if version.status == "approved"), None)
        pending = latest if latest and latest.status == "pending" else None
        back = record.status == "discontinued"
        asked = latest and not (back and latest.created_at <= record.discontinued_at)  # a decision from before it went says nothing about its return
        record.external_code, record.label, record.source_version, record.checksum, record.sync_errors, record.last_sync_at, record.missing_count = found.external_code, found.label, found.source_version, found.checksum, None, self.at, 0
        if record.status == "missing":
            record.status = "active"
        version, moved = None, False
        if asked and latest.checksum == found.checksum:
            pass  # already waiting, in force, or turned down: nothing new to decide
        elif approved and approved.checksum == found.checksum and not back:
            if pending:
                versions.settle(pending, "replaced", None, "The source went back to what is approved")
                pending, moved = None, True
        else:
            version = pending = self.file(record, found)
        conflicts = self.compare_overrides(record, found)
        if not pending:
            record.confirmed_at = self.at  # what is in force is what the source says, or what somebody chose over it
        record.sync_status = "conflict" if conflicts or record.sync_status == "conflict" and record.conflicts.filter(status="open").exists() else "synced"
        record.updated_at = self.at
        record.save()
        if version:
            self.note("reinstated" if back else "modified", record, version=version.number, changes=version.changes)
            self.activate(version, record)
        elif moved:
            self.note("modified", record, changes={}, note="Back to what is approved")
        else:
            self.note("unchanged")
        if conflicts:
            self.note("conflict", record, fields=conflicts)

    def add(self, found):
        record = Record.objects.create(category=self.row.category, connection=self.row.connection, external_id=found.external_id, external_code=found.external_code, label=found.label, internal_key=self.key_for(found),
            source_version=found.source_version, checksum=found.checksum, last_sync_at=self.at, sync_status="synced", status="active", missing_count=0, ignored=False)
        if record.internal_key:
            self.keys.add(record.internal_key)
        self.known[found.external_id] = record
        version = self.file(record, found, first=True)
        self.note("new", record, version=version.number, matchedTo=record.internal_key)
        self.activate(version, record)

    def file(self, record, found, first=False):
        return versions.file_version(record, found.values, found.checksum, effective_from=found.effective_from, effective_to=found.effective_to, source_version=found.source_version, mapping=self.mapping, run=self.row, first=first)

    def activate(self, version, record):
        if self.source and self.source.activation == "automatic" and record.internal_key and not record.ignored:
            version.record = record
            versions.approve(version, None, "Activated automatically, as this category’s policy says")

    def discontinue(self, record, found, why):
        if not record or record.status == "discontinued":
            return self.note("skipped" if not record else "unchanged")
        for pending in self.versions.get(record.id, []):
            if pending.status == "pending":
                versions.settle(pending, "replaced", None, "The record was discontinued")
        record.status, record.sync_status, record.sync_errors, record.last_sync_at, record.updated_at, record.discontinued_at = "discontinued", "synced" if found else "missing", None, self.at, self.at, timezone.now()
        record.source_version = found.source_version if found else record.source_version
        record.save()
        record_audit(action="integrations.record_discontinued", entity_type="configuration_record", entity_id=record.id, detail={"category": record.category, "internalKey": record.internal_key, "externalId": record.external_id, "why": why, "run": str(self.row.id)})
        self.note("discontinued", record, why=why)

    def compare_overrides(self, record, found):
        """Fields whose value moved at the source while ours stands in for it. Ours stays in force whatever the
        policy is: `manual` asks somebody, `local_wins` carries on, `external_wins` ends it with the new version."""
        moved = [override for override in self.overrides.get(record.id, []) if override.external_value != found.values.get(override.field)]
        policy, asked = self.source.conflicts if self.source else "manual", []
        for override in moved:
            theirs = found.values.get(override.field)
            if policy == "local_wins":
                Override.objects.filter(id=override.id).update(external_value=theirs)
            elif policy == "manual":
                Conflict.objects.update_or_create(record=record, kind="override", field=override.field, status="open", defaults={"external_value": theirs, "local_value": override.value, "run": self.row})
                asked.append(override.field)
        return asked

    # -- what a full list leaves out

    def absent(self, seen):
        return [record for external_id, record in self.known.items() if external_id not in seen and record.status != "discontinued"]

    def is_gone(self, times):
        return bool(self.source and self.source.missing_after and times >= self.source.missing_after)

    def refuse_losses(self, found, seen):
        """A source that suddenly has nothing, or much less, is more likely to be wrong than right. Nothing is
        changed until somebody who may approve says it is right (`acceptLosses`)."""
        offered = [record for record in self.known.values() if record.status != "discontinued"]
        if self.row.accept_losses or not offered:
            return
        if self.row.kind == "full" and not found:
            raise ProviderError("empty_answer", f"It sent an empty list, but {len(offered)} records were there before. Nothing was changed.")
        leaving = {entry.external_id for entry in found if entry.discontinued and not entry.errors and entry.external_id in self.known and self.known[entry.external_id].status != "discontinued"}
        if self.row.kind == "full":
            leaving |= {record.external_id for record in self.absent(seen) if self.is_gone(record.missing_count + 1)}
        share = self.source.max_loss_share if self.source else 20
        if len(leaving) > 1 and len(leaving) * 100 > share * len(offered):
            raise ProviderError("too_many_losses", f"It would discontinue {len(leaving)} of {len(offered)} records, more than the {share}% this category allows at once. Nothing was changed.")

    def miss(self, record):
        record.missing_count += 1
        if self.is_gone(record.missing_count):
            return self.discontinue(record, None, f"Missing from {record.missing_count} complete lists in a row")
        record.status, record.sync_status, record.last_sync_at, record.updated_at = "missing", "missing", self.at, self.at
        record.save(update_fields=["status", "sync_status", "missing_count", "last_sync_at", "updated_at"])
        self.note("missing", record, times=record.missing_count)

    # -- two of theirs with one code

    def find_shared_codes(self):
        if self.category.scope == INSTITUTION:
            return
        by_code = {}
        for record in self.known.values():
            if record.external_code and record.status != "discontinued" and not record.ignored:
                by_code.setdefault(record.external_code, []).append(record)
        shared = {record.id for records in by_code.values() if len(records) > 1 for record in records}
        accepted = set(Conflict.objects.filter(record_id__in=shared, kind="duplicate_code", status="resolved", resolution="keep_both").values_list("record_id", "external_value"))
        for record in (record for record in self.known.values() if record.id in shared and (record.id, record.external_code) not in accepted):
            _, made = Conflict.objects.get_or_create(record=record, kind="duplicate_code", field="", status="open", defaults={"external_value": record.external_code, "run": self.row})
            if made:
                self.note("conflict", record, code=record.external_code)
        Conflict.objects.filter(record__connection=self.row.connection, record__category=self.row.category, kind="duplicate_code", status="open").exclude(record_id__in=shared).update(
            status="resolved", resolution="source_corrected", resolved_by_name="System", resolved_at=self.at)


def hold(connection_id, category):
    """One writer at a time for a category of a connection, until this transaction ends."""
    with database.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"los:integrations:{connection_id}:{category}"])


def apply(row, lease, mapping, found, at):
    hold(row.connection_id, row.category)
    mine = SyncRun.objects.select_for_update().filter(id=row.id, lease=lease, status="running").first()
    if not mine:
        raise LeaseLost
    if not Mapping.objects.filter(id=mapping.id, status="active").exists() or not Connection.objects.filter(id=row.connection_id, status="active", config_version=row.connection.config_version).exists():
        raise ProviderError("changed_meanwhile", "The connection or its mapping was changed while this was running.", retryable=True)
    source = Source.objects.filter(category=row.category, connection=row.connection).first()
    intake, seen = Intake(row, mapping, source, at), {entry.external_id for entry in found if entry.external_id}
    intake.counts["received"] = len(found)
    intake.refuse_losses(found, seen)
    for entry in found:
        intake.take(entry)
    if row.kind == "full" and not any(not entry.external_id for entry in found):  # one without an identifier could be any of those that seem absent
        for record in intake.absent(seen):
            intake.miss(record)
    if row.kind == "incremental":
        # It was asked what changed, and didn't name these: they are still what they were.
        waiting = RecordVersion.objects.filter(status="pending").values("record_id")
        Record.objects.filter(connection=row.connection, category=row.category, status="active", sync_status__in=("synced", "conflict"), confirmed_at__isnull=False).exclude(external_id__in=seen).exclude(id__in=waiting).update(confirmed_at=at)
    intake.find_shared_codes()
    SyncItem.objects.bulk_create(intake.items, batch_size=500)
    return finish(mine, intake, at)


def finish(row, intake, at):
    counts = intake.counts
    useless = counts["received"] > 0 and counts["invalid"] == counts["received"]
    row.status = "failed" if useless else "partial" if counts["invalid"] else "succeeded"
    row.counts, row.mapping, row.lease, row.finished_at = counts, intake.mapping, None, timezone.now()
    row.error_code, row.error_message = ("all_invalid", "Not one record could be used. Check the mapping.") if useless else ("some_invalid", f"{counts['invalid']} records could not be used.") if counts["invalid"] else (None, None)
    row.save(update_fields=["status", "counts", "mapping", "lease", "finished_at", "error_code", "error_message"])
    state = SyncState.objects.select_for_update().get(connection=row.connection, category=row.category)
    if useless:
        state.failures += 1
    elif row.kind != "single":
        state.failures, state.noticed_at, state.last_success_at, state.cursor = 0, None, at, (at - OVERLAP).isoformat()
        if row.kind == "full":
            state.last_full_at, state.last_full_mapping = at, intake.mapping.id
    state.save()
    record_audit(action="integrations.sync_finished", entity_type="integration_sync", entity_id=row.id,
        detail={"requestedBy": row.requested_by_name, "connection": row.connection.key, "category": row.category, "kind": row.kind, "status": row.status, "counts": counts})
    label, waiting = CATEGORIES[row.category].label, RecordVersion.objects.filter(status="pending", run=row).count()
    if waiting:
        transaction.on_commit(lambda: governance.tell(governance.APPROVE, f"{label}: {waiting} to approve", f"{row.connection.name} sent new or changed records. They aren’t used until somebody approves them."))
    if counts["invalid"] or counts["conflict"]:
        transaction.on_commit(lambda: governance.tell(governance.MANAGE, f"{label} need attention", f"{row.connection.name}: {counts['invalid']} records could not be used, and {counts['conflict']} conflicts need settling."))
    return row.status


# ---------------------------------------------------------------------------
# The schedule
# ---------------------------------------------------------------------------


def tick():
    """Every minute: picks up what was interrupted, tries again what is due, and starts what the schedules ask for.
    Running it twice at once does no harm; the lock only saves the work."""
    if not kv.set(TICK_KEY, 1, ex=50, nx=True):
        return None
    at = timezone.now()
    done = {"recovered": recover(at), "started": restart(at) + start_due(at), "expired": expire_overrides(at)}
    warn_stale(at)
    warn_unrecorded()
    prune(at)
    kv.set(SCHEDULED_KEY, at.isoformat(), ex=2 * 60 * 60)
    return done


def scheduled_at():
    """When the tick last ran, or None: never, or Redis can't say, in which case nothing is being scheduled either."""
    try:
        last = kv.get(SCHEDULED_KEY)
    except Exception:  # noqa: BLE001 - Redis is down
        return None
    return dt.datetime.fromisoformat(last) if isinstance(last, str) else None


def scheduler_running(at):
    last = scheduled_at()
    return last, bool(last and at - last < SCHEDULER_QUIET)


def recover(at):
    """Runs whose worker went quiet. Nothing of theirs was written, so they start again, or end as failed."""
    count = 0
    for row in SyncRun.objects.filter(status="running", heartbeat_at__lt=at - LEASE):
        error = ProviderError("interrupted", "The worker stopped before this was finished.", retryable=True)
        count += give_up(row, row.lease, error) != "lease_lost"
    return count


def restart(at):
    from .tasks import synchronise
    # A queued run nobody has started in five minutes lost its message.
    ids = SyncRun.objects.filter(Q(status="retrying", next_attempt_at__lte=at) | Q(status="queued", created_at__lt=at - dt.timedelta(minutes=5))).values_list("id", flat=True)
    for id in (ids := list(ids)):
        enqueue(synchronise, str(id))
    return len(ids)


def start_due(at):
    count = 0
    sources = Source.objects.filter(connection__status="active", sync_every_minutes__isnull=False).select_related("connection")
    states = {(state.connection_id, state.category): state for state in SyncState.objects.all()}
    for source in sources:
        state, mapping = states.get((source.connection_id, source.category)), active_mapping(source.connection, source.category)
        if not mapping or state and state.last_attempt_at and state.last_attempt_at + dt.timedelta(minutes=source.sync_every_minutes) > at:
            continue
        if SyncRun.objects.filter(connection=source.connection, category=source.category, status__in=SyncRun.OPEN).exists():
            continue
        recent = state and state.cursor and state.last_full_at and state.last_full_mapping == mapping.id and state.last_full_at + dt.timedelta(hours=source.full_every_hours) > at
        kind = "incremental" if recent and mapping.request.get("since") else "full"
        try:
            request_run(source.connection, source.category, kind, trigger="schedule")
            count += 1
        except Exception:  # noqa: BLE001 - one category must not stop the others
            log.warning("[integrations] %s could not be scheduled", source.category, exc_info=True)
    return count


def expire_overrides(at):
    ended = list(Override.objects.filter(status="active", expires_at__lte=at).select_related("record"))
    for override in ended:
        versions.end_override(override, "System", "It expired")
        Conflict.objects.filter(record=override.record, kind="override", field=override.field, status="open").update(status="resolved", resolution="override_expired", resolved_by_name="System", resolved_at=at)
        record_audit(action="integrations.override_expired", entity_type="configuration_record", entity_id=override.record_id, detail={"category": override.record.category, "field": override.field})
    for record in {override.record_id: override.record for override in ended}.values():
        try:
            versions.refile_rules(record, None)  # buyout or consolidation rules: the draft goes back to the source's
        except HttpError:
            log.warning("[integrations] the loan buyout rules refused %s after an override expired", record.category, exc_info=True)
    return len(ended)


def stale_records(source, at):
    """Records of a category in force that the source hasn't confirmed for longer than its policy allows."""
    if not source.max_age_minutes:
        return Record.objects.none()
    return Record.objects.filter(connection_id=source.connection_id, category=source.category, internal_key__isnull=False, ignored=False, versions__status="approved").exclude(status="discontinued").filter(
        Q(confirmed_at__isnull=True) | Q(confirmed_at__lt=at - dt.timedelta(minutes=source.max_age_minutes))).distinct()


def warn_stale(at):
    for source in Source.objects.filter(connection__isnull=False, max_age_minutes__isnull=False).select_related("connection"):
        count, hours = stale_records(source, at).count(), governance.policy()["notifications"]["repeatHours"]
        if count and kv.set(f"los:integrations:stale:{source.category}", 1, ex=hours * 3600, nx=True):
            label = CATEGORIES[source.category].label
            result = "Ours are used instead, as the policy says." if source.when_unavailable == "use_internal" else "New applications that need them are stopped until they are confirmed again."
            governance.tell(governance.MANAGE, f"{label} are too old to rely on", f"{source.connection.name} hasn’t confirmed {count} of them for {source.max_age_minutes} minutes or more. {result}")


def warn_unrecorded():
    """Applications that something other than this backend filed while another system is a source (health.py)."""
    from .health import unrecorded
    found, hours = unrecorded(), governance.policy()["notifications"]["repeatHours"]
    if found["count"] and kv.set("los:integrations:unrecorded", 1, ex=hours * 3600, nx=True):
        governance.tell(governance.MANAGE, "Applications were filed outside this backend", found["problems"][0])


def prune(at):
    if kv.set("los:integrations:pruned", 1, ex=24 * 60 * 60, nx=True):
        SyncItem.objects.filter(created_at__lt=at - dt.timedelta(days=governance.policy()["history"]["itemDays"])).delete()
