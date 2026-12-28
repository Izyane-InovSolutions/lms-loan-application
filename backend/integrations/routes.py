"""The endpoints (docs/integrations/ADMIN-GUIDE.md). Django only: Node has none of them, and none of Node's changes.

A handler says who may ask, reads what was sent and calls one service. Everything a change means, and who else has
to agree to it, is the service's."""
from applications.records import find_visible_application
from core.contract import documented
from core.http import fail, set_header
from core.rbac import FORBIDDEN, require_user

from . import changes, connections, governance, health, mappings, records, selectors, serializers, snapshots, sources, sync, versions
from .categories import CATEGORIES
from .governance import APPROVE, MANAGE, SYNC, VIEW, require
from .mapping import DATES, ROUNDING, TRANSFORMS
from .models import Conflict, Connection, Override, Record, SyncRun
from .providers import adapters, transactions
from .selectors import found
from .serializers import read

V1 = "/api/v1/integrations"


def category_or_404(key):
    if key not in CATEGORIES:
        fail(404, "That isn’t a category. GET /integrations/catalogue lists them.", "not_found")
    return CATEGORIES[key]


def one_connection(id):
    return found(Connection, str(id), "That connection doesn’t exist.")


def one_record(id):
    return found(Record, id, "That record doesn’t exist.", "connection")


def proposal(change):
    """What a proposal answers: the change, or null when none was needed, and whether it waits for somebody."""
    return {"change": change, "waiting": bool(change) and change["status"] == "pending"}


@documented("GET", f"{V1}/catalogue")
def catalogue(request):
    user = require(request, VIEW)
    return {"categories": [category.described() for category in CATEGORIES.values()], "adapters": [{"key": adapter.key, "label": adapter.label} for adapter in adapters().values()],
        "transforms": [{"key": key, "label": label} for key, (label, _) in TRANSFORMS.items()], "rounding": list(ROUNDING), "dateFormats": list(DATES), "transactions": transactions.described(), "permissions": governance.permissions_of(user)}


# ---------------------------------------------------------------------------
# Connections and mappings
# ---------------------------------------------------------------------------


@documented("GET", f"{V1}/connections")
def list_connections(request):
    require(request, VIEW)
    return {"connections": connections.describe_all()}


@documented("POST", f"{V1}/connections")
def create_connection(request):
    actor = require(request, MANAGE)
    return connections.describe(connections.create(request, actor, read(serializers.NewConnection, request)))


@documented("GET", f"{V1}/connections/{{id}}")
def read_connection(request, id):
    require(request, VIEW)
    return connections.describe(one_connection(id))


@documented("PATCH", f"{V1}/connections/{{id}}")
def update_connection(request, id):
    actor, connection = require(request, MANAGE), one_connection(id)
    return connections.describe(connections.update(request, actor, connection.id, read(serializers.ConnectionChange, request)))


@documented("PUT", f"{V1}/connections/{{id}}/credentials")
def save_credentials(request, id):
    actor, connection = require(request, MANAGE), one_connection(id)
    return connections.describe(connections.save_credentials(request, actor, connection.id, read(serializers.Credentials, request)))


@documented("POST", f"{V1}/connections/{{id}}/test")
def test_connection(request, id):
    actor, connection = require(request, MANAGE), one_connection(id)
    return connections.test(request, actor, connection)


@documented("POST", f"{V1}/connections/{{id}}/activation")
def activate_connection(request, id):
    actor, connection, value, change = require(request, MANAGE), one_connection(id), read(serializers.Activation, request), None
    if value["active"]:
        change = connections.propose_activation(request, actor, connection, value["reason"])
    else:
        connections.deactivate(request, actor, connection.id, value["reason"])
    return {"connection": connections.describe(one_connection(id)), **proposal(change)}


@documented("GET", f"{V1}/connections/{{id}}/mappings/{{category}}")
def read_mapping(request, id, category):
    require(request, VIEW)
    return mappings.overview(one_connection(id), category_or_404(category))


@documented("PUT", f"{V1}/connections/{{id}}/mappings/{{category}}")
def save_mapping(request, id, category):
    actor, connection, entry = require(request, MANAGE), one_connection(id), category_or_404(category)
    mappings.save_draft(request, actor, connection, entry, read(serializers.MappingDraft, request))
    return mappings.overview(connection, entry)


