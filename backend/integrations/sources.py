"""Deciding where a category comes from.

A switch is proposed by one person and approved by another, and is refused while any blocking check fails, both
times. When it goes through, one transaction pins every application already filed to what was in force just before
(snapshots.py), keeps the old arrangement for a rollback, and puts the new one in force. Several categories can be
switched together, which is how the whole LOS is moved to an LMS or a core banking system.

Taking something out of use is immediate, for anybody who manages integrations. Bringing it back is a change like
any other."""
from django.conf import settings
from django.db import connection as database
from django.utils import timezone

from core.audit import record_audit
from applications.products import build_collateral_catalog, build_products
from core.http import fail
from core.settings_store import get_setting, merge_deep
from staff.db import fetch_one
from staff.notify import OPEN_STATUSES

from . import credentials, versions
from .categories import CATEGORIES, COLLATERAL, INSTITUTION, PRODUCT, categories_of
from .changes import kind, propose
from .effective import PROBLEMS, Configuration
from .governance import choice, whole
from .models import Change, Conflict, Connection, Override, Record, RecordVersion, Source, SyncRun, SyncState
from .snapshots import differences, pin_existing
from .sync import active_mapping, hold, scheduler_running, stale_records

YEAR = 366 * 24 * 60
FIELDS = {name for category in CATEGORIES.values() for name in category.by_name}


def field_list(value):
    """None (an override may replace any field), or the fields it may replace, each named once."""
    if value is None:
        return None
    if not isinstance(value, list) or not value or len(value) > len(FIELDS) or not all(isinstance(name, str) for name in value):
        raise ValueError("overridableFields is null (any field) or a list of the fields an override may replace. To allow none, the ownership is external_read_only.")
    unknown = sorted(set(value) - FIELDS)
    if unknown:
        raise ValueError(f"overridableFields: “{unknown[0]}” isn’t a field of any category.")
    if len(set(value)) != len(value):
        raise ValueError("overridableFields names each field once.")
    return sorted(value)


POLICY = {  # our name: (column, usual, check)
    "ownership": ("ownership", "external_read_only", lambda value: choice(value, Source.OWNERSHIP, "ownership")),
    "activation": ("activation", "approval_required", lambda value: choice(value, Source.ACTIVATION, "activation")),
    "conflicts": ("conflicts", "manual", lambda value: choice(value, Source.CONFLICTS, "conflicts")),
    "whenUnavailable": ("when_unavailable", "suspend", lambda value: choice(value, Source.UNAVAILABLE, "whenUnavailable")),
    "internalRecords": ("internal_records", "withdraw", lambda value: choice(value, Source.INTERNAL_RECORDS, "internalRecords")),
    "maxAgeMinutes": ("max_age_minutes", None, lambda value: whole(value, 5, YEAR, "maxAgeMinutes")),
    "syncEveryMinutes": ("sync_every_minutes", None, lambda value: None if value is None else whole(value, 5, 30 * 24 * 60, "syncEveryMinutes")),
    "fullEveryHours": ("full_every_hours", 24, lambda value: whole(value, 1, 30 * 24, "fullEveryHours")),
    "missingAfter": ("missing_after", None, lambda value: None if value is None else whole(value, 2, 100, "missingAfter")),
    "maxLossShare": ("max_loss_share", 20, lambda value: whole(value, 0, 100, "maxLossShare")),
    "overridableFields": ("overridable_fields", None, field_list),
}


def check_policy(value, current=None, categories=None):
    """A whole policy from what was sent, over the one in force or the usual one. ValueError in words for a person.
    With `categories`, every field it lets an override replace must be one of theirs."""
    unknown = sorted(set(value) - set(POLICY))
    if unknown:
        raise ValueError(f"“{unknown[0]}” isn’t part of a source’s policy. It has: {', '.join(POLICY)}.")
    given = {name: value.get(name, (current or {}).get(name, usual)) for name, (_, usual, _) in POLICY.items()}
    if given["maxAgeMinutes"] is None:
        raise ValueError("maxAgeMinutes is needed: how long what the source said can be relied on without hearing from it again.")
    kept = {name: check(given[name]) for name, (_, _, check) in POLICY.items()}
    if kept["syncEveryMinutes"] and kept["syncEveryMinutes"] >= kept["maxAgeMinutes"]:
        raise ValueError("syncEveryMinutes must be less than maxAgeMinutes, or everything would be too old between two synchronisations.")
    if kept["overridableFields"] and categories is not None:
        theirs = {name for key in categories for name in CATEGORIES[key].by_name}
        foreign = [name for name in kept["overridableFields"] if name not in theirs]
        if foreign:
            raise ValueError(f"overridableFields: “{foreign[0]}” isn’t a field of {names(categories)}.")
    return kept


