"""A simulated lending system, for tests only. It answers over REST/JSON and over SOAP/XML for every configuration
category, and goes wrong in whichever of the usual ways a test asks for.

TEST INFRASTRUCTURE. It lives under tests/, which the production image deletes (deploy/docker/Dockerfile runs
`rm -rf parity tests`), and nothing outside tests/ imports it. It is nobody's product: not FLEXCUBE, not any LMS. Its
addresses (/sim/...), its SOAP namespace and operations, and every name and figure in its catalogue were made up here.
No customer or institution appears in it. What passes against it shows that the LOS does its part, and nothing about a
real system (docs/integrations/SIMULATOR.md).

    with Simulator(products=25) as system:         # or: python -m tests.provider_simulator --port 8765
        system.require_bearer("a-token")           # sign-in: bearer, basic, an API key header, or OAuth 2.0
        system.change("products", "101", pricing={"rate": "2.75"})
        system.discontinue("products", "102")
        system.fail("rate_limited", times=1)       # one of FAULTS, for so many requests, from a given page
"""
import argparse
import base64
import copy
import datetime as dt
import json
import random
import time
from urllib.parse import parse_qs, unquote, urlsplit

from lxml import etree

if __name__ == "__main__":  # on its own: the record shapes come from the tests' module, which needs Django set up
    import os

    import django
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "los.settings")
    django.setup()

from ._integration_servers import HttpStub, Reply  # noqa: E402
from .integration_case import FIELDS, RECORD, collateral, product, rules  # noqa: E402

NAMESPACE = "urn:example:los-simulator"
SOAP_PATH = "/sim/soap"
PLACES = ("products", "collateral", "rules")
LISTS = {"GetProducts": "products", "GetCollateralTypes": "collateral", "GetRules": "rules"}
ONES = {"GetProduct": "products", "GetCollateralType": "collateral", "GetRule": "rules"}
FAULTS = ("unauthorised", "unavailable", "rate_limited", "timeout", "slow", "malformed", "unexpected_format", "partial", "duplicates")
LONG_AGO = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
SOAP_ENVELOPE = "http://schemas.xmlsoap.org/soap/envelope/"


def catalogue(size=25, seed=7):
    """`size` products unlike one another, three collateral types and the institution's rules. Product 101 is the one
    the tests match to the LOS's `personal` product; the rest differ in segment, price, limits, terms and fees."""
    pick = random.Random(seed)
    products = [product()]
    for number in range(102, 101 + size):
        low = pick.choice((500, 1_000, 2_500, 5_000))
        products.append(product(str(number), f"SP{number}", title=f"Simulated product {number}", segment=pick.choice(("RETAIL", "SME")),
            pricing={"rate": f"{pick.uniform(1.5, 6):.2f}"}, limits={"min": f"{low:,}", "max": f"{low * pick.choice((10, 20, 40)):,}.00"},
            months=[1, pick.choice((6, 12, 24, 36, 60))], charges=[{"code": "INS", "value": 1}, {"code": "FAC", "value": pick.choice((1, 2, 3, 5))}],
            incomeShare=pick.choice((30, 35, 40, 45)), schedule=pick.choice(("M", "W", "Q")), methods=pick.choice(("FLAT", "RB")),
            terms={"title": f"Simulated product {number} terms", "version": "SIM-1", "body": "Made up for tests."}))
    kinds = [collateral(), collateral("c2", "land", title="Land", cut=20, ltv=70), collateral("c3", "deposit", title="Cash deposit", cut=0, ltv=90)]
    return {"products": products, "collateral": kinds, "rules": [rules()]}


# ---------------------------------------------------------------------------
# What a mapping for it looks like: the same records and fields over either protocol
# ---------------------------------------------------------------------------


def place_of(category):
    from integrations.categories import CATEGORIES, COLLATERAL, INSTITUTION
    return {COLLATERAL: "collateral", INSTITUTION: "rules"}.get(CATEGORIES[category].scope, "products")


