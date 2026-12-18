"""The configuration an application was made under, kept for as long as the application is.

Every submitted application gets a copy of its product, the collateral rules, every other rule that applied and
where each came from. Copies are shared: two applications for the same product on the same day have one between them.

Whether a case is also *worked* from its copy (`pinned`) depends on where its configuration came from:

- from another system, always: what that system says later is about later applications;
- from Settings, only if the governance policy says `keep`. Until now a case has followed Settings, as Node's still
  does, and this doesn't change that by itself;
- when a category changes source, every case that isn't pinned yet is pinned first, in the same transaction, to what
  was in force just before.

A draft has no copy: it is always offered today's products. A submitted case can follow today's configuration until
it is approved, if the policy says so, and is pinned when it is. After that, only an approved amendment changes it."""
import json
import os

from django.db import connection, transaction
from django.utils import timezone

from applications.products import product_for
from core.http import fail
from core.json import dumps
from staff.db import execute
from staff.notify import OPEN_STATUSES, credit_staff_ids, notify_users

from . import governance
from .categories import COLLATERAL, PRODUCT
from .changes import kind, propose
from .effective import Configuration
from .mapping import checksum
from .models import ApplicationConfiguration, Snapshot, Source


def latest(application_id):
    return ApplicationConfiguration.objects.filter(application_id=application_id).select_related("snapshot").order_by("-number").first()


def kept_for(application):
    """The copy a case is worked from, or None when it follows the configuration of the day."""
    row = latest(application["id"]) if application and application.get("id") else None
    if not row or not row.pinned:
        return None
    undecided = application.get("status") in OPEN_STATUSES and application.get("approvedAmount") is None
    if undecided and row.reason not in ("amended", "approved") and governance.policy()["applications"]["submitted"] == "follow_until_approval":
        return None
    return row.snapshot.content


def content_of(configuration, product):
    """As it goes in the database: plain JSON, the same bytes for the same configuration."""
    from configuration.legal import current_consent_version
    overlay = configuration.overlay
    types = {entry["key"]: overlay.provenance(COLLATERAL, entry["key"]) for entry in configuration.catalog["types"]} if overlay.sources else {}
    return json.loads(dumps({"product": product, "collateral": configuration.catalog, "rules": configuration.rules(product["id"]), "legal": current_consent_version(),
        "sources": {"product": overlay.provenance(PRODUCT, product["id"]) if not overlay.plain else {}, "collateral": types}}))


def without_times(content):
    """When a source last confirmed what it said moves all the time; what it said is what makes a copy different."""
    if isinstance(content, dict):
        return {key: without_times(entry) for key, entry in content.items() if key != "confirmedAt"}
    return [without_times(entry) for entry in content] if isinstance(content, list) else content


def store(content):
    content = without_times(content)
    mark = checksum(content)
    Snapshot.objects.bulk_create([Snapshot(checksum=mark, content=content)], ignore_conflicts=True)
    return Snapshot.objects.get(checksum=mark)


def from_outside(content):
    return any(entry.get("source") != "internal" for entry in content["sources"]["product"].values()) or any(entry.get("source") != "internal" for kind in content["sources"]["collateral"].values() for entry in kind.values())


def capture(application_id, configuration, product, *, reason, actor=None, note=None, pinned=None):
    """Gives an application a copy of this configuration. Call it inside the transaction that makes it true."""
    content = content_of(configuration, product)
    if pinned is None:
        # A change of source going through right now holds this lock (pin_existing). Once it has, the question of
        # whether anything is external has its final answer, and what was read before the change stays with this case.
        with connection.cursor() as cursor:
            cursor.execute("LOCK TABLE application_configurations IN ROW EXCLUSIVE MODE")
        pinned = from_outside(content) or Source.objects.filter(connection__isnull=False).exists() or governance.policy()["applications"]["internalConfiguration"] == "keep"
    before = latest(application_id)
    return ApplicationConfiguration.objects.create(application_id=application_id, number=before.number + 1 if before else 1, snapshot=store(content), reason=reason, pinned=pinned, note=note,
        created_by=actor["id"] if actor else None, created_by_name=actor["name"] if actor else None)


def at_approval(application, actor, configuration):
    """A case that followed the configuration of the day keeps the one it was approved under: `configuration`, which is
    what the approval read. `application` is the case as it was just before."""
    row = latest(application["id"])
    if not row or not row.pinned or kept_for(application):
        return
    capture(application["id"], configuration, product_for(application, configuration.products), reason="approved", actor=actor, pinned=True)