def overrides_in_the_way(category, connection_id, policy):
    """Whether values of ours are in use that this policy wouldn't let stand."""
    active = Override.objects.filter(record__connection_id=connection_id, record__category=category, status="active")
    if policy["ownership"] == "external_read_only":
        return active.exists()
    return policy.get("overridableFields") is not None and active.exclude(field__in=policy["overridableFields"]).exists()


def policy_of(source):
    return {name: getattr(source, column) for name, (column, _, _) in POLICY.items()}


def columns(policy):
    return {POLICY[name][0]: value for name, value in policy.items()}


def brief(connection):
    return {"id": connection.id, "key": connection.key, "name": connection.name, "systemType": connection.system_type, "environment": connection.environment, "status": connection.status} if connection else None


# ---------------------------------------------------------------------------
# Showing them
# ---------------------------------------------------------------------------


def describe(category, source, state=None, at=None):
    at, external = at or timezone.now(), bool(source and source.connection_id)
    counts = {}
    if external:
        records = Record.objects.filter(connection_id=source.connection_id, category=category.key)
        counts = {"records": records.count(), "notMatched": records.filter(internal_key__isnull=True, ignored=False).exclude(status="discontinued").count(), "stale": stale_records(source, at).count(),
            "pending": RecordVersion.objects.filter(record__in=records, status="pending").count(), "openConflicts": Conflict.objects.filter(record__in=records, status="open").count(),
            "overrides": Override.objects.filter(record__in=records, status="active").count()}
    return {"category": category.key, "label": category.label, "appliesTo": category.scope, "effect": category.effect, "managedIn": category.home or "integrations", "source": "external" if external else "internal",
        "connection": brief(source.connection) if external else None, "policy": policy_of(source) if external else None, "suspended": bool(source and source.suspended_at), "suspendedReason": source.suspended_reason if source else None,
        "switchedAt": source.switched_at if source else None, "switchedByName": source.switched_by_name if source else None, "canRollBack": bool(source and source.previous),
        "lastSuccessAt": state.last_success_at if state else None, "lastFullAt": state.last_full_at if state else None, "failures": state.failures if state else 0, "counts": counts}


def every_source():
    rows = {row.category: row for row in Source.objects.select_related("connection")}
    states = {(state.connection_id, state.category): state for state in SyncState.objects.all()}
    return [describe(category, rows.get(key), states.get((rows[key].connection_id, key)) if key in rows else None) for key, category in CATEGORIES.items()]


def mode():
    """What the arrangement amounts to: everything from here, everything from one kind of system, or a mixture."""
    external = dict(Source.objects.filter(connection__isnull=False).values_list("category", "connection__system_type"))
    if not external:
        return "internal"
    kinds = set(external.values())
    return kinds.pop() if len(external) == len(CATEGORIES) and kinds <= {"lms", "core_banking"} and len(kinds) == 1 else "hybrid"


# ---------------------------------------------------------------------------
# What a switch would need, and what it would do
# ---------------------------------------------------------------------------


def check(key, label, ok, detail, *, category=None, blocking=True):
    return {"key": key, "label": label, "category": category, "ok": bool(ok), "blocking": blocking, "detail": detail}


