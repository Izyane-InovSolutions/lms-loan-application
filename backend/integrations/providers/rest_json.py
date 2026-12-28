"""Any system that gives its configuration as JSON over HTTP. It knows no vendor: a mapping's request says the path,
the parameters, how a long list is paged, and where in the answer the records are."""
import json
import re
from decimal import Decimal
from urllib.parse import quote

from .base import Adapter, ProviderError, check_address_path, check_keys, check_name, check_pagination, check_path, check_since, only_reads, paged, records_in, written_since


def refuse_constant(name):
    raise ValueError(name)


def parse(body):
    """JSON with every number exact, or ProviderError. NaN and Infinity aren't JSON, whoever sends them."""
    try:
        return json.loads(body, parse_float=Decimal, parse_constant=refuse_constant)
    except (ValueError, RecursionError, UnicodeDecodeError):
        raise ProviderError("unexpected_answer", "Its answer isn’t JSON that can be read.") from None


def check_parameters(value, where):
    if not isinstance(value, dict) or len(value) > 30:
        raise ValueError(f"{where} is up to 30 names, each with a value.")
    for name, entry in value.items():
        check_name(name, where)
        if isinstance(entry, (dict, list)) or len(str(entry)) > 500:
            raise ValueError(f"{where}.{name} is one value of up to 500 characters.")
    return {name: ("true" if entry else "false") if isinstance(entry, bool) else str(entry) for name, entry in value.items() if entry is not None}


class RestJson(Adapter):
    key = "rest_json"
    label = "JSON over HTTP"

    @classmethod
    def check_request(cls, value):
        value = check_keys(value, ("method", "path", "params", "body", "records", "pagination", "since", "single"), "request")
        path, method = check_address_path(value.get("path"), "request.path"), value.get("method", "GET")
        if "{" in path or "}" in path:
            raise ValueError("request.path can’t have a placeholder. Only request.single.path has one: {externalId}.")
        if method not in ("GET", "POST"):
            raise ValueError("request.method is GET, or POST for a search.")
        if method == "POST" and not only_reads(path.rstrip("/").split("/")[-1]):
            raise ValueError("request.path: a POST is only sent to an operation whose name says it reads, such as /products/search. Anything else could change something in the other system.")
        kept = {"method": method, "path": path, "pagination": check_pagination(value.get("pagination"))}
        if value.get("params"):
            kept["params"] = check_parameters(value["params"], "request.params")
        if value.get("body"):
            if method != "POST" or not isinstance(value["body"], dict) or len(json.dumps(value["body"])) > 10000:
                raise ValueError("request.body is an object, for a POST.")
            kept["body"] = value["body"]
        if value.get("records"):
            kept["records"] = check_path(value["records"], "request.records")
        if value.get("since"):
            kept["since"] = check_since(value["since"])
        if value.get("single"):
            single = check_keys(value["single"], ("path", "records"), "request.single")
            one = check_address_path(single.get("path"), "request.single.path")
            if one.count("{externalId}") != 1 or re.search(r"[{}]", one.replace("{externalId}", "")):
                raise ValueError("request.single.path has {externalId} once, where the record’s identifier goes.")
            kept["single"] = {"path": one, **({"records": check_path(single["records"], "request.single.records")} if single.get("records") else {})}
        return kept

    def ask(self, request, parameters):
        if request["method"] == "POST":
            body = json.dumps({**request.get("body", {}), **parameters}).encode()
            return parse(self.http.send("POST", request["path"], params=request.get("params"), body=body, headers={"Content-Type": "application/json"}).body)
        return parse(self.http.send("GET", request["path"], params={**request.get("params", {}), **parameters}).body)

    def pages(self, request, *, since=None, external_id=None):
        if external_id is not None:
            single = request["single"]
            if not external_id.strip("."):
                raise ProviderError("request_refused", "That identifier can’t be part of an address.")  # “..” would be another path
            answer = parse(self.http.send("GET", single["path"].replace("{externalId}", quote(external_id, safe="")), params=request.get("params")).body)
            yield records_in(answer, single.get("records"))
            return
        changed = {request["since"]["parameter"]: written_since(since, request["since"]["format"])} if since else {}
        yield from paged(self.connection, request, lambda parameters: self.ask(request, {**changed, **parameters}))