@documented("POST", f"{V1}/connections/{{id}}/mappings/{{category}}/preview")
def preview_mapping(request, id, category):
    actor, connection, entry, value = require(request, MANAGE), one_connection(id), category_or_404(category), read(serializers.Preview, request)
    return mappings.preview(request, actor, connection, entry, which=value["mapping"], records=value.get("records"))


@documented("POST", f"{V1}/connections/{{id}}/mappings/{{category}}/publication")
def publish_mapping(request, id, category):
    actor, connection, entry = require(request, MANAGE), one_connection(id), category_or_404(category)
    return proposal(mappings.propose_publication(request, actor, connection, entry, read(serializers.Reason, request)["reason"]))


# ---------------------------------------------------------------------------
# Where each category comes from
# ---------------------------------------------------------------------------


@documented("GET", f"{V1}/sources")
def list_sources(request):
    require(request, VIEW)
    return {"mode": sources.mode(), "sources": sources.every_source()}


@documented("GET", f"{V1}/sources/{{category}}")
def read_source(request, category):
    require(request, VIEW)
    entry = category_or_404(category)
    return next(source for source in sources.every_source() if source["category"] == entry.key)


def considered(value):
    """(categories, connection or None, the whole policy) of a switch somebody is thinking of."""
    connection = one_connection(value["connectionId"]) if value["connectionId"] else None
    if not connection and value.get("policy"):
        fail(400, "policy goes with a connection: the LOS’s own configuration has none.", "invalid_input")
    try:
        return value["categories"], connection, sources.check_policy(value.get("policy") or {}, categories=value["categories"]) if connection else None
    except ValueError as error:
        fail(400, str(error), "invalid_input")


@documented("POST", f"{V1}/sources/assessment")
def assess_sources(request):
    require(request, MANAGE)
    return sources.assess(*considered(read(serializers.Assessment, request)))


@documented("POST", f"{V1}/sources/changes")
def change_sources(request):
    actor, value = require(request, MANAGE), read(serializers.SourceChange, request)
    return proposal(sources.propose_switch(request, actor, *considered(value), value["reason"]))


@documented("PUT", f"{V1}/sources/{{category}}/policy")
def change_source_policy(request, category):
    actor, entry, value = require(request, MANAGE), category_or_404(category), read(serializers.PolicyChange, request)
    return proposal(sources.propose_policy(request, actor, entry, value["policy"], value["reason"]))


@documented("POST", f"{V1}/sources/{{category}}/rollback")
def roll_source_back(request, category):
    actor, entry = require(request, MANAGE), category_or_404(category)
    return proposal(sources.propose_rollback(request, actor, entry, read(serializers.Reason, request)["reason"]))


@documented("POST", f"{V1}/sources/{{category}}/suspension")
def suspend_source(request, category):
    actor, entry, value = require(request, MANAGE), category_or_404(category), read(serializers.Suspension, request)
    return proposal((sources.suspend if value["suspended"] else sources.propose_resume)(request, actor, entry, value["reason"]))


# ---------------------------------------------------------------------------
# Synchronisations
# ---------------------------------------------------------------------------


@documented("GET", f"{V1}/syncs")
def list_syncs(request):
    require(request, VIEW)
    return selectors.list_runs(request.search_params)


@documented("POST", f"{V1}/syncs")
def start_sync(request):
    actor, value = require(request, SYNC), read(serializers.NewSync, request)
    if value["acceptLosses"] and APPROVE not in governance.permissions_of(actor):
        fail(403, FORBIDDEN, "forbidden")  # it lets many products go at once, which is a decision
    run = sync.request_run(one_connection(value["connectionId"]), value["category"], value["kind"], actor=actor, external_id=value.get("externalId"), request_key=value.get("requestKey"), accept_losses=value["acceptLosses"])
    return selectors.describe_run(run)


@documented("GET", f"{V1}/syncs/{{id}}")
def read_sync(request, id):
    require(request, VIEW)
    return selectors.run_detail(id, request.search_params)


@documented("POST", f"{V1}/syncs/{{id}}/cancellation")
def cancel_sync(request, id):
    actor, run = require(request, SYNC), found(SyncRun, id, "That synchronisation doesn’t exist.", "connection")
    sync.cancel(request, actor, run)
    run.refresh_from_db()
    return selectors.describe_run(run)