def some(names, most=5):
    names = [str(name) for name in names]
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def category_checks(category, connection, policy):
    key, about, at = category.key, {"category": category.key}, timezone.now()
    yield check("capability", "The connection offers this category", key in connection.capabilities, "It is in the connection’s capabilities." if key in connection.capabilities else "Add it to the connection’s capabilities.", **about)
    mapping = active_mapping(connection, key)
    yield check("mapping", "Its mapping is published", mapping, f"Version {mapping.number}." if mapping else "Draft a mapping, try it, and have it published.", **about)
    state = SyncState.objects.filter(connection=connection, category=key).first()
    run = SyncRun.objects.filter(connection=connection, category=key, kind="full", finished_at__isnull=False).order_by("-finished_at").first()
    fresh = state and state.last_full_at and mapping and state.last_full_mapping == mapping.id and run and run.status == "succeeded" and (at - state.last_success_at).total_seconds() <= policy["maxAgeMinutes"] * 60
    yield check("synced", "It has been retrieved in full with this mapping, without a single bad record, recently enough to rely on", fresh,
        f"Last retrieved in full {state.last_full_at.isoformat(timespec='minutes')}." if fresh else f"The last full synchronisation ended as {run.status}: {run.error_message}" if run and run.error_message else "Run a full synchronisation.", **about)
    records = list(Record.objects.filter(connection=connection, category=key, ignored=False).exclude(status="discontinued"))
    names = {record.id: record.label or record.external_code or record.external_id for record in records}
    loose = [names[record.id] for record in records if not record.internal_key]
    yield check("matched", "Every record is matched to one of ours, or set aside", not loose, f"Not matched: {some(loose)}." if loose else f"{len(records)} records are matched.", **about)
    approved = set(RecordVersion.objects.filter(record_id__in=names, status="approved").values_list("record_id", flat=True))
    waiting = set(RecordVersion.objects.filter(record_id__in=names, status="pending").values_list("record_id", flat=True)) | {id for id in names if id not in approved}
    yield check("approved", "Every record has been approved, and none is waiting", records and not waiting, f"Waiting: {some(names[id] for id in waiting)}." if waiting else "All of them." if records else "There is no record to use.", **about)
    conflicts = Conflict.objects.filter(record__connection=connection, record__category=key, status="open").count()
    yield check("conflicts", "No conflict is open", not conflicts, f"{conflicts} to settle." if conflicts else "None.", **about)


def planned(categories, connection, policy):
    """The sources as they would be, without saving anything."""
    rest = list(Source.objects.filter(connection__isnull=False).exclude(category__in=categories).select_related("connection"))
    return rest + ([Source(category=key, connection=connection, **columns(policy)) for key in categories] if connection else [])


def impact(before, after):
    """Product by product and type by type, what applicants would see differently."""
    old, found = {product["id"]: product for product in before.products}, []
    for product in after.products:
        was = old.get(product["id"])
        changed = differences({key: entry for key, entry in (was or {}).items() if key not in ("steps", "documents")}, {key: entry for key, entry in product.items() if key not in ("steps", "documents")}) if was else {}
        if was and not changed or product["deleted"]:
            continue
        found.append({"id": product["id"], "name": product["name"], "new": was is None, "offeredNow": bool(was and was["enabled"]), "offeredAfter": product["enabled"], "changes": changed,
            "problems": [{**problem, "detail": PROBLEMS[problem["problem"]]} for problem in after.problems.get(product["id"], [])]})
    types_before, types_after = ({entry["key"]: entry for entry in configuration.catalog["types"]} for configuration in (before, after))
    return {"products": found, "collateralTypes": [{"key": key, "label": entry["label"], "changes": differences(types_before.get(key, {}), entry)} for key, entry in types_after.items() if types_before.get(key) != entry]}


def assess(categories, connection, policy, *, routes=True):
    """Every check, and what the switch would do. Nothing is changed by asking."""
    checks = []
    if connection:
        checks.append(check("environment", "A live LOS only takes its configuration from a live system", not settings.IS_PRODUCTION or connection.environment == "production", f"This connection is to a {connection.environment} system."))
        checks.append(check("connection", "The connection is in service, and tested as it is now", connection.status == "active" and connection.tested, f"{connection.name} is in service." if connection.status == "active" and connection.tested else "Test it and have it put into service."))
        checks += deployment_checks(connection)
        for key in categories:
            checks += category_checks(CATEGORIES[key], connection, policy)
    before, after = Configuration(), Configuration(planned(categories, connection, policy))
    effect = impact(before, after)
    offered = [product["name"] for product in after.products if product["enabled"]]
    checks.append(check("offered", "At least one product would still be offered", offered, f"{len(offered)} would be." if offered else "Every product would be switched off."))
    lost = [product["name"] for product in effect["products"] if product["offeredNow"] and not product["offeredAfter"]]
    checks.append(check("lost", "Nothing offered today would stop being offered", not lost, f"These would stop: {some(lost)}." if lost else "Nothing would.", blocking=False))
    if connection and routes:
        checks += route_checks()
    counts = fetch_one("""SELECT count(*)::int AS applications, count(*) FILTER (WHERE a.status = ANY(%s::text[]))::int AS open FROM applications a
        WHERE NOT EXISTS (SELECT 1 FROM application_configurations c WHERE c.application_id = a.id AND c.pinned)""", [OPEN_STATUSES])
    return {"ready": all(entry["ok"] for entry in checks if entry["blocking"]), "checks": checks, "impact": {**effect, "applicationsToPin": counts["applications"], "openApplicationsToPin": counts["open"]}}


