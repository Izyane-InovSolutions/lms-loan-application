"""Stand-ins for the connection tests in Settings (settings-admin group).

Every route lives under /s4/, a prefix only this group uses, so it never collides with the
ZRA stand-in (/zra) or another group's handlers.

    /s4/lms/ok/…       a Frappe LMS that accepts any credentials
    /s4/lms/denied/…   a Frappe LMS that refuses them (401)
    /s4/crb            a Product 109 bureau: the WSDL (GET ?wsdl)
    /s4/kyc/…          a customer-records platform: /person/<id> answers, /missing/<id> is 404
    /s4/ai/v1/…        an OpenAI-compatible model server that answers {"ok": true}
    /s4/ai-down/v1/…   one that answers 503
"""

import json

from harness import config
from harness.stubs import route

# --- LMS (Frappe) ---------------------------------------------------------------------


@route("POST", "/s4/lms/ok/login")
def lms_login(request):
    return 200, {"message": {"sid": "stub-session"}}


@route("GET", "/s4/lms/ok/")
def lms_ok(request):
    return 200, {"message": []}


@route("GET", "/s4/lms/denied/")
def lms_denied(request):
    return 401, {"message": "Invalid API key or secret."}


@route("POST", "/s4/lms/denied/login")
def lms_denied_login(request):
    return 401, {"message": "Incorrect password."}


# --- Credit bureau (Product 109 over SOAP) ---------------------------------------------

_CRB_INPUTS = ["username", "password", "code", "infinityCode", "name1", "name2", "nationalID", "reportSector", "reportReason"]


def _crb_wsdl(location: str) -> str:
    inputs = "".join(f'<xs:element name="{name}" type="xs:string" minOccurs="0"/>' for name in _CRB_INPUTS)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="http://schemas.xmlsoap.org/wsdl/" xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/"
  xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:tns="http://ws.stub.crb/" targetNamespace="http://ws.stub.crb/" name="Product109Service">
  <types>
    <xs:schema targetNamespace="http://ws.stub.crb/" elementFormDefault="unqualified">
      <xs:element name="getProduct109" type="tns:getProduct109"/>
      <xs:element name="getProduct109Response" type="tns:getProduct109Response"/>
      <xs:complexType name="getProduct109"><xs:sequence>{inputs}</xs:sequence></xs:complexType>
      <xs:complexType name="getProduct109Response"><xs:sequence>
        <xs:element name="return" type="xs:string" minOccurs="0"/>
      </xs:sequence></xs:complexType>
    </xs:schema>
  </types>
  <message name="getProduct109"><part name="parameters" element="tns:getProduct109"/></message>
  <message name="getProduct109Response"><part name="parameters" element="tns:getProduct109Response"/></message>
  <portType name="Product109"><operation name="getProduct109"><input message="tns:getProduct109"/><output message="tns:getProduct109Response"/></operation></portType>
  <binding name="Product109PortBinding" type="tns:Product109">
    <soap:binding transport="http://schemas.xmlsoap.org/soap/http" style="document"/>
    <operation name="getProduct109"><soap:operation soapAction=""/><input><soap:body use="literal"/></input><output><soap:body use="literal"/></output></operation>
  </binding>
  <service name="Product109Service"><port name="Product109Port" binding="tns:Product109PortBinding"><soap:address location="{location}"/></port></service>
</definitions>"""


@route("GET", "/s4/crb")
def crb_wsdl(request):
    return 200, _crb_wsdl(f"{config.STUB_URL}/s4/crb"), {"Content-Type": "text/xml; charset=utf-8"}


@route("GET", "/s4/crb-denied")
def crb_denied(request):
    return 401, "Unauthorized"


# --- Customer records (KYC) -----------------------------------------------------------


@route("GET", "/s4/kyc/person/")
def kyc_person(request):
    number = request.path.rsplit("/", 1)[-1]
    return 200, {
        "found": True,
        "data": {
            "nrc": number,
            "firstName": "Chipo",
            "surname": "Banda",
            "phone": "0971234567",
            "apiToken": "never-shown",
        },
    }


@route("GET", "/s4/kyc/missing/")
def kyc_missing(request):
    return 404, {"error": "not found"}


@route("GET", "/s4/kyc/broken/")
def kyc_broken(request):
    return 500, {"error": "boom"}


# --- AI (OpenAI-compatible chat completions) -------------------------------------------


@route("POST", "/s4/ai/v1/chat/completions")
def ai_ok(request):
    return 200, {"choices": [{"message": {"content": json.dumps({"ok": True})}, "finish_reason": "stop"}]}


@route("POST", "/s4/ai-down/v1/chat/completions")
def ai_down(request):
    return 503, "model is loading"