# ---------------------------------------------------------------------------
# Records, versions, overrides and conflicts
# ---------------------------------------------------------------------------


@documented("GET", f"{V1}/records")
def list_records(request):
    require(request, VIEW)
    return selectors.list_records(request.search_params)


@documented("GET", f"{V1}/records/{{id}}")
def read_record(request, id):
    require(request, VIEW)
    return selectors.record_detail(id)


@documented("PUT", f"{V1}/internal-records/{{category}}/{{key}}")
def save_internal_record(request, category, key):
    actor, entry, value = require(request, MANAGE), category_or_404(category), read(serializers.InternalRecord, request)
    record, version = records.save_internal(request, actor, entry, key, value["values"], effective_from=value.get("effectiveFrom"), effective_to=value.get("effectiveTo"), reason=value["reason"])
    return {"version": versions.describe(version, record), "waiting": version.status == "pending"}


@documented("POST", f"{V1}/records/{{id}}/match")
def match_record(request, id):
    actor, record, value = require(request, MANAGE), one_record(id), read(serializers.Match, request)
    change = records.match(request, actor, record, key=value.get("newProduct") or value.get("internalKey"), ignored=value["ignored"], new="newProduct" in value, reason=value.get("reason"))
    return {"record": records.describe(one_record(id)), **proposal(change)}


@documented("POST", f"{V1}/records/{{id}}/suspension")
def suspend_record(request, id):
    actor, record, value = require(request, MANAGE), one_record(id), read(serializers.Suspension, request)
    change = (records.suspend if value["suspended"] else records.propose_resume)(request, actor, record, value["reason"])
    return {"record": records.describe(one_record(id)), **proposal(change)}


@documented("POST", f"{V1}/records/{{id}}/overrides")
def override_record(request, id):
    actor, record, value = require(request, MANAGE), one_record(id), read(serializers.NewOverride, request)
    return proposal(records.propose_override(request, actor, record, value["field"], value["value"], reason=value["reason"], expires_at=value.get("expiresAt")))


@documented("GET", f"{V1}/versions")
def list_versions(request):
    require(request, VIEW)
    return selectors.list_versions(request.search_params)


@documented("POST", f"{V1}/versions/decisions")
def decide_versions(request):
    actor, value = require(request, APPROVE), read(serializers.VersionDecision, request)
    return {"versions": [versions.describe(version) for version in versions.decide(request, actor, value["versionIds"], value["decision"], value["note"])]}


@documented("GET", f"{V1}/overrides")
def list_overrides(request):
    require(request, VIEW)
    return selectors.list_overrides(request.search_params)


@documented("POST", f"{V1}/overrides/{{id}}/withdrawal")
def withdraw_override(request, id):
    actor, override = require(request, MANAGE), found(Override, id, "That override doesn’t exist.", "record")
    return proposal(records.propose_withdrawal(request, actor, override, read(serializers.Reason, request)["reason"]))


@documented("GET", f"{V1}/conflicts")
def list_conflicts(request):
    require(request, VIEW)
    return selectors.list_conflicts(request.search_params)


@documented("POST", f"{V1}/conflicts/{{id}}/resolution")
def resolve_conflict(request, id):
    actor, conflict, value = require(request, APPROVE), found(Conflict, id, "That conflict doesn’t exist."), read(serializers.Resolution, request)
    return records.describe_conflict(records.resolve(request, actor, conflict.id, value["resolution"], value["note"]))


# ---------------------------------------------------------------------------
# Changes, the rules about them, and health
# ---------------------------------------------------------------------------


def reader_of_changes(request):
    """Whoever may see changes: integrations people, and those who decide about cases (for a case's amendment)."""
    user = require_user(request, staff=True)
    if not selectors.kinds_for(user):
        fail(403, FORBIDDEN, "forbidden")
    return user


@documented("GET", f"{V1}/changes")
def list_changes(request):
    return selectors.list_changes(reader_of_changes(request), request.search_params)


@documented("GET", f"{V1}/changes/{{id}}")
def read_change(request, id):
    return changes.present(selectors.one_change(reader_of_changes(request), id), full=True)


@documented("POST", f"{V1}/changes/{{id}}/decision")
def decide_change(request, id):
    actor = reader_of_changes(request)
    change, value = selectors.one_change(actor, id), read(serializers.Decision, request)
    if value["decision"] == "approve" and change.status == "pending" and changes.may_decide(actor, change):
        sources.require_routes(change)
    return changes.decide(request, actor, change.id, value["decision"], value["note"])


