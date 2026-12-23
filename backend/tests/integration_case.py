"""Another system, and the people who connect the LOS to it, for the tests of docs/integrations/.

`Provider` is a system of our own making. It stands in for an LMS or a core banking system and follows no vendor's
specification: what passes against it says the LOS does its part, and nothing about any real system.

Everything goes through the real endpoints, and every answer they give is checked against the API documentation."""
import json
import re
import uuid
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from django.core.management import call_command
from django.utils import timezone
from openapi_schema_validator import OAS30Validator

from applications import activation
from core.contract import additions, contract
from core.kv import kv
from core.roles import clear_roles_cache
from integrations import sync
from integrations.categories import CATEGORIES, COLLATERAL, INSTITUTION
from integrations.models import Connection, Record, RecordVersion
from workflow.versions import invalidate
from ._integration_servers import HttpStub, Reply
from .buyout_case import Person

PRICES = ("loan_products", "interest_rates", "amount_limits", "tenures", "fees", "debt_service_ratios")  # what a product can't be offered without
REQUEST = {"path": "/v1/products", "records": "data.items", "pagination": {"style": "page", "parameter": "page", "sizeParameter": "size", "size": 2, "total": "meta.total"},
    "since": {"parameter": "updatedSince"}, "single": {"path": "/v1/products/{externalId}", "records": "data"}}
RECORD = {"id": "id", "code": "code", "label": "title", "version": "rev", "status": "state", "discontinued": ["CLOSED"], "effectiveFrom": "from", "effectiveTo": "until"}
FIELDS = {
    "loan_products": [{"target": "name", "source": "title"}, {"target": "form", "source": "segment", "values": {"RETAIL": "personal", "SME": "business"}}, {"target": "available", "source": "open", "transform": "yes_no", "default": True}],
    "interest_rates": [{"target": "interestRate", "source": "pricing.rate", "transform": "percent_to_fraction"}, {"target": "interestBasis", "constant": "month"}],
    "amount_limits": [{"target": "minAmount", "source": "limits.min", "transform": "number"}, {"target": "maxAmount", "source": "limits.max", "transform": "number"}],
    "tenures": [{"target": "minTenure", "source": "months[0]"}, {"target": "maxTenure", "source": "months[1]"}],
    "fees": [{"target": "facilityFee", "source": "charges[code=FAC].value", "transform": "percent_to_fraction"}, {"target": "facilityFeeType", "constant": "percent"}],
    "debt_service_ratios": [{"target": "repaymentShare", "source": "incomeShare", "transform": "percent_to_fraction"}],
    "affordability_rules": [{"target": "minimumDisposableIncome", "source": "leaves"}],
    "repayment_frequencies": [{"target": "frequencies", "source": "schedule", "transform": "list", "values": {"M": "monthly", "W": "weekly", "Q": "quarterly"}}],
    "interest_methods": [{"target": "calculations", "source": "methods", "transform": "list", "values": {"FLAT": "flat", "RB": "reducing"}}],
    "currencies": [{"target": "currency", "source": "ccy", "transform": "upper"}],
    "eligibility_criteria": [{"target": "minIncome", "source": "leastIncome"}],
    "terms_and_conditions": [{"target": "title", "source": "terms.title"}, {"target": "version", "source": "terms.version"}, {"target": "body", "source": "terms.body"}],
    "haircuts": [{"target": "haircut", "source": "cut", "transform": "percent_to_fraction"}],
    "ltv_ratios": [{"target": "ltv", "source": "ltv", "transform": "percent_to_fraction"}],
    "collateral_types": [{"target": "label", "source": "title"}],
    "loan_buyout_rules": [{"target": "maximumLoans", "source": "most"}, {"target": "quotationDays", "source": "quotation"}],
    # The other eight, so that every category can be taken from this system (test_integrations_categories.py).
    "penalties": [{"target": "lateFee", "source": "late.fee", "transform": "percent_to_fraction"}, {"target": "lateFeeType", "source": "late.basis", "values": {"PCT": "percent", "FIX": "fixed"}},
        {"target": "afterDays", "source": "late.days"}],
    "grace_periods": [{"target": "graceMonths", "source": "grace.months"}, {"target": "interestAccrues", "source": "grace.accrues", "transform": "yes_no"}],
    "repayment_methods": [{"target": "methods", "source": "payBy", "transform": "list"}],
    "insurance_requirements": [{"target": "required", "source": "cover.required", "transform": "yes_no"}, {"target": "kind", "source": "cover.kind"},
        {"target": "premium", "source": "cover.premium", "transform": "percent_to_fraction"}],
    "product_requirements": [{"target": "collateralRequirement", "source": "security", "values": {"NONE": "none", "OPT": "optional", "REQ": "required"}},
        {"target": "guarantorRequirement", "source": "guarantors", "values": {"NONE": "none", "OPT": "optional", "REQ": "required"}}],
    "collateral_valuation_rules": [{"target": "description", "source": "valuation.rule"}, {"target": "methods", "source": "valuation.methods", "transform": "list"},
        {"target": "validForMonths", "source": "valuation.months"}],
    "consolidation_rules": [{"target": "minimumLoans", "source": "fewest"}, {"target": "allowTopUp", "source": "topUp", "transform": "yes_no"}],
    "restructuring_rules": [{"target": "allowed", "source": "restructure.allowed", "transform": "yes_no"}, {"target": "maximumTimes", "source": "restructure.times"},
        {"target": "minimumPaidShare", "source": "restructure.paid", "transform": "percent_to_fraction"}],
}
SECRET = "unit-secret-that-must-never-be-shown"
POLICY = {"maxAgeMinutes": 1440}


