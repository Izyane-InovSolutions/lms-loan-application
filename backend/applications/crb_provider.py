"""Product 109 SOAP transport and sample bureau (api/_lib/crb/index.js/product109.js)."""
import base64
import hashlib
import logging
import os
import ssl
import time
from urllib.parse import urlsplit

import requests
from django.conf import settings
from requests.adapters import HTTPAdapter
from zeep import Client, Settings
from zeep.exceptions import Fault, TransportError
from zeep.helpers import serialize_object
from zeep.plugins import HistoryPlugin
from zeep.transports import Transport

from core.http import fail
from core.kv import kv
from core.security._js import js_string, js_trim, js_truthy
from core.settings_store import get_setting
from staff.integrations import PRODUCT109_REQUIRED, resolve_crb
from staff.views.users import js_to_number
from .applicant_rules import CRB_NOT_APPLICABLE, crb_applies
from .crb_normalize import build_stored_report, format_nrc
from .products import obj

log = logging.getLogger(__name__)
OPERATION = "getProduct109"


class CrbError(Exception):
    def __init__(self, message, *, code="crb_failed", uncertain=False):
        super().__init__(message)
        self.code, self.uncertain = code, uncertain


def config_of(resolved):
    config = dict(resolved["config"])
    saved = get_setting("crb") if resolved["source"] == "settings" else {}
    def number(key, env_name, fallback):
        raw = saved.get(key) if resolved["source"] == "settings" else os.environ.get(env_name, "").strip()
        value = js_to_number(raw)
        return value if js_truthy(value) else fallback
    config.update({"reportReason": number("reportReason", "CRB_REPORT_REASON", 2), "reportSector": number("reportSector", "CRB_REPORT_SECTOR", 2),
                   "timeoutMs": max(5, number("timeoutSeconds", "CRB_TIMEOUT_SECONDS", 30)) * 1000, "caFile": os.environ.get("CRB_CA_FILE", "").strip()})
    return config


def missing_config(config):
    return [env if config.get("source") == "environment" else label for key, env, label in PRODUCT109_REQUIRED if not js_truthy(config.get(key))]


def test_identity(config):
    value = js_trim(js_string(config.get("testIdentity") or ""))
    if not value:
        return None
    name = "CRB_TEST_IDENTITY" if config.get("source") == "environment" else "The bureau test identity"
    if settings.IS_PRODUCTION or os.environ.get("VERCEL_ENV") == "production":
        raise CrbError(f"{name} is set on a production deployment. Remove it.", code="crb_not_configured")
    parts = [js_trim(part) for part in value.split("|")]
    if len(parts) < 3 or not all(parts[:3]):
        raise CrbError(f'{name} must be "NRC|other names|surname".', code="crb_not_configured")
    return dict(zip(("nrc", "otherNames", "surname"), parts[:3]))


def identity_for(application):
    if not crb_applies(application.get("loanType"), application.get("data")):
        fail(422, CRB_NOT_APPLICABLE, "crb_not_applicable")
    personal = application.get("loanType") == "personal"
    source = obj(obj(application.get("data")).get("personalInfo" if personal else "directorInfo"))
    def clean(key):
        value = source.get(key)
        return " ".join(js_trim(value).split()) if isinstance(value, str) else ""
    nrc, first, surname = format_nrc(clean("nrc" if personal else "applicantNrc")), clean("firstName" if personal else "applicantFirstName"), clean("surname" if personal else "applicantLastName")
    other = " ".join(part for part in (first, clean("middleName" if personal else "applicantMiddleName")) if part)
    missing = [label for value, label in ((nrc, "NRC"), (first, "first name"), (surname, "surname")) if not value]
    if missing:
        fail(422, f"The application has no {', '.join(missing)} for the applicant, so the bureau cannot be asked.", "crb_identity_incomplete")
    import re
    if not re.fullmatch(r"[0-9]{6}/[0-9]{2}/[0-9]", nrc):
        fail(422, "The applicant’s NRC is not in the 123456/78/9 format, so the bureau cannot be asked.", "crb_identity_invalid")
    return {"nrc": nrc, "otherNames": other, "surname": surname, "name": f"{other} {surname}", "dateOfBirth": clean("birthDate" if personal else "applicantBirthDate") or None}


def demo_report(identity):
    digest = hashlib.sha256(js_string(identity.get("nrc") or identity.get("name") or "unknown").encode()).digest()
    score = 350 + int.from_bytes(digest[:2], "big") % 450
    arrears = 1 + digest[3] % 3 if score < 500 else 0
    return {"score": score, "report": {"sample": True, "band": "Very low risk" if score >= 700 else "Low risk" if score >= 600 else "Medium risk" if score >= 500 else "High risk",
        "openAccounts": 1 + digest[2] % 5, "accountsInArrears": arrears, "enquiriesLast6Months": digest[4] % 6,
        "summary": f"{arrears} {'account' if arrears == 1 else 'accounts'} in arrears. Sample data, not a real bureau report." if arrears else "No accounts in arrears. Sample data, not a real bureau report."}}