def route_checks():
    """Node knows nothing of this, and would go on offering Settings' own products on any route it still answers."""
    from applications import activation
    ran = activation.node_ran_lately()
    yield activation.routes_check()
    yield check("nodeJobs", "The other backend runs no background work", not ran, "The previous backend ran the daily maintenance in the last two days. Stop its scheduler or cron job first." if ran else "No sign of it in the last two days.")


def deployment_checks(connection):
    """What the deployment must have before anything comes from another system: checked here, not only written down
    (CUTOVER.md §2)."""
    last, running = scheduler_running(timezone.now())
    yield check("scheduler", "The scheduler is running: beat, and a worker to take its work", running,
        f"It last ran at {timezone.localtime(last):%H:%M}." if running else "Nothing has been scheduled for five minutes. Start the worker and beat first: without them nothing is retried, recovered, refreshed or expired.")
    unreadable = credentials.unreadable(connection.secrets)
    yield check("credentials", "This deployment can read the connection’s credentials", not unreadable,
        f"{unreadable} can’t be read with this deployment’s LOS_SECRETS_KEY, which has changed since they were entered. Enter them again." if unreadable else "It can.")
    role = fetch_one("""SELECT r.rolsuper AS superuser, pg_has_role(current_user, c.relowner, 'USAGE') AS owner FROM pg_roles r, pg_class c
        WHERE r.rolname = current_user AND c.oid = 'configuration_record_versions'::regclass""")
    owns = bool(role and (role["superuser"] or role["owner"]))
    yield check("databaseRole", "The LOS connects with a role of its own, not as the owner of its tables", not owns,
        "It connects as the tables’ owner or a superuser, which could switch off what keeps approved versions unchanged. Give it a role of its own (SECURITY.md §4)." if owns else "It does.", blocking=False)


def require_routes(change):
    """Asked again when a switch to another system is approved, before its transaction: it takes a moment, and holds nothing."""
    to = change.payload.get("connectionId") if change.kind == "source.switch" else (change.after or {}).get(change.subject, {}).get("connectionId") if change.kind == "source.rollback" else None
    if to:
        connection = Connection.objects.filter(id=to).first()
        require_ready({"checks": [*route_checks(), *(deployment_checks(connection) if connection else ())]}, "This can’t be switched now.")


def require_ready(found, words):
    failed = [entry for entry in found["checks"] if entry["blocking"] and not entry["ok"]]
    if failed:
        fail(409, f"{words} " + " ".join(f"{entry['label']}: {entry['detail']}" for entry in failed[:6]), "not_ready", {"checks": found["checks"]})


# ---------------------------------------------------------------------------
# Switching
# ---------------------------------------------------------------------------


def one_at_a_time():
    with database.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended('los:integrations:sources', 0))")


def arrangement(source):
    return {"connectionId": str(source.connection_id) if source and source.connection_id else None, "connection": source.connection.name if source and source.connection_id else "The LOS", "policy": policy_of(source) if source and source.connection_id else None}


def current(categories):
    rows = {row.category: row for row in Source.objects.filter(category__in=categories).select_related("connection")}
    return {key: arrangement(rows.get(key)) for key in categories}


def names(categories):
    return some([CATEGORIES[key].label for key in categories])