def product(id="101", code="PL01", **changes):
    """One product, as this system describes it."""
    return {"id": id, "code": code, "title": "Salary Advance", "segment": "RETAIL", "state": "ACTIVE", "rev": 1, "open": "Y", "pricing": {"rate": "2.5"}, "limits": {"min": "1,000", "max": "50,000.00"}, "months": [1, 24],
        "charges": [{"code": "INS", "value": 1}, {"code": "FAC", "value": 3}], "incomeShare": 40, "leaves": 0, "schedule": "M", "methods": "FLAT", "ccy": "zmw", "leastIncome": 0,
        "terms": {"title": "Salary Advance terms", "version": "2026-1", "body": "Repay on the day you are paid."}, "late": {"fee": 2, "basis": "PCT", "days": 7},
        "grace": {"months": 0, "accrues": "N"}, "payBy": "payroll, debit order", "cover": {"required": "Y", "kind": "Credit life", "premium": "0.5"}, "security": "NONE", "guarantors": "NONE",
        **changes}


def collateral(id="c1", code="vehicle", **changes):
    return {"id": id, "code": code, "title": "Vehicle", "state": "ACTIVE", "rev": 1, "cut": 30, "ltv": 60,
        "valuation": {"rule": "Valued by a panel valuer", "methods": "panel valuer, dealer invoice", "months": 12}, **changes}


def rules(id="r1", **changes):
    """The institution's own rules, as this system describes them."""
    return {"id": id, "state": "ACTIVE", "rev": 1, "most": 4, "quotation": 21, "fewest": 2, "topUp": "N", "restructure": {"allowed": "Y", "times": 1, "paid": 25}, **changes}


class Provider(HttpStub):
    """Answers /v1/products, /v1/collateral and /v1/rules from lists a test can change. `fails` is an answer it gives
    instead, to everything or to so many requests."""

    def __init__(self):
        super().__init__(self.reply)
        self.lists = {"products": [product()], "collateral": [collateral()], "rules": [rules()]}
        self.fails, self.times, self.total, self.changed = None, None, None, None

    def broken(self, reply, times=None):
        self.fails, self.times = reply, times

    def mended(self):
        self.fails = self.times = None

    def reply(self, request):
        if self.fails and (self.times is None or self.times > 0):
            self.times = self.times and self.times - 1
            return self.fails(request) if callable(self.fails) else self.fails
        url = urlsplit(request["path"])
        if url.path == "/oauth/token":
            return Reply(json_body={"access_token": "token-of-the-day", "expires_in": 3600})
        _, _, name, *rest = url.path.split("/")
        if name == "ping":
            return Reply(json_body={"ok": True})
        if name not in self.lists:
            return Reply(404)
        entries, query = self.lists[name], {key: values[0] for key, values in parse_qs(url.query).items()}
        if rest:
            one = next((entry for entry in entries if str(entry["id"]) == unquote(rest[0])), None)
            return Reply(json_body={"data": one}) if one else Reply(404)
        if "updatedSince" in query:
            entries = [entry for entry in entries if entry["id"] in (self.changed or ())]
        page, size = int(query.get("page", 1)), int(query.get("size", 100))
        return Reply(json_body={"data": {"items": entries[(page - 1) * size:page * size]}, "meta": {"total": len(entries) if self.total is None else self.total}})


# ---------------------------------------------------------------------------
# The documentation, as a check on every answer
# ---------------------------------------------------------------------------