def classify(error, *, sent):
    cause, seen = error, set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, CrbError):
            return cause
        cause = cause.__cause__ or cause.__context__
    if isinstance(error, requests.exceptions.SSLError):
        return CrbError("The credit bureau’s certificate could not be verified.", code="crb_tls_failed")
    if isinstance(error, (requests.exceptions.Timeout, TimeoutError)) or "timeout" in str(error).lower():
        return CrbError("The credit bureau did not answer in time.", code="crb_timeout", uncertain=sent)
    if isinstance(error, requests.exceptions.ConnectionError) and any(name in repr(error) for name in ("NewConnectionError", "NameResolutionError", "getaddrinfo", "actively refused", "refused")):
        return CrbError("The credit bureau could not be reached.", code="crb_unreachable")
    if isinstance(error, Fault):
        return CrbError("The credit bureau rejected the request.", code="crb_fault")
    status = error.status_code if isinstance(error, TransportError) else getattr(getattr(error, "response", None), "status_code", None)
    if status is not None and status >= 500:
        return CrbError("The credit bureau reported an error.", code="crb_server_error")
    return CrbError("The credit bureau sent an answer we could not read.", code="crb_malformed_response", uncertain=True) if sent else CrbError("The credit bureau’s service description could not be loaded.", code="crb_wsdl_failed")


def validate_url(url):
    parsed = urlsplit(url)
    if not parsed.scheme or not parsed.hostname:
        raise ValueError("Invalid bureau URL")
    if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise CrbError("The credit bureau address must use HTTPS.", code="crb_insecure_url")
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Unsupported bureau URL protocol")


class BureauSession(requests.Session):
    def request(self, method, url, **kwargs):
        validate_url(url)
        kwargs["allow_redirects"] = False
        response = super().request(method, url, **kwargs)
        if response.status_code in (401, 403):
            response.close()
            raise CrbError("The credit bureau refused our credentials.", code="crb_auth_failed")
        return response


class ExtraCaAdapter(HTTPAdapter):
    def __init__(self, ca_file):
        self.context = ssl.create_default_context()
        self.context.load_verify_locations(cafile=ca_file)
        super().__init__()
    def init_poolmanager(self, *args, **kwargs):
        kwargs["ssl_context"] = self.context
        return super().init_poolmanager(*args, **kwargs)


class WsdlCache:
    def __init__(self, config):
        encoded = "|".join(js_string(config.get(key) or "") for key in ("wsdlUrl", "transportUsername", "transportPassword", "caFile", "timeoutMs"))
        self.prefix = "los:cache:crb-wsdl:" + hashlib.sha256(encoded.encode()).hexdigest() + ":"
    def key(self, url):
        return self.prefix + hashlib.sha256(url.encode()).hexdigest()
    def get(self, url):
        validate_url(url)
        try:
            saved = kv.get(self.key(url))
            return base64.b64decode(saved) if isinstance(saved, str) else None
        except Exception:
            return None
    def add(self, url, content):
        try:
            kv.set(self.key(url), base64.b64encode(content).decode(), ex=24 * 60 * 60)
        except Exception:
            log.warning("Bureau WSDL cache unavailable")


class BureauTransport(Transport):
    def load(self, url):
        # Includes schema imports; file:// and local paths cannot bypass URL checks.
        validate_url(url)
        return super().load(url)


def load_client(config, *, fresh=False):
    session = BureauSession()
    session.trust_env = False
    pair = f"{config.get('transportUsername') or ''}:{config.get('transportPassword') or ''}"
    session.headers["Authorization"] = "Basic " + base64.b64encode(pair.encode("utf-8")).decode()
    if config.get("caFile"):
        session.mount("https://", ExtraCaAdapter(config["caFile"]))
    timeout = config.get("timeoutMs", 30000) / 1000
    transport = BureauTransport(cache=None if fresh else WsdlCache(config), timeout=timeout, operation_timeout=timeout, session=session)
    for attempt in range(3):
        try:
            history = HistoryPlugin(maxlen=1)
            client = Client(config["wsdlUrl"], transport=transport, settings=Settings(force_https=False), plugins=[history])
            client.los_history = history
            return client
        except Exception as error:
            failure = classify(error, sent=False)
            if failure.code not in ("crb_timeout", "crb_unreachable", "crb_server_error") or attempt == 2:
                session.close()
                raise failure from error
            time.sleep(.5 * (attempt + 1))


def operation_of(client):
    for service in client.wsdl.services.values():
        for port in service.ports.values():
            operation = port.binding._operations.get(OPERATION)
            if operation is not None:
                return operation, client.bind(service.name, port.name)
    raise CrbError(f"The bureau's WSDL has no {OPERATION} operation.", code="crb_contract_mismatch")


