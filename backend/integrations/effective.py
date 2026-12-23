"""The products and collateral rules in force: Settings, with what other systems are the source of laid over them.

Nothing here talks to another system. It reads what was retrieved, checked and approved before, so an applicant
never waits for one, and a system that is down changes nothing until what it last said is too old to rely on.

Settings is never written to. While every category is the LOS's own, this gives exactly what build_products and
build_collateral_catalog give. A product whose outside configuration can't be used (too old, expired, withdrawn,
suspended, incomplete) is switched off for new applications, which every caller already knows how to handle. The
LOS's own figures take its place only if the category's approved policy says so (`use_internal`)."""
import copy
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from applications.products import build_collateral_catalog, build_products, obj
from core.security._js import iso_string
from core.settings_store import get_setting

from .categories import CATEGORIES, COLLATERAL, ESSENTIAL, PRODUCT, categories_of, number_of, our_currency
from .models import Override, Record, RecordVersion, Source

PROBLEMS = {
    "suspended": "It has been suspended.", "missing": "The source has no approved record for it.", "discontinued": "The source no longer offers it.", "not_approved": "No version of it is approved yet.",
    "expired": "What the source said has expired.", "stale": "What the source said is too old to rely on.", "incomplete": "No source gives everything it needs.", "currency": "It is in a currency this LOS doesn’t lend in.",
    "unavailable": "The source has closed it to new applications.", "not_in_force": "It belongs to a source that is no longer in use.", "inconsistent": "Its figures from different sources contradict each other."}
TOO_OLD = ("stale", "expired")  # what an approved fallback can stand in for


@dataclass
class Found:
    """What is in force for one product, collateral type or institution in one category."""

    category: object
    values: dict | None = None  # ours, overrides included, or None when Settings' own apply
    problem: str | None = None
    fallback: bool = False
    record: object = None
    version: object = None
    source: object = None
    overrides: list = field(default_factory=list)

    @property
    def external(self):
        return self.source is not None

    def provenance(self):
        """Which system said this, and which of its records: enough to trace it, and no secret."""
        if not self.external:
            return {"source": "internal", **({"recordId": str(self.record.id), "version": self.version.number} if self.version else {})}
        connection, record, version = self.source.connection, self.record, self.version
        return {"source": "internal_fallback" if self.fallback else "external", "connection": connection.key, "connectionName": connection.name, "systemType": connection.system_type, "problem": self.problem,
            **({"recordId": str(record.id), "externalId": record.external_id, "externalCode": record.external_code, "confirmedAt": record.confirmed_at and iso_string(record.confirmed_at)} if record else {}),
            **({"version": version.number, "versionId": str(version.id), "sourceVersion": version.source_version, "approvedByName": version.decided_by_name} if version else {}),
            "overridden": {override.field: {"value": override.value, "externalValue": obj(version and version.values).get(override.field), "reason": override.reason, "approvedByName": override.approved_by_name} for override in self.overrides}}


