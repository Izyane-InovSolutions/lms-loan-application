"""Any system that gives its configuration through a SOAP operation. It knows no vendor: a mapping's request names the
operation, its namespace and its parameters, and where in the answer the records are.

The envelope is built here from checked names and values, never from text. The answer is read without entities, a
document type or anything fetched from elsewhere, and element names lose their prefix, as a mapping can't know it."""
import re

from lxml import etree

from .base import Adapter, ProviderError, check_address_path, check_keys, check_pagination, check_path, check_since, only_reads, paged, records_in, written_since

ENVELOPES = {"1.1": "http://schemas.xmlsoap.org/soap/envelope/", "1.2": "http://www.w3.org/2003/05/soap-envelope"}
NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,79}")
DEEPEST, MOST_ELEMENTS = 60, 200_000


def check_element(value, where):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError(f"{where} is the name of an element.")
    return value


def check_operation(value, where):
    if not only_reads(check_element(value, where)):
        raise ValueError(f"{where}: only an operation whose name says it reads is called, such as GetProducts or QueryProduct. Anything else could change something in the other system.")
    return value


def check_tree(value, where, depth=0):
    """Parameters as nested names and values: each becomes an element, a list becomes one element for each entry."""
    if depth > 8 or not isinstance(value, dict) or len(value) > 50:
        raise ValueError(f"{where} is up to 50 names, each with a value.")
    for name, entry in value.items():
        check_element(name, where)
        for one in entry if isinstance(entry, list) else [entry]:
            if isinstance(one, dict):
                check_tree(one, f"{where}.{name}", depth + 1)
            elif isinstance(one, list) or len(str(one)) > 500 or re.search(r"[^\x20-\ud7ff\ue000-\ufffd]", str(one)):
                raise ValueError(f"{where}.{name} is a value of up to 500 ordinary characters.")
    return value


def put(parent, name, value, namespace):
    if isinstance(value, list):
        for entry in value:
            put(parent, name, entry, namespace)
        return
    element = etree.SubElement(parent, f"{{{namespace}}}{name}" if namespace else name)
    if isinstance(value, dict):
        for key, entry in value.items():
            put(element, key, entry, namespace)
    elif value is not None:
        element.text = ("true" if value else "false") if isinstance(value, bool) else str(value)


def parse(body):
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False, huge_tree=False, recover=False, remove_comments=True, remove_pis=True)
    try:
        root = etree.fromstring(body, parser)
    except (etree.XMLSyntaxError, ValueError):
        raise ProviderError("unexpected_answer", "Its answer isn’t XML that can be read.") from None
    if root is None or root.getroottree().docinfo.doctype or root.getroottree().docinfo.internalDTD is not None:
        raise ProviderError("unexpected_answer", "Its answer has a document type, which isn’t accepted.")
    if sum(1 for _ in root.iter()) > MOST_ELEMENTS:
        raise ProviderError("answer_too_large", "Its answer has more elements than can be read.")
    return root


def as_value(element, depth=0):
    """An element as a mapping sees it: text, or a dictionary of its children by name. `@name` is an attribute, and
    `#text` the text of an element that also has attributes. The same name twice is a list."""
    if depth > DEEPEST:
        raise ProviderError("unexpected_answer", "Its answer is nested too deeply.")
    if element.get(NIL) in ("true", "1"):
        return None
    attributes = {f"@{etree.QName(name).localname}": value for name, value in element.attrib.items() if name != NIL}
    children = [child for child in element if isinstance(child.tag, str)]
    written = (element.text or "").strip()
    if not children:
        return {**attributes, "#text": written} if attributes else written
    found = dict(attributes)
    for child in children:
        name, value = etree.QName(child).localname, as_value(child, depth + 1)
        if name in found:
            found[name] = [*found[name], value] if isinstance(found[name], list) else [found[name], value]
        else:
            found[name] = value
    return found


