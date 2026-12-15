"""Provider wire requests and model failures compared with Node's real adapters."""
import base64
import copy
import json

import httpx
import pytest

from ai import providers, errors, engine
from tests import golden

MODULE = "test_ai_providers"

VALUES = {"geminiApiKey": "parity-key", "geminiModel": "gemini-3-fixture", "mistralApiKey": "parity-key", "mistralModel": "fixture", "anthropicApiKey": "parity-key", "anthropicModel": "claude-opus-5-5", "openaiApiKey": "parity-key", "openaiModel": "fixture", "azureOpenaiEndpoint": "https://azure.example.test/", "azureOpenaiApiKey": "parity-key", "azureOpenaiDeployment": "fixture", "openaiCompatibleBaseUrl": "http://127.0.0.1:1/v1/", "openaiCompatibleApiKey": "parity-key", "openaiCompatibleModel": "fixture"}
FACTORIES = {"gemini": "createGeminiProvider", "mistral": "createMistralProvider", "anthropic": "createAnthropicProvider", "openai": "createOpenAiProvider", "azure-openai": "createAzureOpenAiProvider", "openai-compatible": "createOpenAiCompatibleProvider"}
PARAMETERS = {"gemini": {"apiKey": "parity-key", "model": "gemini-3-fixture"}, "mistral": {"apiKey": "parity-key", "model": "fixture"}, "anthropic": {"apiKey": "parity-key", "model": "claude-opus-5-5"}, "openai": {"apiKey": "parity-key", "model": "fixture"}, "azure-openai": {"endpoint": VALUES["azureOpenaiEndpoint"], "apiKey": "parity-key", "deployment": "fixture"}, "openai-compatible": {"baseUrl": VALUES["openaiCompatibleBaseUrl"], "apiKey": "parity-key", "model": "fixture"}}


def response_for(name, output='{"answer":42}'):
    return {"candidates": [{"content": {"parts": [{"thought": True, "text": "ignore reasoning"}, {"text": output}]}}]} if name == "gemini" else {"stop_reason": "end_turn", "content": [{"type": "text", "text": output}]} if name == "anthropic" else {"choices": [{"finish_reason": "stop", "message": {"content": output}}]}




@pytest.mark.parametrize("name", FACTORIES)
def test_model_provider_requests_and_responses_match_node(name, monkeypatch):
    files = [{"mimeType": "image/png", "data": base64.b64encode(b"photo").decode()}]
    if name != "openai-compatible":
        files.append({"mimeType": "application/pdf", "data": base64.b64encode(b"PDF").decode()})
    request = {"system": "Check this document", "text": "Read the fields.", "files": files, "schema": {"type": "object", "properties": {"answer": {"type": "integer"}}, "required": ["answer"], "additionalProperties": False}, "schemaName": "fixture", "timeoutMs": 30000}
    sample = {"factory": FACTORIES[name], "params": PARAMETERS[name], "request": request, "response": response_for(name)}
    found = golden.expectations(MODULE, f"request-{name}", [sample], None)
    sent = []
    def fetch(url, **kwargs):
        sent.append({"url": url, "headers": {key.lower(): value for key, value in kwargs["headers"].items()}, "body": json.loads(kwargs["data"])})
        return httpx.Response(200, json=sample["response"])
    monkeypatch.setattr(providers, "fetch", fetch)
    provider = providers.Provider(name, PARAMETERS[name].get("model") or PARAMETERS[name].get("deployment"), VALUES)
    result = provider.generate_json(system=request["system"], text=request["text"], files=[{**file, "data": base64.b64decode(file["data"])} for file in files], schema=request["schema"], schema_name="fixture", timeout_ms=30000)
    for source, _, [expected] in found:
        if name == "anthropic":
            # SDK telemetry and runtime headers carry no business behavior. Compare every
            # input, API version, beta selection and credential header the adapter controls.
            expected["sent"][0]["headers"] = {key: value for key, value in expected["sent"][0]["headers"].items() if key in sent[0]["headers"]}
        assert {"sent": sent, "result": result} == expected, source