class Overlay:
    """Everything approved that applies at one moment, read in a few queries. `sources` can be ones being considered
    (sources.py), to see what they would do."""

    def __init__(self, sources=None, *, at=None):
        self.at = at or timezone.now()
        rows = list(Source.objects.filter(connection__isnull=False).select_related("connection")) if sources is None else sources
        self.sources = {row.category: row for row in rows if row.connection_id}
        wanted = Q(connection__isnull=True) | Q(category="loan_products", internal_key__isnull=False)  # a product another source had still names old cases
        for row in self.sources.values():
            wanted |= Q(category=row.category, connection_id=row.connection_id, internal_key__isnull=False)
        chosen = Record.objects.filter(wanted, ignored=False)
        found = list(chosen)
        self.records, self.elsewhere = {}, {}
        for record in found:
            source = self.sources.get(record.category)
            if record.connection_id == (source.connection_id if source else None):
                self.records[record.category, record.internal_key] = record
            elif record.category == "loan_products":
                self.elsewhere.setdefault(record.internal_key, record)
        ids = chosen.values("id")  # the same records, chosen by the database rather than sent back to it one by one
        self.versions = {row.record_id: row for row in RecordVersion.objects.filter(record_id__in=ids, status="approved").filter(Q(effective_from__isnull=True) | Q(effective_from__lte=self.at))
            .order_by("record_id", "-number").distinct("record_id")} if found else {}
        self.overrides = {}
        if found and self.sources:
            for row in Override.objects.filter(record_id__in=ids, status="active").filter(Q(expires_at__isnull=True) | Q(expires_at__gt=self.at)):
                self.overrides.setdefault(row.record_id, []).append(row)

    @property
    def plain(self):
        """Whether Settings is all there is."""
        return not self.sources and not self.records and not self.elsewhere

    def touches(self, scope):
        """Whether any source, or any record kept here, says something about products, collateral or the institution."""
        keys = {category.key for category in categories_of(scope)}
        return bool(keys & set(self.sources)) or any(category in keys for category, _ in self.records)

    def problem_of(self, source, record, version):
        if source.suspended_at or record and record.suspended_at:
            return "suspended"
        if not record:
            return "missing"
        if record.status == "discontinued":
            return "discontinued"
        if not version:
            return "not_approved"
        if version.effective_to and version.effective_to <= self.at:
            return "expired"
        if source.max_age_minutes and (not record.confirmed_at or record.confirmed_at + timedelta(minutes=source.max_age_minutes) < self.at):
            return "stale"
        return None

    def find(self, category, key):
        """What is in force for one thing in one category, or None when only Settings says anything about it."""
        source, record = self.sources.get(category), self.records.get((category, key))
        version = self.versions.get(record.id) if record else None
        about = {"category": CATEGORIES[category], "record": record, "version": version, "source": source}
        if not source:
            usable = version and not record.suspended_at and not (version.effective_to and version.effective_to <= self.at)
            return Found(values=version.values, **about) if usable else None
        problem = self.problem_of(source, record, version)
        if problem in ("missing", "not_approved") and source.internal_records == "keep":
            return None
        if problem in TOO_OLD and source.when_unavailable == "use_internal":
            return Found(problem=problem, fallback=True, **about)
        if problem:
            return Found(problem=problem, **about)
        overrides = self.overrides.get(record.id, []) if source.ownership == "local_override" else []
        return Found(values={**version.values, **{override.field: override.value for override in overrides}}, overrides=overrides, **about)

    def rules(self, scope, key):
        """{category: values} for the categories no setting holds: frequencies, penalties, terms and so on."""
        found = {category.key: self.find(category.key, key) for category in categories_of(scope) if not category.home}
        return {name: entry.values for name, entry in found.items() if entry and entry.values is not None}

    def provenance(self, scope, key):
        found = {category.key: self.find(category.key, key) for category in categories_of(scope)}
        return {name: entry.provenance() if entry else {"source": "internal"} for name, entry in found.items()}


# ---------------------------------------------------------------------------
# Laying it over Settings
# ---------------------------------------------------------------------------


def as_read(entry, value):
    return number_of(value) if entry.type in ("amount", "rate", "integer") else value


def put(target, path, value):
    for name in path[:-1]:
        target[name] = dict(obj(target.get(name)))
        target = target[name]
    target[path[-1]] = value


def given(stored, path):
    for name in path:
        stored = obj(stored).get(name)
    return stored is not None


def outside_products(overlay, stored):
    """Products only another system has, as entries Settings could have held. Each starts from its form's usual
    documents and collateral rules; its price has to come from a source (ESSENTIAL)."""
    found = {}
    for key, record in {**overlay.elsewhere, **{key: record for (category, key), record in overlay.records.items() if category == "loan_products"}}.items():
        version = overlay.versions.get(record.id)
        if version and key not in stored and key not in ("personal", "business"):
            found[key] = {"form": version.values["form"], "name": version.values["name"], "enabled": True, "createdAt": iso_string(record.created_at)}
    return found


def lay_over(product, overlay, stored, added):
    """One product with every source's say in it, and why it can't be offered, if it can't."""
    key = product["id"]
    problems, supplied, laid = [], {path for path in ESSENTIAL if not added or given(stored.get(key), path)}, set()
    for category in categories_of(PRODUCT):
        found = overlay.find(category.key, key)
        if not found:
            continue
        if found.problem and not found.fallback:
            problems.append({"category": category.key, "problem": found.problem})
        for name, value in (found.values or {}).items():
            entry = category.by_name[name]
            if entry.path:
                put(product, entry.path, as_read(entry, value))
                laid.add(entry.path)
        if category.key == "loan_products" and (found.values or {}).get("available") is False:
            problems.append({"category": category.key, "problem": "unavailable"})
        if category.key == "currencies" and found.values and found.values["currency"] != our_currency():
            problems.append({"category": category.key, "problem": "currency"})
    if key in overlay.elsewhere and added and ("loan_products", key) not in overlay.records:
        problems.append({"category": "loan_products", "problem": "not_in_force"})
    elif not set(ESSENTIAL) <= supplied | laid:
        problems.append({"category": "loan_products", "problem": "incomplete", "missing": [".".join(path) for path in ESSENTIAL if path not in supplied | laid]})
    for low, high, start in (("minAmount", "maxAmount", "exampleAmount"), ("minTenure", "maxTenure", "defaultTenure")):
        if laid & {(low,), (high,), (start,)}:
            if product[low] > product[high]:
                problems.append({"category": "loan_products", "problem": "inconsistent"})
            # What the form starts at has to be inside the range, whichever source gave the range.
            product[start] = min(max(product[start], product[low]), product[high])
    if problems:
        product["enabled"] = False
    return problems


