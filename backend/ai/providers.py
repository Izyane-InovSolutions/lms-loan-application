"""Provider request/response adapters matching api/_lib/ai/providers/*.js."""
import base64
import re
from urllib.parse import quote

from core.security._js import js_string, js_truthy, json_stringify
from applications.products import obj
from .cloud import aws_post, google_access_token, parse_service_account
from .errors import AiProviderError, AiUnsupportedInputError, is_retryable_status
from .transport import fetch, parse_json, response_json

IMAGE_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp")
IMAGE_FORMATS = dict(zip(IMAGE_TYPES, ("jpeg", "png", "gif", "webp")))


def b64(file):
    return base64.b64encode(file["data"]).decode()


def data_url(file):
    return f"data:{file['mimeType']};base64,{b64(file)}"


def uri(value):
    return quote(js_string(value), safe="~!*'()-._")


class Provider:
    def __init__(self, name, model, values, label=None):
        self.name, self.model, self.values, self.label = name, model, values, label or name

    def accepts_mime_type(self, mime):
        if self.name in ("anthropic", "bedrock"):
            return mime == "application/pdf" or mime in IMAGE_TYPES
        return mime.startswith("image/") or mime == "application/pdf" and self.name != "openai-compatible"

    def generate_json(self, *, system, text, schema, files=None, schema_name=None, timeout_ms=85000):
        files, v, name = files or [], self.values, self.name
        headers = {"Content-Type": "application/json"}
        if name in ("openai-compatible", "openai", "azure-openai", "mistral"):
            if name != "mistral":
                unsupported = next((file for file in files if not self.accepts_mime_type(file["mimeType"])), None)
                if unsupported:
                    raise AiUnsupportedInputError(f"{self.model} cannot read {unsupported['mimeType']} files.")
            content = [{"type": "text", "text": text}]
            for file in files:
                if name == "mistral":
                    content.append({"type": "document_url", "document_url": data_url(file)} if file["mimeType"] == "application/pdf" else {"type": "image_url", "image_url": data_url(file)})
                else:
                    content.append({"type": "file", "file": {"filename": "document.pdf", "file_data": data_url(file)}} if file["mimeType"] == "application/pdf" else {"type": "image_url", "image_url": {"url": data_url(file)}})
            body = {"model": self.model, **({"temperature": 0} if name in ("mistral", "openai-compatible") else {}), "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}], "response_format": {"type": "json_schema", "json_schema": {"name": schema_name, "schema": schema, "strict": True}}}
            if name == "openai-compatible":
                url = v["openaiCompatibleBaseUrl"].rstrip("/") + "/chat/completions"
                if v.get("openaiCompatibleApiKey"):
                    headers["Authorization"] = "Bearer " + v["openaiCompatibleApiKey"]
            elif name == "azure-openai":
                url = v["azureOpenaiEndpoint"].rstrip("/") + "/openai/v1/chat/completions"
                headers["api-key"] = v["azureOpenaiApiKey"]
            else:
                url = "https://api.mistral.ai/v1/chat/completions" if name == "mistral" else "https://api.openai.com/v1/chat/completions"
                headers["Authorization"] = "Bearer " + v["mistralApiKey" if name == "mistral" else "openaiApiKey"]
                if name == "mistral":
                    headers["Accept"] = "application/json"
        elif name in ("gemini", "vertex"):
            body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"inlineData": {"mimeType": file["mimeType"], "data": b64(file)}} for file in files] + [{"text": text}]}], "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema, **({"thinkingConfig": {"thinkingLevel": "low"}} if not re.match(r"^gemini-[12]\.", self.model) else {})}}
            if name == "gemini":
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{uri(self.model)}:generateContent"
                headers["x-goog-api-key"] = v["geminiApiKey"]
            else:
                project = v.get("googleProject") or parse_service_account(v["googleServiceAccount"]).get("project_id")
                location = v["vertexLocation"]
                host = "aiplatform.googleapis.com" if location == "global" else f"{location}-aiplatform.googleapis.com"
                headers["Authorization"] = "Bearer " + google_access_token(v["googleServiceAccount"])
                url = f"https://{host}/v1/projects/{uri(project)}/locations/{uri(location)}/publishers/google/models/{uri(self.model)}:generateContent"
        elif name == "anthropic":
            content = [{"type": "document" if file["mimeType"] == "application/pdf" else "image", "source": {"type": "base64", "media_type": file["mimeType"], "data": b64(file)}} for file in files] + [{"type": "text", "text": text}]
            body = {"model": self.model, "max_tokens": 16000, "system": system, "messages": [{"role": "user", "content": content}], "output_config": {"format": {"type": "json_schema", "schema": schema}, **({"effort": "medium"} if re.match(r"^claude-(fable|mythos|opus-5|sonnet-5|opus-4-[678]|sonnet-4-6)", self.model) else {})}}
            if re.fullmatch(r"claude-(fable-5-1|opus-5-5|opus-5|sonnet-5-5)", self.model):
                body["fallbacks"] = "default"
                headers["anthropic-beta"] = "server-side-fallback-2026-07-01"
            headers.update({"x-api-key": v["anthropicApiKey"], "anthropic-version": "2023-06-01"})
            url = "https://api.anthropic.com/v1/messages" + ("?beta=true" if "anthropic-beta" in headers else "")
        elif name == "bedrock":
            content = [{"document": {"format": "pdf", "name": "uploaded document", "source": {"bytes": b64(file)}}} if file["mimeType"] == "application/pdf" else {"image": {"format": IMAGE_FORMATS.get(file["mimeType"]), "source": {"bytes": b64(file)}}} for file in files]
            content.append({"text": text + "\n\nGive your answer by calling the record_result tool."})
            body = {"system": [{"text": system}], "messages": [{"role": "user", "content": content}], "toolConfig": {"tools": [{"toolSpec": {"name": "record_result", "description": "Records the result of the check.", "inputSchema": {"json": schema}}}], "toolChoice": {"auto": {}}}, "inferenceConfig": {"maxTokens": 8000}}
        else:
            raise ValueError("Unknown model provider " + name)
        if name == "bedrock":
            response = aws_post(service="bedrock", region=v["awsRegion"], host=f"bedrock-runtime.{v['awsRegion']}.amazonaws.com", path=f"/model/{self.model}/converse", headers={"content-type": "application/json", "accept": "application/json"}, body=json_stringify(body), access_key_id=v["awsAccessKeyId"], secret_access_key=v["awsSecretAccessKey"], timeout_ms=timeout_ms)
        else:
            response = fetch(url, method="POST", headers=headers, data=json_stringify(body).encode(), timeout_ms=timeout_ms)
        if not response.is_success:
            label = {"gemini": "Gemini", "vertex": "Vertex AI", "mistral": "Mistral", "anthropic": "Claude", "bedrock": "Bedrock"}.get(name, self.model)
            detail = response.text[:500]
            if name == "anthropic":
                try:
                    error = response_json(response)
                    message = error.get("message") or json_stringify(error) if isinstance(error, dict) else json_stringify(error)
                    detail = f"{response.status_code} {message}" if message else f"{response.status_code} status code (no body)"
                except ValueError:
                    detail = f"{response.status_code} {response.text}" if response.text else f"{response.status_code} status code (no body)"
                detail = detail[:500]
            raise AiProviderError(f"{label} request failed ({response.status_code}): {detail}", status=response.status_code, retryable=is_retryable_status(response.status_code))
        result = response_json(response)
        if name in ("gemini", "vertex"):
            candidates = obj(result).get("candidates") or []
            candidate = obj(candidates[0]) if candidates else {}
            output = "".join("" if part.get("thought") else part.get("text") or "" for part in obj(candidate.get("content")).get("parts") or [])
            if not output:
                reason = candidate.get("finishReason") or obj(obj(result).get("promptFeedback")).get("blockReason") or "unknown"
                raise AiProviderError(f"{'Gemini' if name == 'gemini' else 'Vertex AI'} returned no content (reason: {reason}).")
        elif name == "anthropic":
            stop = obj(result).get("stop_reason", "undefined")
            if stop == "refusal":
                raise AiProviderError(f"Claude declined to check this file ({obj(obj(result).get('stop_details')).get('category') or 'no category given'}).")
            if stop == "max_tokens":
                raise AiProviderError("Claude ran out of output space before finishing the check.")
            output = "".join(block.get("text") or "" for block in result["content"] if block.get("type") == "text")
            if not output:
                raise AiProviderError(f"Claude returned no content (stop_reason: {stop}).")
        elif name == "bedrock":
            blocks = obj(obj(obj(result).get("output")).get("message")).get("content") or []
            tool = next((block for block in blocks if obj(block.get("toolUse")).get("name") == "record_result"), None)
            if tool:
                return tool["toolUse"].get("input")
            output = "".join(block.get("text") or "" for block in blocks).strip()
            if not output:
                raise AiProviderError(f"Bedrock returned no content (stopReason: {obj(result).get('stopReason', 'undefined')}).")
            output = re.sub(r"^```(?:json)?\s*|\s*```$", "", output)
        else:
            choices = obj(result).get("choices") or []
            choice = obj(choices[0]) if choices else {}
            message = obj(choice.get("message"))
            if name != "mistral" and js_truthy(message.get("refusal")):
                raise AiProviderError(f"{self.model} declined: {js_string(message['refusal'])[:200]}")
            output = message.get("content")
            if name == "mistral" and isinstance(output, list):
                output = "".join(chunk.get("text") or "" if chunk.get("type") == "text" else "" for chunk in output)
            if not js_truthy(output):
                raise AiProviderError(f"{'Mistral' if name == 'mistral' else self.model} returned no content (finish_reason: {choice.get('finish_reason', 'undefined')}).")
        return parse_json(output)
