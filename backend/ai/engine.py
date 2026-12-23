"""Live service selection, retry/fallback budgets and OCR (api/_lib/ai/index.js)."""
import copy
import functools
import json
import logging
import os
from pathlib import Path
import time

from core.security._js import js_string, js_trim, js_truthy
from core.settings_store import get_setting, setting_default
from staff.views.users import js_to_number
from .errors import AiProviderError, AiUnavailableError, AiUnsupportedInputError, classify_failure
from .ocr import Ocr
from .providers import Provider

log = logging.getLogger(__name__)


@functools.lru_cache(maxsize=1)
def vocabulary():
    return json.loads((Path(__file__).resolve().parents[1] / "configuration/ai-vocabulary.json").read_text(encoding="utf-8"))


def read_setting():
    try:
        return get_setting("ai")
    except Exception:
        log.exception("[ai] could not read the AI settings; using the environment")
        return setting_default("ai")


def resolve_values(setting, overrides=None):
    overrides = overrides or {}
    return {field["key"]: js_trim(js_string(overrides.get(field["key"]) or setting.get(field["key"]) or os.environ.get(field.get("env", ""), "").strip() or field.get("default") or "")) for connection in vocabulary()["connections"] for field in connection["fields"]}


def build(catalog, id, values):
    service = next((entry for entry in vocabulary()[catalog] if entry["id"] == id), None)
    if not service:
        return None
    connection = next(entry for entry in vocabulary()["connections"] if entry["id"] == service["connection"])
    required = [field["key"] for field in connection["fields"] if field.get("required")] + service.get("requires", [])
    if not all(js_truthy(values.get(key)) for key in required):
        return None
    return Provider(id, values[service["modelField"]], values, service["label"]) if catalog == "providers" else Ocr(id, service["label"], values)


def resolve_setup(setting):
    values = resolve_values(setting)
    if setting.get("enabled") is False:
        return {"choice": "off", "providers": [], "ocr": None, "ocrMode": "when_needed"}
    choice = os.environ.get("AI_PROVIDER", "").strip() or "gemini" if setting.get("provider") == "environment" else setting.get("provider")
    primary = build("providers", choice, values)
    fallbacks, seen = [], set()
    if primary and setting.get("fallback") is not False:
        for id in setting.get("fallbacks") or []:
            if id != choice and id not in seen:
                provider = build("providers", id, values)
                if provider:
                    fallbacks.append(provider)
            seen.add(id)
    return {"choice": choice, "providers": [primary, *fallbacks] if primary else [], "ocr": build("ocr", setting["ocr"], values) if setting.get("ocr") and setting["ocr"] != "off" else None, "ocrMode": "always" if setting.get("ocrMode") == "always" else "when_needed"}


def get_providers():
    return resolve_setup(read_setting())["providers"]


def get_provider():
    providers = get_providers()
    return providers[0] if providers else None


def insights_enabled():
    setting = read_setting()
    return setting.get("enabled") is not False and setting.get("insights") is not False


def can_read_mime_type(mime):
    setup = resolve_setup(read_setting())
    return any(provider.accepts_mime_type(mime) for provider in setup["providers"]) or bool(setup["providers"] and setup["ocr"] and setup["ocr"].accepts_mime_type(mime))


def with_ocr_text(request, ocr, text, *, keep_files):
    reading = f"Text read from the file by OCR ({ocr.label}), as a second reading; it may contain recognition errors:" if keep_files else f"The file itself could not be sent to you. This is its text as read by OCR ({ocr.label}); it may contain recognition errors, and you cannot see the layout or photos, so judge legibility and authenticity from the text alone:"
    return {**request, "files": request["files"] if keep_files else [], "text": request["text"] + f"\n\n{reading}\n<ocr_text>\n{text}\n</ocr_text>"}


def run_ocr(ocr, files, timeout_ms):
    texts = []
    for file in files:
        if not ocr.accepts_mime_type(file["mimeType"]):
            continue
        try:
            texts.append(ocr.extract_text(file, timeout_ms=timeout_ms))
        except Exception:
            log.warning("[ai] %s could not read a %s file", ocr.name, file["mimeType"])
    text = "\n\n".join(texts).strip()
    return text[:100000] + "\n[OCR text cut off here]" if len(text) > 100000 else text or None


def call_provider(provider, request, *, deadline, reserve_ms, retry_delays):
    attempt = 0
    while True:
        try:
            result = provider.generate_json(**request, timeout_ms=max((deadline - time.monotonic()) * 1000 - reserve_ms, 1))
            return {"result": result, "provider": provider.name, "model": provider.model}
        except Exception as error:
            if not isinstance(error, AiProviderError) or not error.retryable or attempt >= len(retry_delays):
                raise
            delay = retry_delays[attempt]
            if (deadline - time.monotonic()) * 1000 - reserve_ms - delay < 15000:
                raise
            time.sleep(delay / 1000)
            attempt += 1


