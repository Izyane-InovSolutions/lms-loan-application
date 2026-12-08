"""The four optional OCR engines (api/_lib/ai/ocr.js)."""
import time

from core.security._js import json_stringify
from staff.views.users import js_to_number
from applications.products import obj
from .cloud import aws_post, google_access_token, parse_service_account
from .errors import AiProviderError, is_retryable_status
from .providers import b64, data_url, uri
from .transport import fetch, response_json


def check(response, label):
    if not response.is_success:
        raise AiProviderError(f"{label} failed ({response.status_code}): {response.text[:500]}", status=response.status_code, retryable=is_retryable_status(response.status_code))


class Ocr:
    def __init__(self, name, label, values):
        self.name, self.label, self.values = name, label, values
    def accepts_mime_type(self, mime):
        return mime in ("application/pdf", "image/jpeg", "image/png", "image/tiff") if self.name == "aws-textract" else mime == "application/pdf" or mime.startswith("image/")
    def extract_text(self, file, *, timeout_ms):
        name, v = self.name, self.values
        headers = {"Content-Type": "application/json"}
        if name == "mistral-ocr":
            document = {"type": "document_url", "document_url": data_url(file)} if file["mimeType"] == "application/pdf" else {"type": "image_url", "image_url": data_url(file)}
            headers["Authorization"] = "Bearer " + v["mistralApiKey"]
            response = fetch("https://api.mistral.ai/v1/ocr", method="POST", headers=headers, data=json_stringify({"model": v["mistralOcrModel"], "document": document}).encode(), timeout_ms=timeout_ms)
            check(response, "Mistral OCR")
            return "\n\n".join(page.get("markdown") or "" for page in response_json(response).get("pages") or [])
        if name == "google-document-ai":
            project = v.get("googleProject") or parse_service_account(v["googleServiceAccount"]).get("project_id")
            location = v["documentAiLocation"]
            headers["Authorization"] = "Bearer " + google_access_token(v["googleServiceAccount"])
            url = f"https://{location}-documentai.googleapis.com/v1/projects/{uri(project)}/locations/{uri(location)}/processors/{uri(v['documentAiProcessorId'])}:process"
            response = fetch(url, method="POST", headers=headers, data=json_stringify({"rawDocument": {"content": b64(file), "mimeType": file["mimeType"]}}).encode(), timeout_ms=timeout_ms)
            check(response, "Google Document AI")
            return obj(response_json(response).get("document")).get("text") or ""
        if name == "aws-textract":
            response = aws_post(service="textract", region=v["awsRegion"], host=f"textract.{v['awsRegion']}.amazonaws.com", path="/", headers={"content-type": "application/x-amz-json-1.1", "x-amz-target": "Textract.DetectDocumentText"}, body=json_stringify({"Document": {"Bytes": b64(file)}}), access_key_id=v["awsAccessKeyId"], secret_access_key=v["awsSecretAccessKey"], timeout_ms=timeout_ms)
            check(response, "AWS Textract")
            return "\n".join(block.get("Text") or "" for block in response_json(response).get("Blocks") or [] if block.get("BlockType") == "LINE")
        if name == "azure-document-intelligence":
            deadline = time.monotonic() + timeout_ms / 1000
            auth = {"Ocp-Apim-Subscription-Key": v["azureDocumentIntelligenceApiKey"]}
            url = v["azureDocumentIntelligenceEndpoint"].rstrip("/") + f"/documentintelligence/documentModels/{uri(v['azureDocumentIntelligenceModel'])}:analyze?api-version=2024-11-30"
            response = fetch(url, method="POST", headers={**auth, "Content-Type": "application/json"}, data=json_stringify({"base64Source": b64(file)}).encode(), timeout_ms=timeout_ms)
            check(response, "Azure Document Intelligence")
            operation = response.headers.get("operation-location")
            if not operation:
                raise AiProviderError("Azure Document Intelligence did not return an operation to poll.")
            while True:
                delay = js_to_number(response.headers.get("retry-after")) * 1000
                time.sleep(max(0, min(delay or 1000, 2000)) / 1000)
                if time.monotonic() > deadline:
                    raise TimeoutError("The operation was aborted due to timeout")
                polled = fetch(operation, headers=auth, timeout_ms=max((deadline - time.monotonic()) * 1000, 1))
                check(polled, "Azure Document Intelligence")
                body = response_json(polled)
                if body.get("status") == "succeeded":
                    return obj(body.get("analyzeResult")).get("content") or ""
                if body.get("status") == "failed":
                    raise AiProviderError(f"Azure Document Intelligence could not read the file: {obj(body.get('error')).get('message') or 'no reason given'}")
        raise ValueError("Unknown OCR engine " + name)