def record_of(place):
    return {key: value for key, value in RECORD.items() if place != "rules" or key in ("id", "status", "discontinued")}


def rest_mapping(category, *, size=10):
    place = place_of(category)
    return {"request": {"path": f"/sim/v1/{place}", "records": "data.items", "pagination": {"style": "page", "parameter": "page", "sizeParameter": "size", "size": size, "total": "meta.total"},
        "since": {"parameter": "updatedSince"}, "single": {"path": f"/sim/v1/{place}/{{externalId}}", "records": "data"}},
        "record": record_of(place), "fields": FIELDS[category]}


def soap_mapping(category, *, size=10):
    place = place_of(category)
    many, one = next(name for name, kept in LISTS.items() if kept == place), next(name for name, kept in ONES.items() if kept == place)
    return {"request": {"path": SOAP_PATH, "operation": many, "namespace": NAMESPACE, "action": f"{NAMESPACE}/{many}", "records": f"{many}Response.items.item",
        "pagination": {"style": "page", "parameter": "page", "sizeParameter": "size", "size": size, "total": f"{many}Response.total"}, "since": {"parameter": "updatedSince"},
        "single": {"operation": one, "action": f"{NAMESPACE}/{one}", "parameter": "id", "records": f"{one}Response.item"}},
        "record": record_of(place), "fields": FIELDS[category]}


# ---------------------------------------------------------------------------
# The system
# ---------------------------------------------------------------------------


