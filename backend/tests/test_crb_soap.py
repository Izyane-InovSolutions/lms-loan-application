"""Real WSDL parsing and SOAP over a disposable loopback server, compared with Node."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from xml.etree import ElementTree as ET

import pytest

from applications import crb_provider as p
from applications.crb_outcome import outcome_of
from tests import golden

MODULE = "test_crb_soap"

ARGUMENTS = ("username", "password", "code", "infinityCode", "nationalID", "name1", "name2", "reportReason", "reportSector")
IDENTITY = {"nrc": "123456/78/9", "otherNames": "Ada C", "surname": "Banda"}


@pytest.fixture(autouse=True)
def isolated_wsdl_cache(monkeypatch):
    class Cache:
        def __init__(self):
            self.values = {}
        def get(self, key):
            return self.values.get(key)
        def set(self, key, value, *, ex):
            assert key.startswith("los:cache:crb-wsdl:") and ex == 86400
            self.values[key] = value
    monkeypatch.setattr(p, "kv", Cache())


def wsdl(base, names):
    inputs = "".join(f'<xsd:element name="{name}" type="xsd:string" minOccurs="0"/>' for name in names)
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="http://schemas.xmlsoap.org/wsdl/" xmlns:tns="urn:parity:crb" xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/" xmlns:xsd="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:parity:crb">
<types><xsd:schema targetNamespace="urn:parity:crb" elementFormDefault="qualified">
<xsd:element name="getProduct109"><xsd:complexType><xsd:sequence>{inputs}</xsd:sequence></xsd:complexType></xsd:element>
<xsd:complexType name="Profile"><xsd:sequence><xsd:element name="nationalID" type="xsd:string" minOccurs="0"/><xsd:element name="otherNames" type="xsd:string" minOccurs="0"/><xsd:element name="surname" type="xsd:string" minOccurs="0"/><xsd:element name="fullName" type="xsd:string" minOccurs="0" nillable="true"/></xsd:sequence></xsd:complexType>
<xsd:complexType name="Score"><xsd:sequence><xsd:element name="positiveScore" type="xsd:int"/><xsd:element name="grade" type="xsd:string" minOccurs="0"/><xsd:element name="scoreBand" type="xsd:string" minOccurs="0"/></xsd:sequence></xsd:complexType>
<xsd:complexType name="ReportData"><xsd:sequence><xsd:element name="personalProfile" type="tns:Profile" minOccurs="0"/><xsd:element name="scoreOutput" type="tns:Score" minOccurs="0"/></xsd:sequence></xsd:complexType>
<xsd:element name="getProduct109Response"><xsd:complexType><xsd:sequence><xsd:element name="return"><xsd:complexType><xsd:sequence><xsd:element name="responseCode" type="xsd:int"/><xsd:element name="reportData" type="tns:ReportData" minOccurs="0"/></xsd:sequence></xsd:complexType></xsd:element></xsd:sequence></xsd:complexType></xsd:element>
</xsd:schema></types>
<message name="Request"><part name="parameters" element="tns:getProduct109"/></message><message name="Response"><part name="parameters" element="tns:getProduct109Response"/></message>
<portType name="BureauPort"><operation name="getProduct109"><input message="tns:Request"/><output message="tns:Response"/></operation></portType>
<binding name="BureauBinding" type="tns:BureauPort"><soap:binding style="document" transport="http://schemas.xmlsoap.org/soap/http"/><operation name="getProduct109"><soap:operation soapAction="urn:getProduct109"/><input><soap:body use="literal"/></input><output><soap:body use="literal"/></output></operation></binding>
<service name="Bureau"><port name="BureauPort" binding="tns:BureauBinding"><soap:address location="{base}/bureau"/></port></service></definitions>'''.encode()


@contextmanager
def bureau(*, names=ARGUMENTS, wsdl_status=200, soap_status=200, mode="ok", answer=None):
    """`answer` replaces what is inside getProduct109Response."""
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            calls.append({"method": "GET", "authorization": self.headers.get("Authorization")})
            self.send_response(wsdl_status)
            self.send_header("Content-Type", "text/xml")
            self.end_headers()
            self.wfile.write(wsdl(f"http://127.0.0.1:{self.server.server_port}", names) if wsdl_status == 200 else b"Refused")
        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            calls.append({"method": "POST", "authorization": self.headers.get("Authorization"), "raw": raw})
            self.send_response(soap_status)
            self.send_header("Content-Type", "text/xml")
            self.end_headers()
            if mode == "fault":
                body = '<soap:Fault><faultcode>soap:Server</faultcode><faultstring>private details must not be echoed</faultstring></soap:Fault>'
            elif mode == "bad":
                self.wfile.write(b"not XML")
                return
            elif answer is not None:
                body = f'<getProduct109Response xmlns="urn:parity:crb">{answer}</getProduct109Response>'
            else:
                body = '<getProduct109Response xmlns="urn:parity:crb"><return><responseCode>0</responseCode><reportData><personalProfile><nationalID>123456/78/9</nationalID><otherNames>Ada C</otherNames><surname>Banda</surname></personalProfile><scoreOutput><positiveScore>650</positiveScore><grade>A</grade></scoreOutput></reportData></return></getProduct109Response>'
            self.wfile.write(('<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>' + body + '</soap:Body></soap:Envelope>').encode())
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    config = {"source": "settings", "wsdlUrl": f"http://127.0.0.1:{server.server_port}/wsdl", "transportUsername": "parity-transport-user", "transportPassword": "parity-transport-password", "messageUsername": "parity-message-user", "messagePassword": "parity-message-password", "code": "PARITY", "infinityCode": "TEST", "reportReason": 2, "reportSector": 2, "timeoutMs": 5000, "caFile": "", "testIdentity": ""}
    try:
        yield config, calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)



def soap_values(raw):
    """The operation's arguments as sent, in order: [[name, value], ...]."""
    operation = list(ET.fromstring(raw).find('{http://schemas.xmlsoap.org/soap/envelope/}Body'))[0]
    return [[element.tag.split('}')[-1], element.text] for element in operation]