def pin_existing(configuration, note):
    """Pins every application that isn't yet, to what is in force now. Called just before a category changes source,
    in the same transaction, so nothing already filed ever sees the change. One insert for each product in use."""
    with connection.cursor() as cursor:
        cursor.execute("LOCK TABLE application_configurations IN SHARE ROW EXCLUSIVE MODE")  # an application filed meanwhile waits, then is given the new configuration
        cursor.execute("""SELECT DISTINCT a.product_id, a.loan_type FROM applications a
            WHERE NOT EXISTS (SELECT 1 FROM application_configurations c WHERE c.application_id = a.id AND c.pinned)""")
        kinds, count = cursor.fetchall(), 0
        for product_id, form in kinds:
            snapshot = store(content_of(configuration, product_for({"productId": product_id, "loanType": form}, configuration.products)))
            cursor.execute("""INSERT INTO application_configurations (application_id, number, snapshot_id, reason, pinned, note, created_by_name)
                SELECT a.id, coalesce((SELECT max(c.number) FROM application_configurations c WHERE c.application_id = a.id), 0) + 1, %s, 'switched', true, %s, 'System' FROM applications a
                WHERE a.product_id IS NOT DISTINCT FROM %s AND a.loan_type = %s AND NOT EXISTS (SELECT 1 FROM application_configurations c WHERE c.application_id = a.id AND c.pinned)""", [snapshot.id, note, product_id, form])
            count += cursor.rowcount
    return count


# ---------------------------------------------------------------------------
# Showing it, and changing it by an amendment
# ---------------------------------------------------------------------------


def present(row):
    return {"number": row.number, "reason": row.reason, "pinned": row.pinned, "note": row.note, "createdByName": row.created_by_name, "createdAt": row.created_at, "checksum": row.snapshot.checksum}


def differences(before, after, path=""):
    """{path: {from, to}} for every value two copies differ in."""
    if isinstance(before, dict) and isinstance(after, dict):
        found = {}
        for key in dict.fromkeys([*before, *after]):
            found.update(differences(before.get(key), after.get(key), f"{path}.{key}" if path else str(key)))
        return found
    return {} if before == after else {path: {"from": before, "to": after}}


def comparable(content):
    return {"product": content["product"], "rules": content["rules"], "collateral": {kind["key"]: kind for kind in content["collateral"]["types"]}}


def describe(application):
    """What a case is worked from, where it came from, and how today's differs. Nothing is changed by looking."""
    rows = list(ApplicationConfiguration.objects.filter(application_id=application["id"]).select_related("snapshot").order_by("-number"))
    configuration, kept = Configuration(), kept_for(application)
    product = product_for(application, configuration.products)
    today = content_of(configuration, product)
    shown = kept or today
    return {"applicationId": application["id"], "followsToday": kept is None, "product": shown["product"], "collateral": shown["collateral"], "rules": shown["rules"], "sources": shown["sources"], "legal": shown.get("legal"),
        "history": [present(row) for row in rows], "differsFromToday": differences(comparable(shown), comparable(today)) if kept else {}}


AMENDABLE = OPEN_STATUSES  # once an offer stands, its terms change only through the workflow's own reapproval or a new loan


def may_amend(application):
    if application["status"] not in AMENDABLE or application.get("approvedAmount") is not None:
        fail(409, "This application’s terms are agreed. They can’t be changed here: withdraw the offer, or make a new loan.", "invalid_state")


def propose_amendment(request, actor, application, reason):
    may_amend(application)
    kept, configuration = kept_for(application), Configuration()
    if not kept:
        fail(409, "This application already follows today’s configuration.", "unchanged")
    product = product_for(application, configuration.products)
    if product["id"] != kept["product"]["id"] or not product["enabled"]:
        fail(409, "Its product isn’t offered today, so there is nothing to move it to.", "product_unavailable")
    after = content_of(configuration, product)
    changed = differences(comparable(kept), comparable(after))
    if not changed:
        fail(409, "Today’s configuration is the one this application has.", "unchanged")
    found = propose(request, actor, "application.amendment", application["id"], title=f"Move {application['reference']} to today’s configuration", reason=reason, payload={"checksum": checksum(without_times(after))},
        before={key: entry["from"] for key, entry in changed.items()}, after={key: entry["to"] for key, entry in changed.items()})
    notify_users(credit_staff_ids(except_id=actor["id"], permission="cases.decide", branch_id=application.get("branchId")), type="system", title=f"{application['reference']}: a change of configuration needs your decision",
        body=f"{actor['name']} asked to move this application to today’s configuration: {reason}", application_id=application["id"], origin=os.environ.get("APP_URL"))
    return found


@kind("application.amendment", "Amending an application’s configuration", None, permission="cases.decide")
def amend(change, actor):
    from applications.records import add_event, find_visible_application
    with transaction.atomic():
        execute("SELECT 1 FROM applications WHERE id = %s FOR UPDATE", [change.subject])
        application = find_visible_application(actor, change.subject)
        may_amend(application)
        configuration = Configuration()
        product = product_for(application, configuration.products)
        if checksum(without_times(content_of(configuration, product))) != change.payload["checksum"]:
            fail(409, "Today’s configuration has changed since this was proposed. Reject it and propose it again.", "stale")
        row = capture(application["id"], configuration, product, reason="amended", actor=actor, note=change.reason, pinned=True)
        add_event(application_id=application["id"], actor=actor, type="note", message=f"Moved to the configuration of {timezone.localdate().isoformat()}: {change.reason} (proposed by {change.created_by_name})")
    return {"number": row.number}