def documented_operations():
    found = []
    for path, operations in additions()["paths"].items():
        pattern = re.compile(re.sub(r"\\\{[^/]+?\\\}", "[^/]+", re.escape(path)))
        found += [(method, pattern, path, operation) for method, operation in operations.items() if path.startswith("/api/v1/integrations") or path.endswith(("/configuration", "/configuration/amendments"))]
    return found


OPERATIONS = documented_operations()


def check_answer(method, path, answer):
    """The status is a documented one, and the body is exactly what its schema says."""
    known = next(((path, operation) for verb, pattern, path, operation in OPERATIONS if verb == method and pattern.fullmatch(f"/api/v1{path.partition('?')[0]}")), None)
    if not known:
        return answer
    responses = known[1]["responses"]
    assert str(answer.status_code) in responses, (method, path, answer.status_code, answer.content)
    response = responses[str(answer.status_code)]
    content = response.get("content") or {}
    if content:
        components = {**contract()["components"]["schemas"], **additions()["components"]["schemas"]}
        errors = OAS30Validator({**content["application/json"]["schema"], "components": {"schemas": components}}).iter_errors(answer.json())
        assert [(list(error.path), error.message[:300]) for error in errors] == [], (method, path)
    return answer


class Colleague(Person):
    """Somebody on the staff. Every answer they get is checked against the documentation."""

    def send(self, path, value=None, *, method="post"):
        return check_answer(method, path, super().send(path, value, method=method))

    def read(self, path):
        return check_answer("get", path, super().read(path))


def ok(answer):
    assert answer.status_code == 200, (answer.status_code, answer.content)
    return answer.json()


def refused(answer, status, code):
    assert (answer.status_code, answer.json().get("code")) == (status, code), answer.content
    return answer.json()["message"]


# ---------------------------------------------------------------------------
# The people, and what they do
# ---------------------------------------------------------------------------