class SoapXml(Adapter):
    key = "soap_xml"
    label = "SOAP"

    @classmethod
    def check_request(cls, value):
        value = check_keys(value, ("path", "operation", "namespace", "action", "version", "qualified", "parameters", "records", "pagination", "since", "single"), "request")
        namespace, action, version = value.get("namespace"), value.get("action"), value.get("version", "1.1")
        if not isinstance(namespace, str) or not re.fullmatch(r"[^\s<>\"&]{1,300}", namespace):
            raise ValueError("request.namespace is the namespace of the operation, as its WSDL gives it.")
        if action is not None and (not isinstance(action, str) or not re.fullmatch(r"[\x21\x23-\x7e]{0,300}", action)):
            raise ValueError("request.action is the SOAPAction, as the WSDL gives it.")
        if version not in ENVELOPES:
            raise ValueError("request.version is 1.1 or 1.2.")
        if not value.get("records"):
            raise ValueError("request.records says where in the answer’s body the records are, such as GetProductsResponse.products.product.")
        kept = {"path": check_address_path(value.get("path", "/"), "request.path"), "operation": check_operation(value.get("operation"), "request.operation"), "namespace": namespace, "action": action or "", "version": version,
            "qualified": value.get("qualified") is not False, "records": check_path(value["records"], "request.records"), "pagination": check_pagination(value.get("pagination"))}
        for key in ("parameter", "sizeParameter"):
            if key in kept["pagination"]:
                check_element(kept["pagination"][key], f"request.pagination.{key}")
        if "{" in kept["path"] or "}" in kept["path"]:
            raise ValueError("request.path can’t have a placeholder.")
        if value.get("parameters"):
            kept["parameters"] = check_tree(value["parameters"], "request.parameters")
        if value.get("since"):
            kept["since"] = check_since(value["since"])
            check_element(kept["since"]["parameter"], "request.since.parameter")
        if value.get("single"):
            single = check_keys(value["single"], ("operation", "action", "parameter", "records"), "request.single")
            kept["single"] = {"operation": check_operation(single.get("operation"), "request.single.operation"), "action": str(single.get("action") or ""), "parameter": check_element(single.get("parameter"), "request.single.parameter"),
                "records": check_path(single.get("records"), "request.single.records")}
            if not re.fullmatch(r"[\x21\x23-\x7e]{0,300}", kept["single"]["action"]):
                raise ValueError("request.single.action is the SOAPAction, as the WSDL gives it.")
        return kept

    def test(self):
        status = self.http.send("GET", self.connection.test_path or "/?wsdl", accept="*/*").status
        return f"It answered {status}."

    def call(self, request, operation, action, parameters):
        envelope_namespace = ENVELOPES[request["version"]]
        envelope = etree.Element(f"{{{envelope_namespace}}}Envelope", nsmap={"soap": envelope_namespace})
        asked = etree.SubElement(etree.SubElement(envelope, f"{{{envelope_namespace}}}Body"), f"{{{request['namespace']}}}{operation}", nsmap={None: request["namespace"]} if request["qualified"] else {"op": request["namespace"]})
        for name, value in parameters.items():
            put(asked, name, value, request["namespace"] if request["qualified"] else None)
        headers = {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"{action}"'} if request["version"] == "1.1" else {"Content-Type": "application/soap+xml; charset=utf-8" + (f'; action="{action}"' if action else "")}
        answer = self.http.send("POST", request["path"], body=etree.tostring(envelope, xml_declaration=True, encoding="utf-8"), headers=headers, accept="text/xml, application/soap+xml")
        root = parse(answer.body)
        body = next((child for child in root if isinstance(child.tag, str) and etree.QName(child).localname == "Body"), None)
        if etree.QName(root).localname != "Envelope" or body is None:
            raise ProviderError("unexpected_answer", "Its answer isn’t a SOAP envelope.")
        if any(isinstance(child.tag, str) and etree.QName(child).localname == "Fault" for child in body):
            raise ProviderError("provider_fault", "It answered with a SOAP fault.")  # what the fault says may repeat the request
        return as_value(body) or {}

    def pages(self, request, *, since=None, external_id=None):
        given = request.get("parameters", {})
        if external_id is not None:
            single = request["single"]
            yield records_in(self.call(request, single["operation"], single["action"], {**given, single["parameter"]: external_id}), single["records"])
            return
        changed = {request["since"]["parameter"]: written_since(since, request["since"]["format"])} if since else {}
        yield from paged(self.connection, request, lambda parameters: self.call(request, request["operation"], request["action"], {**given, **changed, **parameters}))