@documented("GET", f"{V1}/governance")
def read_governance(request):
    require(request, VIEW)
    return governance.described()


@documented("PUT", f"{V1}/governance")
def change_governance(request):
    actor, value = require(request, MANAGE), read(serializers.GovernanceChange, request)
    return proposal(changes.propose_governance(request, actor, value["policy"], value["reason"]))


@documented("GET", f"{V1}/health")
def read_health(request):
    require(request, VIEW)
    set_header(request, "Cache-Control", "no-store")
    return health.report()


# ---------------------------------------------------------------------------
# Products and applications
# ---------------------------------------------------------------------------


@documented("GET", f"{V1}/products/{{id}}")
def read_product(request, id):
    require(request, VIEW)
    return selectors.product_detail(id, request.search_params)


@documented("GET", "/api/v1/products/{id}/configuration")
def read_public_rules(request, id):
    return selectors.public_rules(id)


@documented("GET", "/api/v1/applications/{id}/configuration")
def read_application_configuration(request, id):
    return snapshots.describe(find_visible_application(require_user(request, staff=True), id))


@documented("POST", "/api/v1/applications/{id}/configuration/amendments")
def amend_application(request, id):
    actor = require_user(request, permission="cases.work")
    application = find_visible_application(actor, id, change=True)
    return proposal(snapshots.propose_amendment(request, actor, application, read(serializers.Reason, request)["reason"]))


ROUTES = [
    ("GET", "/integrations/catalogue", catalogue),
    ("GET", "/integrations/connections", list_connections), ("POST", "/integrations/connections", create_connection),
    ("GET", "/integrations/connections/:id", read_connection), ("PATCH", "/integrations/connections/:id", update_connection),
    ("PUT", "/integrations/connections/:id/credentials", save_credentials), ("POST", "/integrations/connections/:id/test", test_connection), ("POST", "/integrations/connections/:id/activation", activate_connection),
    ("GET", "/integrations/connections/:id/mappings/:category", read_mapping), ("PUT", "/integrations/connections/:id/mappings/:category", save_mapping),
    ("POST", "/integrations/connections/:id/mappings/:category/preview", preview_mapping), ("POST", "/integrations/connections/:id/mappings/:category/publication", publish_mapping),
    ("GET", "/integrations/sources", list_sources), ("POST", "/integrations/sources/assessment", assess_sources), ("POST", "/integrations/sources/changes", change_sources),
    ("GET", "/integrations/sources/:category", read_source), ("PUT", "/integrations/sources/:category/policy", change_source_policy),
    ("POST", "/integrations/sources/:category/rollback", roll_source_back), ("POST", "/integrations/sources/:category/suspension", suspend_source),
    ("GET", "/integrations/syncs", list_syncs), ("POST", "/integrations/syncs", start_sync), ("GET", "/integrations/syncs/:id", read_sync), ("POST", "/integrations/syncs/:id/cancellation", cancel_sync),
    ("GET", "/integrations/records", list_records), ("GET", "/integrations/records/:id", read_record), ("PUT", "/integrations/internal-records/:category/:key", save_internal_record),
    ("POST", "/integrations/records/:id/match", match_record), ("POST", "/integrations/records/:id/suspension", suspend_record), ("POST", "/integrations/records/:id/overrides", override_record),
    ("GET", "/integrations/versions", list_versions), ("POST", "/integrations/versions/decisions", decide_versions),
    ("GET", "/integrations/overrides", list_overrides), ("POST", "/integrations/overrides/:id/withdrawal", withdraw_override),
    ("GET", "/integrations/conflicts", list_conflicts), ("POST", "/integrations/conflicts/:id/resolution", resolve_conflict),
    ("GET", "/integrations/changes", list_changes), ("GET", "/integrations/changes/:id", read_change), ("POST", "/integrations/changes/:id/decision", decide_change),
    ("GET", "/integrations/governance", read_governance), ("PUT", "/integrations/governance", change_governance),
    ("GET", "/integrations/health", read_health), ("GET", "/integrations/products/:id", read_product),
    ("GET", "/products/:id/configuration", read_public_rules),
    ("GET", "/applications/:id/configuration", read_application_configuration), ("POST", "/applications/:id/configuration/amendments", amend_application),
]