class Desk:
    """`maker` sets things up, `checker` agrees to them. Both are administrators, as on a new deployment."""

    def __init__(self, provider):
        self.provider, self.maker, self.checker = provider, Colleague("admin", name="Mutale Maker"), Colleague("admin", name="Chanda Checker")

    def agree(self, answer, *, by=None, decision="approve"):
        """The second person's part of a proposal."""
        proposal = ok(answer)
        assert proposal["waiting"], proposal
        return ok((by or self.checker).send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": decision, "note": "Read and compared"}))

    # -- connections

    def values(self, key="lms", **changes):
        return {"key": key, "name": f"The {key}", "adapter": "rest_json", "systemType": "lms", "environment": "uat", "baseUrl": self.provider.url, "testPath": "/v1/ping", "authType": "bearer",
            "capabilities": [*FIELDS], "limits": {"maxAttempts": 1, "connectTimeoutMs": 1000, "readTimeoutMs": 2000, "backoffMs": 100, "requestsPerMinute": 600}, **changes}

    def create(self, key="lms", *, credentials={"token": SECRET}, **changes):  # noqa: B006 - never changed
        made = ok(self.maker.send("/integrations/connections", self.values(key, **changes)))
        if credentials:
            ok(self.maker.send(f"/integrations/connections/{made['id']}/credentials", credentials, method="put"))
        return made["id"]

    def into_service(self, id):
        tested = ok(self.maker.send(f"/integrations/connections/{id}/test"))
        assert tested["ok"], tested
        self.agree(self.maker.send(f"/integrations/connections/{id}/activation", {"active": True, "reason": "Tested"}))
        return id

    def connect(self, key="lms", **changes):
        return self.into_service(self.create(key, **changes))

    # -- mappings

    def mapping(self, category, **changes):
        place = {COLLATERAL: "collateral", INSTITUTION: "rules"}.get(CATEGORIES[category].scope, "products")
        request = {**REQUEST, "path": f"/v1/{place}", "single": {**REQUEST["single"], "path": f"/v1/{place}/{{externalId}}"}}
        record = {key: value for key, value in RECORD.items() if place != "rules" or key in ("id", "status", "discontinued")}
        return {"request": request, "record": record, "fields": FIELDS[category], **changes}

    def publish(self, connection, *categories, **changes):
        for category in categories:
            place = f"/integrations/connections/{connection}/mappings/{category}"
            ok(self.maker.send(place, self.mapping(category, **changes), method="put"))
            self.agree(self.maker.send(f"{place}/publication", {"reason": "Tried against a sample"}))

    # -- synchronisations

    def ask(self, connection, category, kind="full", **more):
        return self.maker.send("/integrations/syncs", {"connectionId": connection, "category": category, "kind": kind, **more})

    def sync(self, connection, category, kind="full", **more):
        """Asks for one and runs it here, as a worker would."""
        made = ok(self.ask(connection, category, kind, **more))
        sync.run(made["id"])
        return ok(self.maker.read(f"/integrations/syncs/{made['id']}?pageSize=200"))["sync"]

    def pending(self, category=None):
        return ok(self.checker.read("/integrations/versions?pageSize=200" + (f"&category={category}" if category else "")))["versions"]

    def approve(self, category=None, *, by=None, decision="approve"):
        ids = [version["id"] for version in self.pending(category) if version["internalKey"]]  # one matched to nothing can't be approved
        return ok((by or self.checker).send("/integrations/versions/decisions", {"versionIds": ids, "decision": decision, "note": "Compared with the price list"}))["versions"] if ids else []

    # -- records

    def record(self, category, external_id="101"):
        return Record.objects.get(category=category, external_id=external_id, connection__isnull=False)

    def match(self, category, external_id="101", **value):
        return self.maker.send(f"/integrations/records/{self.record(category, external_id).id}/match", value)

    # -- sources

    def switch(self, connection, *categories, policy=None, reason="Moving to the LMS"):
        return self.maker.send("/integrations/sources/changes", {"categories": list(categories), "connectionId": connection, "reason": reason, **({"policy": {**POLICY, **(policy or {})}} if connection else {})})

    def ready(self, connection, *categories, match="personal"):
        """Everything a switch needs: published, retrieved, matched and approved."""
        self.publish(connection, *categories)
        for category in categories:
            assert self.sync(connection, category)["status"] == "succeeded"
        for record in Record.objects.filter(connection_id=connection, internal_key__isnull=True, category__in=categories):
            record.refresh_from_db()
            if not record.internal_key:
                key = match if record.external_id == "101" else "motor_vehicle" if record.external_id == "c1" else None
                assert key, record.external_id
                ok(self.maker.send(f"/integrations/records/{record.id}/match", {"internalKey": key}))
        self.approve()

    def external(self, *categories, policy=None, key="lms", **changes):
        """A category that comes from the provider, in force."""
        connection = Connection.objects.filter(key=key).values_list("id", flat=True).first() or self.connect(key, **changes)
        self.ready(str(connection), *categories)
        self.agree(self.switch(str(connection), *categories, policy=policy))
        return str(connection)

    def resync(self, connection, *categories, decision="approve"):
        for category in categories:
            assert self.sync(connection, category)["status"] == "succeeded"
        return self.approve(decision=decision)

    # -- what the LOS offers

    def offered(self, id="personal"):
        """The product as an applicant sees it, or None."""
        answer = ok(self.maker.get("/api/v1/products"))
        return next((entry for entry in answer["products"] if entry["id"] == id), None)

    def product(self, id="personal"):
        return ok(self.maker.read(f"/integrations/products/{id}"))


def age(category, minutes):
    """As if the source had last confirmed these so long ago."""
    from django.db.models import F
    from django.utils import timezone
    Record.objects.filter(category=category, confirmed_at__isnull=False).update(confirmed_at=F("confirmed_at") - timezone.timedelta(minutes=minutes))


def versions_of(category, external_id="101"):
    return list(RecordVersion.objects.filter(record__category=category, record__external_id=external_id).order_by("number").values_list("number", "status"))


def key():
    return f"unit-{uuid.uuid4().hex}"


def text_of(*answers):
    return "\n".join(json.dumps(answer, ensure_ascii=False, default=str) for answer in answers)


@pytest.fixture
def provider():
    with Provider() as running:
        yield running


@pytest.fixture
def desk(db, provider, settings, monkeypatch):
    """An LOS that may reach the provider on this machine. The question whether another backend still answers some of
    its routes is asked over HTTP and has its own tests (test_buyout_activation.py), so here it has been answered."""
    call_command("ensure_defaults", verbosity=0)
    invalidate()
    settings.LOS_INTEGRATION_PRIVATE_HOSTS = ["127.0.0.1"]
    monkeypatch.setattr(activation, "routes_check", lambda: {**activation.check("routes", "Every route is served by this backend", True, "Asked."), "other": [], "unanswered": []})
    forget()
    scheduler_running()
    yield Desk(provider)
    forget()
    invalidate()
    clear_roles_cache()


def scheduler_running():
    """As on a deployment whose beat and worker are running: the tick ran a moment ago. A switch needs it."""
    kv.set(sync.SCHEDULED_KEY, timezone.now().isoformat(), ex=2 * 60 * 60)


def forget():
    """What the integrations keep in Redis."""
    names = [name.decode() if isinstance(name, bytes) else name for name in kv.client.scan_iter("los:integrations:*")]
    if names:
        kv.delete(*names)