def node_expectations(case, config):
    """Node's recorded answer, and the SOAP requests and Authorization headers the stand-in saw Node send."""
    port = config["wsdlUrl"].split(":")[2].split("/")[0]
    # The stand-in's port changes per run; fixtures hold it as a placeholder.
    return golden.expectations(MODULE, case, {"config": config, "identity": IDENTITY}, None, substitutions={"127.0.0.1:<port>": f"127.0.0.1:{port}"})


def result_of(provider):
    try:
        return {"value": provider.fetch_report(IDENTITY)}
    except p.CrbError as error:
        return {"error": str(error), "code": error.code, "uncertain": error.uncertain}


def test_soap_report_and_exact_argument_order_match_node():
    with bureau(names=tuple(reversed(ARGUMENTS))) as (config, calls):
        for source, _, expected in node_expectations("report-argument-order", config):
            calls.clear()
            p.kv.values.clear()
            assert result_of(p.Product109Provider(config)) == expected["result"], source
            posts = [soap_values(call["raw"]) for call in calls if call["method"] == "POST"]
            assert len(expected["soap"]) == 1 and posts == expected["soap"], source
            assert [key for key, value in posts[0]] == list(reversed(ARGUMENTS))
            assert len(expected["authorization"]) == 1 and sorted({call["authorization"] for call in calls}) == expected["authorization"], source
        calls.clear()
        p.Product109Provider(config).test_connection()
        assert [call["method"] for call in calls] == ["GET"]


# A SOAP call refused with 401 or 403 has no recorded Node answer (Node is retired): it is checked by
# test_refused_credentials_have_their_own_error alone.
@pytest.mark.parametrize("options", [{"names": ARGUMENTS[:-1]}, {"wsdl_status": 401}, {"wsdl_status": 403}, {"mode": "fault", "soap_status": 500}, {"mode": "bad"}])
def test_soap_refusals_match_node(options):
    case = "refusal-" + "-".join(f"{key}={len(value) if key == 'names' else value}" for key, value in sorted(options.items()))
    with bureau(**options) as (config, calls):
        for source, _, expected in node_expectations(case, config):
            p.kv.values.clear()
            assert result_of(p.Product109Provider(config)) == expected["result"], source
            assert "private details" not in expected["result"]["error"]


PROFILE = "<personalProfile><nationalID>{}</nationalID></personalProfile>"


@pytest.mark.parametrize("answer, outcome, code", [
    ("<return><responseCode>200</responseCode><reportData>" + PROFILE.format("123456/78/9") + "</reportData></return>", "report", 200),
    ("<return><responseCode>200</responseCode><reportData>" + PROFILE.format("111111/11/1") + "</reportData></return>", "identity_mismatch", 200),
    ("<return><responseCode>200</responseCode><reportData><scoreOutput><positiveScore>650</positiveScore></scoreOutput></reportData></return>", "incomplete", 200),
    ("<return><responseCode>109</responseCode></return>", "unconfirmed", 109),  # all that the bureau sent on 15 December 2026
    ("<return><responseCode>200</responseCode></return>", "unconfirmed", 200),  # even a code that also comes with reports
    ("<return><responseCode>31337</responseCode><reportData/></return>", "unconfirmed", 31337),
])
def test_what_each_answer_is_taken_for(answer, outcome, code):
    # Node's report for these answers was never recorded (Node is retired), so only Django's reading is checked.
    with bureau(answer=answer) as (config, _):
        built = result_of(p.Product109Provider(config))["value"]
    assert (outcome_of(built["report"]), built["report"]["responseCode"]) == (outcome, code)


@pytest.mark.parametrize("answer", ["", "<return/>"])
def test_an_empty_answer_is_an_error(answer):
    with bureau(answer=answer) as (config, _):
        assert result_of(p.Product109Provider(config)) == {"error": "The credit bureau sent an empty answer.", "code": "crb_malformed_response", "uncertain": True}


@pytest.mark.parametrize("options", [{"wsdl_status": 401}, {"wsdl_status": 403}, {"soap_status": 401}, {"soap_status": 403}])
def test_refused_credentials_have_their_own_error(options):
    with bureau(**options) as (config, _):
        assert result_of(p.Product109Provider(config))["code"] == "crb_auth_failed"