@pytest.mark.parametrize("name", FACTORIES)
@pytest.mark.parametrize("status", [400, 429, 503])
def test_model_provider_failures_match_node(name, status, monkeypatch):
    request = {"system": "Check", "text": "Test", "files": [], "schema": {"type": "object"}, "schemaName": "fixture", "timeoutMs": 30000}
    response = {"error": {"type": "test_failure", "message": "Fixture provider failed."}}
    samples = [{"factory": FACTORIES[name], "params": PARAMETERS[name], "request": request, "response": response, "status": status}]
    found = golden.expectations(MODULE, f"failure-{name}-{status}", samples, None)
    monkeypatch.setattr(providers, "fetch", lambda *args, **kwargs: httpx.Response(status, content=json.dumps(response, separators=(",", ":")).encode(), headers={"content-type": "application/json"}))
    provider = providers.Provider(name, PARAMETERS[name].get("model") or PARAMETERS[name].get("deployment"), VALUES)
    with pytest.raises(errors.AiProviderError) as caught:
        provider.generate_json(system="Check", text="Test", files=[], schema=request["schema"], schema_name="fixture", timeout_ms=30000)
    for source, _, [expected] in found:
        assert {"error": str(caught.value), "status": caught.value.status, "retryable": caught.value.retryable} == {key: expected[key] for key in ("error", "status", "retryable")}, source


def test_live_setup_never_uses_fallback_for_an_unconfigured_primary_and_filters_duplicates(monkeypatch):
    setting = {"enabled": True, "provider": "openai-compatible", "fallback": True, "fallbacks": ["gemini", "gemini", "openai-compatible"], **VALUES}
    setup = engine.resolve_setup(setting)
    assert [provider.name for provider in setup["providers"]] == ["openai-compatible", "gemini"]
    setting["openaiCompatibleBaseUrl"] = ""
    assert engine.resolve_setup(setting)["providers"] == []


def test_retry_and_fallback_deadline_and_timeout_classification(monkeypatch):
    class Provider:
        name, model = "fixture", "fixture"
        calls = 0
        def generate_json(self, **request):
            self.calls += 1
            if self.calls < 3:
                raise errors.AiProviderError("busy", status=503, retryable=True)
            return {"ok": True}
    provider = Provider()
    clock = [0.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(engine.time, "sleep", lambda duration: clock.__setitem__(0, clock[0] + duration))
    assert engine.call_provider(provider, {}, deadline=85, reserve_ms=0, retry_delays=[1500, 4000])["result"] == {"ok": True}
    assert provider.calls == 3 and clock[0] == 5.5
    provider.calls = 0
    with pytest.raises(errors.AiProviderError):
        engine.call_provider(provider, {}, deadline=15, reserve_ms=0, retry_delays=[1500, 4000])
    assert provider.calls == 1
    assert errors.classify_failure(TimeoutError()) == {"status": 504, "code": "timeout", "message": "The automatic check timed out."}


@pytest.mark.parametrize("name", ["vertex", "bedrock"])
def test_cloud_provider_wire_shapes_match_node(name, monkeypatch):
    values = {"googleProject": "project", "googleServiceAccount": "fixture-account", "vertexLocation": "global", "awsRegion": "us-east-1", "awsAccessKeyId": "PARITYACCESS", "awsSecretAccessKey": "parity-secret"}
    params = {"serviceAccount": "fixture-account", "project": "project", "location": "global", "model": "gemini-3-fixture"} if name == "vertex" else {"accessKeyId": "PARITYACCESS", "secretAccessKey": "parity-secret", "region": "us-east-1", "model": "vendor.model:1"}
    request = {"system": "Check document", "text": "Read fields", "files": [{"mimeType": "application/pdf", "data": "UERG"}], "schema": {"type": "object", "properties": {"answer": {"type": "integer"}}}, "schemaName": "fixture", "timeoutMs": 30000}
    response = response_for("gemini") if name == "vertex" else {"output": {"message": {"content": [{"toolUse": {"name": "record_result", "input": {"answer": 42}}}]}}, "stopReason": "tool_use"}
    payload = {"name": name, "params": params, "request": request, "response": response}
    found = golden.expectations(MODULE, f"cloud-{name}", payload, None)
    sent = []
    def fetch(url, **kwargs):
        sent.append({"url": url, "headers": kwargs["headers"], "body": kwargs["data"].decode()})
        return httpx.Response(200, json=response)
    def aws_post(**kwargs):
        aliases = {"access_key_id": "accessKeyId", "secret_access_key": "secretAccessKey", "timeout_ms": "timeoutMs"}
        sent.append({aliases.get(key, key): value for key, value in kwargs.items()})
        return httpx.Response(200, json=response)
    monkeypatch.setattr(providers, "fetch", fetch)
    monkeypatch.setattr(providers, "aws_post", aws_post)
    monkeypatch.setattr(providers, "google_access_token", lambda *args, **kwargs: "fixture-token")
    provider = providers.Provider(name, params["model"], values)
    result = provider.generate_json(system=request["system"], text=request["text"], files=[{"mimeType": "application/pdf", "data": b"PDF"}], schema=request["schema"], schema_name="fixture", timeout_ms=30000)
    for source, _, expected in found:
        assert {"sent": sent, "result": result} == expected, source