def lay_over_collateral(catalog, overlay):
    """The catalogue with every source's say in it. A type that can't be used is retired: nothing new can be pledged
    under it, and what already is keeps its figures."""
    problems = {}
    for kind in catalog["types"]:
        for category in categories_of(COLLATERAL):
            found = overlay.find(category.key, kind["key"])
            if not found:
                continue
            if found.problem and not found.fallback:
                problems.setdefault(kind["key"], []).append({"category": category.key, "problem": found.problem})
            for name, value in (found.values or {}).items():
                if category.by_name[name].path:
                    put(kind, category.by_name[name].path, as_read(category.by_name[name], value))
            if (found.values or {}).get("available") is False:
                problems.setdefault(kind["key"], []).append({"category": category.key, "problem": "unavailable"})
        if kind["key"] in problems:
            kind["retired"] = True
    return problems


class Configuration:
    """Products, collateral and rules as they stand at one moment, all from one reading."""

    def __init__(self, sources=None, *, at=None):
        self.overlay = Overlay(sources, at=at)
        self.problems, self.collateral_problems = {}, {}
        stored = obj(get_setting("products"))
        added = {} if self.overlay.plain else outside_products(self.overlay, stored)
        self.products = build_products({**stored, **added} if added else stored)  # built once, with what only another system has
        if self.overlay.plain:
            return
        for product in self.products:
            problems = [] if product["deleted"] else lay_over(product, self.overlay, stored, product["id"] in added)
            if problems:
                self.problems[product["id"]] = problems

    @property
    def catalog(self):
        if not hasattr(self, "_catalog"):
            self._catalog = build_collateral_catalog(get_setting("collateral"))
            if not self.overlay.plain:
                self.collateral_problems = lay_over_collateral(self._catalog, self.overlay)
        return self._catalog

    def product(self, id):
        return next((product for product in self.products if product["id"] == id), None)

    def valuing_drafts(self):
        """The catalogue a draft's pledges are valued with by the eligibility rules, before submission stamps each with
        its terms. Node values them with the built-in catalogue whatever Settings says, and so does this LOS while
        every collateral rule is its own (None), so nothing changes there; a haircut or LTV from another system is
        never passed over, so once one is in force, the catalogue in force is used (docs/integrations/CONSUMERS.md)."""
        return self.catalog if self.overlay.touches(COLLATERAL) else None

    def rules(self, product_id):
        return {} if self.overlay.plain else self.overlay.rules(PRODUCT, product_id)


# ---------------------------------------------------------------------------
# What the rest of the LOS calls
# ---------------------------------------------------------------------------


class Kept:
    """The copy an application is worked from, read the same way as today's configuration. Its one product is the
    application's own, so product_for() always finds that one."""

    def __init__(self, content):
        content = copy.deepcopy(content)
        self.products, self.catalog, self._rules = [content["product"]], content["collateral"], content["rules"]

    def rules(self, product_id):
        return self._rules


READING = ContextVar("los_configuration_reading", default=None)


@contextmanager
def one_reading():
    """Inside it, today's configuration is read once and every caller gets that reading, so one operation never
    prices a loan with one version of a product and checks it against another. A request is one operation
    (middleware.py); what changes the configuration runs outside it."""
    if READING.get() is not None:
        yield
        return
    token = READING.set({})
    try:
        yield
    finally:
        READING.reset(token)


def today():
    """Today's configuration: the operation's one reading inside one_reading(), or a fresh one."""
    memo = READING.get()
    if memo is None:
        return Configuration()
    if "today" not in memo:
        memo["today"] = Configuration()
    return memo["today"]


def configuration_for(application=None):
    """What an application is worked from: its own copy, or today's configuration. Without one, today's."""
    from .snapshots import kept_for
    kept = kept_for(application) if application else None
    return Kept(kept) if kept else today()


def products_in_force(application=None):
    """Every product, as build_products gives them, or only the one an application keeps."""
    return configuration_for(application).products


def collateral_in_force(application=None):
    """The collateral catalogue, as build_collateral_catalog gives it, or the one an application keeps."""
    return configuration_for(application).catalog