def propose_switch(request, actor, categories, connection, policy, reason):
    before = current(categories)
    target = {"connectionId": str(connection.id) if connection else None, "connection": connection.name if connection else "The LOS", "policy": policy if connection else None}
    if all(entry == target for entry in before.values()):
        fail(409, "That is where it already comes from.", "unchanged")
    overlapping = [change for change in Change.objects.filter(kind__in=("source.switch", "source.rollback", "source.policy"), status="pending") if set(change.subject.split(",")) & set(categories)]
    if overlapping:
        fail(409, "A change to one of these categories is already waiting for a decision. Decide or withdraw it first.", "change_pending")
    found = assess(categories, connection, policy)
    require_ready(found, "This can’t be switched yet.")
    return propose(request, actor, "source.switch", ",".join(categories), title=f"{names(categories)}: from {target['connection']}", reason=reason, payload={"categories": categories, "connectionId": target["connectionId"], "policy": target["policy"]},
        before=before, after={key: target for key in categories}, checks=found["checks"])


def put_in_force(change, actor, categories, connection, policy, words):
    one_at_a_time()
    policy = policy or {name: usual for name, (_, usual, _) in POLICY.items()}
    if connection:
        connection = Connection.objects.select_for_update().get(id=connection.id)
        for key in sorted(categories):
            hold(connection.id, key)  # no synchronisation changes what is being checked
    found = assess(categories, connection, policy, routes=False)  # require_routes() has asked, before this transaction
    require_ready(found, words)
    before, pinned = Configuration(), None
    if any(CATEGORIES[key].scope != INSTITUTION for key in categories):
        pinned = pin_existing(before, f"Before {change.title}"[:300])
    rows = {row.category: row for row in Source.objects.select_for_update(of=("self",)).filter(category__in=categories).select_related("connection")}
    for key in categories:
        row = rows.get(key)
        values = {**columns(policy), "connection": connection, "previous": arrangement(row), "version": (row.version if row else 0) + 1, "switched_at": timezone.now(), "switched_by_name": actor["name"], "updated_at": timezone.now(),
            "suspended_at": None, "suspended_reason": None, "suspended_by_name": None}
        source, _ = Source.objects.update_or_create(category=key, defaults=values)
        if connection and CATEGORIES[key].effect == "proposed":
            record = Record.objects.filter(category=key, connection=connection, internal_key__isnull=False, ignored=False, status="active").first()
            versions.propose_rules(key, actor, {**versions.approved_version(record).values, **versions.ours(record, source)}, connection.name)
    return {"applicationsPinned": pinned}


def connection_for(id):
    found = Connection.objects.filter(id=id).first() if id else None
    if id and not found:
        fail(409, "That connection doesn’t exist any more.", "stale")
    return found


@kind("source.switch", "Changing where a category comes from", "sources")
def switch(change, actor):
    payload = change.payload
    return put_in_force(change, actor, payload["categories"], connection_for(payload["connectionId"]), payload["policy"], "This can’t be switched now.")


def propose_rollback(request, actor, category, reason):
    source = Source.objects.filter(category=category.key).select_related("connection").first()
    if not source or not source.previous:
        fail(409, "There is no earlier arrangement to go back to.", "nothing_to_roll_back")
    before = source.previous
    connection = connection_for(before["connectionId"])
    found = assess([category.key], connection, before["policy"] or {})
    require_ready(found, "It can’t go back yet.")
    return propose(request, actor, "source.rollback", category.key, title=f"{category.label}: back to {before['connection']}", reason=reason, payload={"version": source.version}, before={category.key: arrangement(source)}, after={category.key: before}, checks=found["checks"])


@kind("source.rollback", "Going back to the earlier source", "sources")
def roll_back(change, actor):
    source = Source.objects.filter(category=change.subject).select_related("connection").first()
    if not source or source.version != change.payload["version"]:
        fail(409, "Its source has changed since this was proposed. Reject it and propose it again.", "stale")
    before = source.previous
    return put_in_force(change, actor, [source.category], connection_for(before["connectionId"]), before["policy"], "It can’t go back now.")


# ---------------------------------------------------------------------------
# The policy of a category that is already external
# ---------------------------------------------------------------------------