def generate_json(*, system, text, schema, schema_name, files=None, timeout_ms=None):
    setup = resolve_setup(read_setting())
    providers, ocr, mode = setup["providers"], setup["ocr"], setup["ocrMode"]
    if not providers:
        raise AiUnavailableError()
    if timeout_ms is None:
        configured = js_to_number(os.environ.get("AI_TIMEOUT_SECONDS", ""))
        timeout_ms = (configured if js_truthy(configured) else 85) * 1000
    deadline = time.monotonic() + timeout_ms / 1000
    files = files or []
    request = {"system": system, "text": text, "files": files, "schema": schema, "schema_name": schema_name}
    def reads_all(provider):
        return all(provider.accepts_mime_type(file["mimeType"]) for file in files)
    ocr_text = None
    if files and ocr and (mode == "always" or not all(reads_all(provider) for provider in providers)):
        ocr_text = run_ocr(ocr, files, max(min(30000, (deadline - time.monotonic()) * 1000 - 40000), 5000))
    attempts = []
    for provider in providers:
        if reads_all(provider):
            attempts.append((provider, with_ocr_text(request, ocr, ocr_text, keep_files=True) if ocr_text and mode == "always" else request))
        elif ocr_text:
            attempts.append((provider, with_ocr_text(request, ocr, ocr_text, keep_files=False)))
    if not attempts:
        unreadable = next(file for file in files if not providers[0].accepts_mime_type(file["mimeType"]))
        raise AiUnsupportedInputError(f"{providers[0].model} cannot read {unreadable['mimeType']} files" + (f", and {ocr.label} found no text in it" if ocr else "") + ".")
    for index, (provider, attempted) in enumerate(attempts):
        last = index == len(attempts) - 1
        try:
            answer = call_provider(provider, attempted, deadline=deadline, reserve_ms=0 if last else 40000, retry_delays=[1500, 4000] if last else [])
            return {**answer, "ocr": ocr.name if ocr_text and attempted is not request else None}
        except Exception as error:
            if last or classify_failure(error)["code"] not in ("provider_unavailable", "timeout"):
                raise
            log.warning("[ai] %s unavailable, trying %s", provider.name, attempts[index + 1][0].name)


def sample_pdf():
    stream = "BT /F1 24 Tf 30 60 Td (Connection test 42) Tj ET"
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>", "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 320 140] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>", f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    pdf, offsets = "%PDF-1.4\n", []
    for index, value in enumerate(objects):
        offsets.append(len(pdf))
        pdf += f"{index + 1} 0 obj\n{value}\nendobj\n"
    position = len(pdf)
    pdf += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    return (pdf + f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{position}\n%%EOF\n").encode("latin-1")


def test_service(id, form_values=None):
    import re
    form_values = form_values or {}
    setting = read_setting()
    saved, values = resolve_values(setting), resolve_values(setting, form_values)
    for connection in vocabulary()["connections"]:
        moved = any(field.get("kind") == "url" and values[field["key"]] != saved[field["key"]] for field in connection["fields"])
        if moved:
            for field in connection["fields"]:
                if field.get("secret"):
                    values[field["key"]] = js_trim(js_string(form_values.get(field["key"]) or ""))
    model_service = next((entry for entry in vocabulary()["providers"] if entry["id"] == id), None)
    ocr_service = next((entry for entry in vocabulary()["ocr"] if entry["id"] == id), None)
    if not model_service and not ocr_service:
        return {"ok": False, "message": "Unknown service."}
    start = time.monotonic()
    def failed(error):
        return "No answer within 30 s." if classify_failure(error)["code"] == "timeout" else js_string(str(error))[:400]
    if model_service:
        provider = build("providers", id, values)
        if provider is None:
            return {"ok": False, "message": f"Fill in the {model_service['label']} connection first."}
        try:
            provider.generate_json(system="You answer connection checks.", text="Reply with ok set to true.", schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}, schema_name="connection_check", timeout_ms=30000)
            return {"ok": True, "message": f"{provider.model} answered in {int((time.monotonic() - start) * 1000)} ms."}
        except Exception as error:
            return {"ok": False, "message": f"{provider.model}: {failed(error)}"}
    ocr = build("ocr", id, values)
    if ocr is None:
        return {"ok": False, "message": f"Fill in the {ocr_service['label']} connection first."}
    try:
        text = re.sub(r"\s+", " ", ocr.extract_text({"mimeType": "application/pdf", "data": sample_pdf()}, timeout_ms=30000)).strip()
        return {"ok": True, "message": f"Read “{text[:60]}” from a test page in {int((time.monotonic() - start) * 1000)} ms."} if "42" in text else {"ok": False, "message": f"Connected, but the test page came back as “{text[:60] or 'nothing'}”."}
    except Exception as error:
        return {"ok": False, "message": failed(error)}


def checkDocs():
    setting = read_setting()
    if setting.get("enabled") is False:
        return {"ok": True, "message": "AI is disabled."}
    providers = get_providers()
    if not providers:
        return {"ok": False, "message": "No AI provider is configured."}
    messages = []
    for provider in providers:
        try:
            test_service(provider.id)
            messages.append(f"{provider.model} is connected.")
        except Exception as error:
            messages.append(f"{provider.model} failed: {js_string(str(error))[:400]}")
    return {"ok": all("is connected" in message for message in messages), "message": "\n".join(messages)}



def checkOcr():
    settings = read_settings()
    if settings.get("enabled") is False:
        return {"ok": True, "message": "AI is disabled."}
    