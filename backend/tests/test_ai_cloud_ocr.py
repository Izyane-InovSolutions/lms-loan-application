"""Cloud credentials, OCR, quota and deadline behavior with all traffic intercepted."""
import base64
import datetime as dt
import json
import re
from urllib.parse import parse_qs
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from ai import cloud, errors, ocr, quota
from tests import golden
from .test_application_helpers import node

MODULE = "test_ai_cloud_ocr"


def without_signatures(output):
    """The token requests with each JWT's signature cut off. The key is generated per run, so the
    fixture keeps the header and claims; the signature is checked against the key instead."""
    def strip(body):
        return re.sub(r"(assertion=[^.&]+\.[^.&]+)\.[^&]*", r"\1.<signature>", body)
    return {**output, "sent": [{**item, "body": strip(item["body"])} for item in output["sent"]]}


@pytest.mark.parametrize("expiry", [3600, "3600"])
def test_google_jwt_bearer_and_expiry_match_node(monkeypatch, expiry):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    account = json.dumps({"type": "service_account", "client_email": "fixture@parity.test", "private_key": private, "project_id": "project", "token_uri": "http://127.0.0.1:1/token"})
    script = """
import {googleAccessToken} from './api/_lib/ai/cloud/google.js';let s='';for await(const c of process.stdin)s+=c;const account=JSON.parse(s),sent=[];let now=1765102333000;Date.now=()=>now;
globalThis.fetch=async(url,o)=>{sent.push({url,headers:o.headers,body:String(o.body)});return new Response(JSON.stringify({access_token:'fixture-token',expires_in:3600}),{status:200,headers:{'content-type':'application/json'}})};
const results=[await googleAccessToken(account),await googleAccessToken(account)];now+=3541000;results.push(await googleAccessToken(account));console.log(JSON.stringify({sent,results}));
"""
    script = script.replace("expires_in:3600", "expires_in:" + json.dumps(expiry))
    # The private key never reaches the fixture: it is recorded as a placeholder.
    found = golden.expectations(MODULE, f"google-jwt-expiry-{type(expiry).__name__}", account, lambda: node(script, account),
                                substitutions={"<private-key>": json.dumps(private)[1:-1]}, stored=without_signatures)
    for source, _, expected in found:
        class Cache:
            def __init__(self):
                self.values = {}
            def get(self, key):
                return self.values.get(key)
            def set(self, key, value, *, ex):
                assert key.startswith("los:cache:google-token:") and ex == 3600
                self.values[key] = value
        monkeypatch.setattr(cloud, "kv", Cache())
        clock = [1765102333000]
        monkeypatch.setattr(cloud, "now_ms", lambda: clock[0])
        sent = []
        def fetch(url, **kwargs):
            sent.append({"url": url, "headers": kwargs["headers"], "body": kwargs["data"].decode()})
            return httpx.Response(200, json={"access_token": "fixture-token", "expires_in": expiry})
        monkeypatch.setattr(cloud, "fetch", fetch)
        results = [cloud.google_access_token(account), cloud.google_access_token(account)]
        clock[0] += 3541000
        results.append(cloud.google_access_token(account))
        actual = {"sent": sent, "results": results}
        assert without_signatures(actual) == without_signatures(expected), source
        for item in sent:
            header, claims, signature = parse_qs(item["body"])["assertion"][0].split(".")
            key.public_key().verify(base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)), f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())


def test_http_deadline_cancels_the_request_and_closes_the_client(monkeypatch):
    import asyncio
    from ai import transport
    events = []
    class SlowClient:
        def __init__(self, **kwargs):
            assert kwargs["trust_env"] is False
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            events.append("closed")
        async def request(self, *args, **kwargs):
            try:
                await asyncio.sleep(10)
            finally:
                events.append("cancelled")
    monkeypatch.setattr(transport.httpx, "AsyncClient", SlowClient)
    with pytest.raises(TimeoutError):
        transport.fetch("https://fixture.invalid", timeout_ms=10)
    assert events == ["cancelled", "closed"]