def build_arguments(client, config, identity):
    values = {"username": config.get("messageUsername"), "password": config.get("messagePassword"), "code": config.get("code"), "infinityCode": config.get("infinityCode"), "nationalID": identity["nrc"], "name1": identity["otherNames"], "name2": identity["surname"], "reportReason": config.get("reportReason"), "reportSector": config.get("reportSector")}
    operation, service = operation_of(client)
    order = [name for name, _ in operation.input.body.type.elements]
    missing = [name for name in values if name not in order]
    if missing:
        raise CrbError(f"The bureau's WSDL does not accept: {', '.join(missing)}.", code="crb_contract_mismatch")
    return {name: values[name] for name in order if name in values}, service


def present_result(client, result):
    """Zeep materializes absent optional fields as None; node-soap omits them.

    Use the received XML to retain only fields actually sent, while preserving an
    explicit xsi:nil. This also keeps report fingerprints identical between clients.
    """
    envelope = client.los_history.last_received["envelope"]
    soap_body = next(element for element in envelope if element.tag.rsplit("}", 1)[-1] == "Body")
    operation = next(iter(soap_body))
    if isinstance(result, dict) and "return" in result:
        result = result["return"]
    children = list(operation)
    if len(children) == 1 and children[0].tag.rsplit("}", 1)[-1] == "return":
        operation = children[0]
    def present(value, element):
        if not isinstance(value, dict):
            return value
        supplied = {}
        for child in element:
            supplied.setdefault(child.tag.rsplit("}", 1)[-1], []).append(child)
        output = {}
        for key, entry in value.items():
            nodes = supplied.get(key)
            if nodes is None:
                continue
            output[key] = [present(item, nodes[index] if index < len(nodes) else nodes[-1]) for index, item in enumerate(entry)] if isinstance(entry, list) else present(entry, nodes[0])
        return output
    return present(result, operation)


class Product109Provider:
    name, label, sample = "product109", "Credit bureau (Product 109)", False
    def __init__(self, config):
        self.config = config
    def ready(self):
        missing = missing_config(self.config)
        if missing:
            raise CrbError(f"The credit bureau is not fully set up (missing {', '.join(missing)}).", code="crb_not_configured")
        return test_identity(self.config)
    def fetch_report(self, identity):
        test = self.ready()
        sent = test or identity
        client = load_client(self.config)
        try:
            arguments, service = build_arguments(client, self.config, sent)
            try:
                result = serialize_object(service[OPERATION](**arguments), target_cls=dict)
                result = present_result(client, result)
            except Exception as error:
                raise classify(error, sent=True) from error
        finally:
            client.transport.session.close()
        # Zeep unwraps a sole return element; preserve the explicit wrapper too.
        body = result["return"] if isinstance(result, dict) and "return" in result else result
        if not js_truthy(body) or not isinstance(body, (dict, list)):
            raise CrbError("The credit bureau sent an empty answer.", code="crb_malformed_response", uncertain=True)
        stored = build_stored_report(body, sent)
        if test:
            stored["report"]["testIdentity"] = {"nrc": test["nrc"], "applicantNrc": identity["nrc"]}
        return stored
    def test_connection(self):
        self.ready()
        start = time.monotonic()
        client = load_client(self.config, fresh=True)
        try:
            build_arguments(client, self.config, {"nrc": "000000/00/0", "otherNames": "Test", "surname": "Test"})
        finally:
            client.transport.session.close()
        return {"milliseconds": int((time.monotonic() - start) * 1000)}


class DemoProvider:
    name, label, sample = "demo", "Sample data", True
    fetch_report = staticmethod(demo_report)


def provider_for(resolved):
    if not resolved["provider"] or resolved["provider"] == "none":
        return None
    if resolved["provider"] == "demo":
        return DemoProvider()
    if resolved["provider"] == "product109":
        return Product109Provider(resolved["config"])
    raise RuntimeError(f'Unknown CRB_PROVIDER "{resolved["provider"]}". Use "product109", "demo", "none", or add the bureau\'s adapter in api/_lib/crb.')


def get_crb():
    resolved = resolve_crb(get_setting("crb"))
    return provider_for({**resolved, "config": config_of(resolved)})


def settings_config(form):
    def number(key, fallback):
        value = js_to_number(form.get(key))
        return value if js_truthy(value) else fallback
    return {**{key: form.get(key) or "" for key, _, _ in PRODUCT109_REQUIRED},
            "testIdentity": form.get("testIdentity") or "", "source": "settings",
            "reportReason": number("reportReason", 2), "reportSector": number("reportSector", 2),
            "timeoutMs": max(5, number("timeoutSeconds", 30)) * 1000,
            "caFile": os.environ.get("CRB_CA_FILE", "").strip()}