class Simulator(HttpStub):
    def __init__(self, products=25, seed=7):
        super().__init__(self.reply)
        self.lists = catalogue(products, seed)
        for entries in self.lists.values():
            for entry in entries:
                entry["updatedAt"] = LONG_AGO.isoformat()
        self.credentials, self.issued, self.fault = None, set(), None

    # -- sign-in

    def require_bearer(self, token):
        self.credentials = ("bearer", token)

    def require_basic(self, user, password):
        self.credentials = ("basic", base64.b64encode(f"{user}:{password}".encode()).decode())

    def require_header(self, name, value):
        self.credentials = ("header", (name.lower(), value))

    def require_oauth(self, client_id, client_secret):
        """OAuth 2.0 client credentials at /sim/oauth/token; a token it issued is then needed everywhere else."""
        self.credentials = ("oauth", base64.b64encode(f"{client_id}:{client_secret}".encode()).decode())

    def signed_in(self, request):
        kind, expected = self.credentials or (None, None)
        given = request["headers"].get("authorization", "")
        if kind is None:
            return True
        if kind == "bearer":
            return given == f"Bearer {expected}"
        if kind == "basic":
            return given == f"Basic {expected}"
        if kind == "header":
            return request["headers"].get(expected[0]) == expected[1]
        return given.removeprefix("Bearer ") in self.issued

    # -- what it holds

    def find(self, place, id):
        return next(entry for entry in self.lists[place] if str(entry["id"]) == str(id))

    def change(self, place, id, **fields):
        """A new revision of one record, as of now: what an incremental synchronisation is asked for."""
        entry = self.find(place, id)
        entry.update(copy.deepcopy(fields))
        entry["rev"] = entry.get("rev", 1) + 1
        entry["updatedAt"] = dt.datetime.now(dt.timezone.utc).isoformat()

    def discontinue(self, place, id):
        self.change(place, id, state="CLOSED")

    def add(self, place, entry):
        self.lists[place].append({**copy.deepcopy(entry), "updatedAt": dt.datetime.now(dt.timezone.utc).isoformat()})

    def remove(self, place, id):
        self.lists[place] = [entry for entry in self.lists[place] if str(entry["id"]) != str(id)]

    # -- going wrong

    def fail(self, how, *, times=None, from_page=1, seconds=None):
        """`how` is one of FAULTS. It applies to so many requests (all, by default), from page `from_page` of a list."""
        if how not in FAULTS:
            raise ValueError(f"{how} isn't one of {FAULTS}")
        self.fault = {"how": how, "times": times, "from_page": from_page, "seconds": seconds}

    def mend(self):
        self.fault = None

    def _fault_now(self, page):
        fault = self.fault
        if not fault or (page or 1) < fault["from_page"] or fault["times"] == 0:
            return None
        if fault["times"] is not None:
            fault["times"] -= 1
        return fault

    # -- answering

    def reply(self, request):
        url = urlsplit(request["path"])
        if url.path == "/sim/oauth/token":
            return self.token(request)
        if url.path == "/sim/v1/ping" or (url.path == SOAP_PATH and request["method"] == "GET"):
            if not self.signed_in(request):
                return Reply(401, json_body={"error": "not signed in"})
            return Reply(json_body={"ok": True}) if url.path != SOAP_PATH else Reply(body=f'<definitions xmlns="http://schemas.xmlsoap.org/wsdl/" targetNamespace="{NAMESPACE}"/>', content_type="text/xml")
        soap = url.path == SOAP_PATH
        asked = self.soap_question(request["body"]) if soap else self.rest_question(url)
        if asked is None:
            return Reply(404, json_body={"error": "no such resource"})
        if not self.signed_in(request):
            return self.answer_fault(soap, "Client", "Not signed in") if soap else Reply(401, json_body={"error": "not signed in"})
        fault = self._fault_now(asked.get("page"))
        how = fault and fault["how"]
        if how == "unauthorised":
            return Reply(401, json_body={"error": "credentials refused"})
        if how == "unavailable":
            return Reply(503, json_body={"error": "down for maintenance"})
        if how == "rate_limited":
            return Reply(429, json_body={"error": "too many requests"}, headers={"Retry-After": "30"})
        if how == "malformed":
            return Reply(body=('<?xml version="1.0"?><soap:Envelope xmlns:soap="' + SOAP_ENVELOPE + '"><soap:Body>') if soap else '{"data": {"items": [{"id": "101",',
                content_type="text/xml" if soap else "application/json")
        if how == "unexpected_format":
            return Reply(body="<html><body>Service temporarily replaced by a maintenance page</body></html>", content_type="text/html")
        entries, total = self.select(asked)
        if how == "duplicates" and len(entries) > 1:
            entries = [*entries[:-1], entries[0]]  # the first record twice, in place of the last: the count still adds up
        if how == "partial":
            total += 5  # it says there are more than it will ever send
        answer = self.soap_answer(asked, entries, total) if soap else self.rest_answer(asked, entries, total)
        if how in ("slow", "timeout"):
            answer.delay = fault["seconds"] or (0.3 if how == "slow" else 5.0)
        return answer

    def token(self, request):
        if self.credentials and self.credentials[0] == "oauth" and request["headers"].get("authorization") == f"Basic {self.credentials[1]}":
            issued = f"sim-token-{len(self.issued) + 1}"
            self.issued.add(issued)
            return Reply(json_body={"access_token": issued, "token_type": "Bearer", "expires_in": 3600})
        return Reply(401, json_body={"error": "invalid_client"})

    def rest_question(self, url):
        parts = [unquote(part) for part in url.path.split("/") if part]
        if len(parts) < 3 or parts[:2] != ["sim", "v1"] or parts[2] not in PLACES or len(parts) > 4:
            return None
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        return {"place": parts[2], "id": parts[3] if len(parts) == 4 else None, "page": int(query.get("page", 1)), "size": int(query.get("size", 100)), "since": query.get("updatedSince")}

    def soap_question(self, body):
        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
        try:
            root = etree.fromstring(body, parser)
            operation = next(child for child in root.find(f"{{{SOAP_ENVELOPE}}}Body") if isinstance(child.tag, str))
        except (etree.XMLSyntaxError, StopIteration, TypeError, ValueError):
            return None
        name, given = etree.QName(operation).localname, {etree.QName(child).localname: child.text for child in operation if isinstance(child.tag, str)}
        if name not in LISTS and name not in ONES:
            return None
        return {"operation": name, "place": LISTS.get(name) or ONES[name], "id": given.get("id") if name in ONES else None, "page": int(given.get("page") or 1),
            "size": int(given.get("size") or 100), "since": given.get("updatedSince")}

    def select(self, asked):
        entries = self.lists[asked["place"]]
        if asked["id"] is not None:
            return [entry for entry in entries if str(entry["id"]) == asked["id"]], None
        if asked["since"]:
            since = dt.datetime.fromisoformat(asked["since"].replace("Z", "+00:00"))
            entries = [entry for entry in entries if dt.datetime.fromisoformat(entry["updatedAt"]) >= since]
        start = (asked["page"] - 1) * asked["size"]
        return entries[start:start + asked["size"]], len(entries)

    def rest_answer(self, asked, entries, total):
        if asked["id"] is not None:
            return Reply(json_body={"data": entries[0]}) if entries else Reply(404, json_body={"error": "no such record"})
        return Reply(json_body={"data": {"items": entries}, "meta": {"total": total, "page": asked["page"]}})

    def soap_answer(self, asked, entries, total):
        operation = asked["operation"]
        if asked["id"] is not None and not entries:
            return self.answer_fault(True, "Client", "No such record")
        envelope = etree.Element(f"{{{SOAP_ENVELOPE}}}Envelope", nsmap={"soap": SOAP_ENVELOPE, "s": NAMESPACE})
        answer = etree.SubElement(etree.SubElement(envelope, f"{{{SOAP_ENVELOPE}}}Body"), f"{{{NAMESPACE}}}{operation}Response")
        if asked["id"] is not None:
            as_xml(etree.SubElement(answer, f"{{{NAMESPACE}}}item"), entries[0])
        else:
            items = etree.SubElement(answer, f"{{{NAMESPACE}}}items")
            for entry in entries:
                as_xml(etree.SubElement(items, f"{{{NAMESPACE}}}item"), entry)
            etree.SubElement(answer, f"{{{NAMESPACE}}}total").text = str(total)
        return Reply(body=etree.tostring(envelope, xml_declaration=True, encoding="utf-8"), content_type="text/xml; charset=utf-8")

    def answer_fault(self, soap, code, text):
        return Reply(500, body=(f'<?xml version="1.0"?><soap:Envelope xmlns:soap="{SOAP_ENVELOPE}"><soap:Body><soap:Fault><faultcode>soap:{code}</faultcode>'
            f"<faultstring>{text}</faultstring></soap:Fault></soap:Body></soap:Envelope>"), content_type="text/xml; charset=utf-8")