@pytest.mark.parametrize("name", ["mistral-ocr", "azure-document-intelligence", "google-document-ai", "aws-textract"])
def test_ocr_requests_and_extracted_text_match_node(name, monkeypatch):
    factories = {"mistral-ocr": "createMistralOcr", "azure-document-intelligence": "createAzureDocumentIntelligenceOcr", "google-document-ai": "createGoogleDocumentAiOcr", "aws-textract": "createTextractOcr"}
    params = {"apiKey": "parity-key", "model": "fixture", "endpoint": "http://127.0.0.1:1/azure", "serviceAccount": "fixture-account", "project": "project", "location": "us", "processorId": "processor", "accessKeyId": "PARITYACCESS", "secretAccessKey": "parity-secret", "region": "us-east-1"}
    values = {"mistralApiKey": "parity-key", "mistralOcrModel": "fixture", "azureDocumentIntelligenceEndpoint": params["endpoint"], "azureDocumentIntelligenceApiKey": "parity-key", "azureDocumentIntelligenceModel": "fixture", "googleServiceAccount": "fixture-account", "googleProject": "project", "documentAiLocation": "us", "documentAiProcessorId": "processor", "awsAccessKeyId": "PARITYACCESS", "awsSecretAccessKey": "parity-secret", "awsRegion": "us-east-1"}
    response = {"pages": [{"markdown": "First page"}, {"markdown": "Second page"}]} if name == "mistral-ocr" else {"status": "succeeded", "analyzeResult": {"content": "Read 42"}} if name == "azure-document-intelligence" else {"document": {"text": "Read 42"}} if name == "google-document-ai" else {"Blocks": [{"BlockType": "LINE", "Text": "Line 42"}, {"BlockType": "WORD", "Text": "ignored"}]}
    script = r"""
import fs from 'node:fs';import {AiProviderError,isRetryableStatus} from './api/_lib/ai/errors.js';let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s),sent=[];
const source=fs.readFileSync('api/_lib/ai/ocr.js','utf8').replace(/^import .*$/gm,'').replace(/export const /g,'const ');
globalThis.setTimeout=(callback)=>{queueMicrotask(callback);return 1};
const answer=()=>new Response(JSON.stringify(x.response),{status:200,headers:{'content-type':'application/json','operation-location':'http://127.0.0.1:1/operation'}});
globalThis.fetch=async(url,o={})=>{sent.push({url,method:o.method||'GET',headers:o.headers,...(o.body?{body:String(o.body)}:{})});return answer()};
const aws=async o=>{sent.push(o);return answer()};
const factory=new Function('AiProviderError','isRetryableStatus','awsPost','googleAccessToken','parseServiceAccount',source+`;return ${x.factory};`)(AiProviderError,isRetryableStatus,aws,async()=>'fixture-token',()=>({project_id:'project'}));
const result=await factory(x.params).extractText({mimeType:'application/pdf',data:Buffer.from('PDF')},{timeoutMs:30000});console.log(JSON.stringify({sent,result}));
"""
    payload = {"factory": factories[name], "params": params, "response": response}
    found = golden.expectations(MODULE, f"ocr-{name}", payload, lambda: node(script, payload))
    sent = []
    def fetch(url, **kwargs):
        sent.append({"url": url, "method": kwargs.get("method", "GET"), "headers": kwargs["headers"], **({"body": kwargs["data"].decode()} if kwargs.get("data") else {})})
        return httpx.Response(200, json=response, headers={"operation-location": "http://127.0.0.1:1/operation"})
    def aws(**kwargs):
        aliases = {"access_key_id": "accessKeyId", "secret_access_key": "secretAccessKey", "timeout_ms": "timeoutMs"}
        sent.append({aliases.get(key, key): value for key, value in kwargs.items()})
        return httpx.Response(200, json=response)
    monkeypatch.setattr(ocr, "fetch", fetch)
    monkeypatch.setattr(ocr, "aws_post", aws)
    monkeypatch.setattr(ocr, "google_access_token", lambda *args, **kwargs: "fixture-token")
    monkeypatch.setattr(ocr.time, "sleep", lambda *args: None)
    result = ocr.Ocr(name, "fixture", values).extract_text({"mimeType": "application/pdf", "data": b"PDF"}, timeout_ms=30000)
    for source, _, expected in found:
        assert {"sent": sent, "result": result} == expected, source


def test_all_quota_layers_count_even_when_applicant_limit_refuses(monkeypatch):
    counts = {}
    def count(key, seconds):
        assert seconds == 86400
        counts[key] = counts.get(key, 0) + 1
        return counts[key]
    monkeypatch.setattr(quota, "count_attempt", count)
    monkeypatch.setenv("AI_DAILY_LIMIT_PER_APPLICANT", "2")
    monkeypatch.setenv("AI_DAILY_LIMIT_PER_IP", "4")
    monkeypatch.setenv("AI_DAILY_LIMIT_GLOBAL", "5")
    request = SimpleNamespace(META={"REMOTE_ADDR": "127.0.0.1"})
    assert [quota.consume_quota(email, request) for email in ("a@test", "a@test", "a@test", "b@test", "b@test")] == [True, True, False, True, False]
    assert counts["aiQuota:global"] == 5 and counts["aiQuota:a@test"] == 3


def test_ai_additive_snapshot_check_cannot_hide_wrong_codes_or_model_results(monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "parity"))
    from harness.additive_ai import checked
    old = [{"request": {"path": "/api/ai/prescreen"}, "status": 400, "headers": {}, "body": {"message": "loanType and loan are required."}}]
    new = [{"request": {"path": "/api/ai/prescreen"}, "status": 400, "headers": {"cache-control": "no-store"}, "body": {"message": "loanType and loan are required.", "code": "invalid_input"}}]
    assert checked(old, new) == old
    new[0]["body"]["code"] = "wrong_code"
    with pytest.raises(AssertionError):
        checked(old, new)
    old[0].update({"status": 200, "body": {"prescreen": {"score": 64}}})
    new[0].update({"status": 200, "body": {"prescreen": {"score": 65}}})
    assert checked(old, new) != old