def propose_policy(request, actor, category, value, reason):
    source = Source.objects.filter(category=category.key, connection__isnull=False).first()
    if not source:
        fail(409, "This category comes from the LOS itself, so it has no such policy.", "not_external")
    before = policy_of(source)
    try:
        after = check_policy(value, before, [category.key])
    except ValueError as error:
        fail(400, str(error), "invalid_input")
    changed = [name for name in POLICY if before[name] != after[name]]
    if not changed:
        fail(400, "Nothing differs from the policy in force.", "unchanged")
    if {"ownership", "overridableFields"} & set(changed) and overrides_in_the_way(category.key, source.connection_id, after):
        fail(409, "Some values of ours are in use in place of theirs that this policy wouldn’t allow. End those overrides first.", "overrides_active")
    return propose(request, actor, "source.policy", category.key, title=f"{category.label}: a new policy", reason=reason, payload={"policy": after, "version": source.version}, before={name: before[name] for name in changed}, after={name: after[name] for name in changed})


@kind("source.policy", "Changing a source’s policy", "sources")
def change_policy(change, actor):
    one_at_a_time()
    source = Source.objects.select_for_update().filter(category=change.subject, connection__isnull=False).first()  # an override's approval waits for this
    if source and overrides_in_the_way(change.subject, source.connection_id, change.payload["policy"]):
        fail(409, "Values of ours that this policy wouldn’t allow came into use while it waited. End those overrides, or reject this.", "overrides_active")
    changed = Source.objects.filter(category=change.subject, connection__isnull=False, version=change.payload["version"]).update(**columns(change.payload["policy"]), version=change.payload["version"] + 1, updated_at=timezone.now())
    if not changed:
        fail(409, "Its source or policy has changed since this was proposed. Reject it and propose it again.", "stale")


# ---------------------------------------------------------------------------
# Out of use, and back
# ---------------------------------------------------------------------------


def suspend(request, actor, category, reason):
    changed = Source.objects.filter(category=category.key, connection__isnull=False, suspended_at__isnull=True).update(suspended_at=timezone.now(), suspended_reason=reason, suspended_by_name=actor["name"], updated_at=timezone.now())
    if not changed:
        fail(409, "Only a category that comes from another system, and isn’t suspended yet, can be suspended.", "invalid_state")
    record_audit(request=request, actor=actor, action="integrations.source_suspended", entity_type="configuration_source", entity_id=category.key, detail={"reason": reason})


def propose_resume(request, actor, category, reason):
    source = Source.objects.filter(category=category.key, suspended_at__isnull=False).first()
    if not source:
        fail(409, "It isn’t suspended.", "invalid_state")
    return propose(request, actor, "source.resume", category.key, title=f"{category.label}: back in use", reason=reason, before={"suspended": True, "reason": source.suspended_reason, "by": source.suspended_by_name}, after={"suspended": False})


@kind("source.resume", "Bringing a suspended category back", "sources")
def resume(change, actor):
    if not Source.objects.filter(category=change.subject, suspended_at__isnull=False).update(suspended_at=None, suspended_reason=None, suspended_by_name=None, updated_at=timezone.now()):
        fail(409, "It isn’t suspended any more.", "stale")


def check_settings(key, value):
    """Refuses a save in Settings that would change a figure another system is the source of: it would have no effect,
    and would look as if it had. A page that sends every product back as it read it changes nothing, so it still saves."""
    if key not in ("products", "collateral"):
        return
    configuration = Configuration()
    if not configuration.overlay.sources:
        return
    stored = get_setting(key)
    after = merge_deep(stored, value)
    if key == "products":
        scope, now, next, used = PRODUCT, *({entry["id"]: entry for entry in entries} for entries in (build_products(stored), build_products(after), configuration.products))
    else:
        scope, now, next, used = COLLATERAL, *({entry["key"]: entry for entry in entries} for entries in (build_collateral_catalog(stored)["types"], build_collateral_catalog(after)["types"], configuration.catalog["types"]))
    for category in categories_of(scope):
        for id in next:
            entry = configuration.overlay.find(category.key, id) if category.home and id in now else None
            if not entry or not entry.external or entry.fallback or not entry.version:
                continue
            for field in category.fields:
                if field.path and field.name in entry.version.values and reach(next[id], field.path) not in (reach(now[id], field.path), reach(used.get(id), field.path)):
                    label = next[id].get("name") or next[id].get("label")
                    fail(400, f"{label}: “{field.label}” comes from {entry.source.connection.name}, so it can’t be changed here. Change it there, or propose an override.", "externally_owned",
                        {"category": category.key, "field": field.name, "connection": entry.source.connection.key})


def reach(value, path):
    for name in path:
        value = value.get(name) if isinstance(value, dict) else None
    return value