def as_xml(element, value):
    """A record as elements: an object's names become children, and a list repeats its element once per entry."""
    for name, entry in value.items():
        for one in entry if isinstance(entry, list) else [entry]:
            child = etree.SubElement(element, f"{{{NAMESPACE}}}{name}")
            if isinstance(one, dict):
                as_xml(child, one)
            elif one is not None:
                child.text = str(one)


def main():
    """Runs it on its own, for trying a mapping by hand or in CI: python -m tests.provider_simulator --port 8765."""
    parser = argparse.ArgumentParser(description="A simulated lending system for tests (not any vendor's).")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--products", type=int, default=25)
    parser.add_argument("--token", help="require this bearer token")
    arguments = parser.parse_args()
    system = Simulator(arguments.products)
    if arguments.port:
        import threading
        from http.server import ThreadingHTTPServer
        handler = system.server.RequestHandlerClass
        system.server.server_close()
        system.server = ThreadingHTTPServer(("127.0.0.1", arguments.port), handler)
        system.server.daemon_threads = True
        system.thread = threading.Thread(target=system.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    if arguments.token:
        system.require_bearer(arguments.token)
    with system:
        print(json.dumps({"rest": f"{system.url}/sim/v1/products", "soap": f"{system.url}{SOAP_PATH}", "test": f"{system.url}/sim/v1/ping"}), flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
