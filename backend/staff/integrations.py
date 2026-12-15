"""What Admin → System health reports about the outside services, without calling them:
api/_lib/lms/index.js describeLms (getLmsConfig), api/_lib/ai/index.js describeAi
(resolveSetup, src/domain/aiProviders.js), api/_lib/crb/index.js describeCrb (resolveCrb,
product109.js readConfig/missingConfig), api/_lib/sms.js getSms and api/_lib/blob.js
checkBlobStore. The modules that call these services own the clients; this is only their
read-only description, identical to Node's.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from django.conf import settings

from core.settings_store import get_setting, setting_default

log = logging.getLogger("los.health")


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


# ---------------------------------------------------------------------------
# LMS
# ---------------------------------------------------------------------------


def get_lms_config() -> dict | None:
    """Settings → LMS connection when switched on there, else the LMS_* environment, else None."""
    try:
        saved = get_setting("lmsConnection")
    except Exception:  # noqa: BLE001 - getSetting(...).catch(() => null)
        saved = None
    if isinstance(saved, dict) and saved.get("enabled") and saved.get("baseUrl"):
        return {**saved, "source": "settings"}
    provider = _env("LMS_PROVIDER") or ("frappe" if _env("LMS_BASE_URL") else "none")
    if provider == "none" or not _env("LMS_BASE_URL"):
        return None
    api_key = _env("LMS_API_KEY")
    return {
        **(setting_default("lmsConnection") or {}),
        "enabled": True,
        "source": "environment",
        "provider": provider,
        "baseUrl": _env("LMS_BASE_URL"),
        "authMethod": "token" if api_key else "password",
        "apiKey": api_key,
        "apiSecret": _env("LMS_API_SECRET"),
        "username": _env("LMS_USERNAME"),
        "password": os.environ.get("LMS_PASSWORD") or "",
    }


def lms_has_credentials(config: dict) -> bool:
    if config.get("authMethod") == "token":
        return bool(config.get("apiKey") and config.get("apiSecret"))
    return bool(config.get("username") and config.get("password"))


def describe_lms() -> dict:
    config = get_lms_config()
    if not config:
        return {"connected": False, "source": None}
    ready = lms_has_credentials(config)
    return {"connected": ready, "source": config["source"], "baseUrl": config.get("baseUrl"), "missingCredentials": not ready}


# ---------------------------------------------------------------------------
# AI (src/domain/aiProviders.js: the fields that decide readiness and the model names)
# ---------------------------------------------------------------------------

# connection id → [(field key, env var, default, required)]
AI_CONNECTIONS = {
    "gemini": [("geminiApiKey", "GEMINI_API_KEY", None, True), ("geminiModel", "GEMINI_MODEL", "gemini-3.8-flash", False)],
    "mistral": [
        ("mistralApiKey", "MISTRAL_API_KEY", None, True),
        ("mistralModel", "MISTRAL_MODEL", "mistral-small-latest", False),
        ("mistralOcrModel", "MISTRAL_OCR_MODEL", "mistral-ocr-latest", False),
    ],
    "anthropic": [("anthropicApiKey", "ANTHROPIC_API_KEY", None, True), ("anthropicModel", "ANTHROPIC_MODEL", "claude-opus-5-5", False)],
    "openai": [("openaiApiKey", "OPENAI_API_KEY", None, True), ("openaiModel", "OPENAI_MODEL", "gpt-5.6", False)],
    "azureOpenai": [
        ("azureOpenaiEndpoint", "AZURE_OPENAI_ENDPOINT", None, True),
        ("azureOpenaiApiKey", "AZURE_OPENAI_API_KEY", None, True),
        ("azureOpenaiDeployment", "AZURE_OPENAI_DEPLOYMENT", None, True),
    ],
    "googleCloud": [
        ("googleServiceAccount", "GOOGLE_SERVICE_ACCOUNT_JSON", None, True),
        ("googleProject", "GOOGLE_CLOUD_PROJECT", None, False),
        ("vertexLocation", "VERTEX_LOCATION", "global", False),
        ("vertexModel", "VERTEX_MODEL", "gemini-3.8-flash", False),
        ("documentAiLocation", "DOCUMENT_AI_LOCATION", "us", False),
        ("documentAiProcessorId", "DOCUMENT_AI_PROCESSOR_ID", None, False),
    ],
    "aws": [
        ("awsAccessKeyId", "AWS_ACCESS_KEY_ID", None, True),
        ("awsSecretAccessKey", "AWS_SECRET_ACCESS_KEY", None, True),
        ("awsRegion", "AWS_REGION", "us-east-1", False),
        ("bedrockModel", "BEDROCK_MODEL", None, False),
    ],
    "azureDocumentIntelligence": [
        ("azureDocumentIntelligenceEndpoint", "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT", None, True),
        ("azureDocumentIntelligenceApiKey", "AZURE_DOCUMENT_INTELLIGENCE_KEY", None, True),
        ("azureDocumentIntelligenceModel", "AZURE_DOCUMENT_INTELLIGENCE_MODEL", "prebuilt-read", False),
    ],
    "openaiCompatible": [
        ("openaiCompatibleBaseUrl", "AI_BASE_URL", None, True),
        ("openaiCompatibleModel", "AI_MODEL", None, True),
        ("openaiCompatibleApiKey", "AI_API_KEY", None, False),
    ],
}
AI_FIELDS = [field for fields in AI_CONNECTIONS.values() for field in fields]

# id → (label, connection, model field, extra required fields)
AI_MODEL_PROVIDERS = {
    "gemini": ("Gemini", "gemini", "geminiModel", ()),
    "mistral": ("Mistral", "mistral", "mistralModel", ()),
    "anthropic": ("Claude", "anthropic", "anthropicModel", ()),
    "openai": ("OpenAI", "openai", "openaiModel", ()),
    "azure-openai": ("Azure OpenAI", "azureOpenai", "azureOpenaiDeployment", ()),
    "vertex": ("Gemini on Vertex AI", "googleCloud", "vertexModel", ()),
    "bedrock": ("AWS Bedrock", "aws", "bedrockModel", ("bedrockModel",)),
    "openai-compatible": ("Self-hosted", "openaiCompatible", "openaiCompatibleModel", ()),
}


def _ai_setting() -> dict:
    try:
        value = get_setting("ai")
    except Exception as error:  # noqa: BLE001 - without the database the environment still describes a setup
        log.error("[ai] could not read the AI settings; using the environment %s", error)
        value = setting_default("ai")
    return value if isinstance(value, dict) else {}


def _ai_values(setting: dict) -> dict:
    values = {}
    for key, env, default, _required in AI_FIELDS:
        raw = setting.get(key) or _env(env) or default or ""
        values[key] = str(raw).strip()
    return values


def _ai_ready(provider_id: str, values: dict) -> bool:
    _label, connection, _model, extra = AI_MODEL_PROVIDERS[provider_id]
    needed = [key for key, _env_name, _default, required in AI_CONNECTIONS[connection] if required] + list(extra)
    return all(values.get(key) for key in needed)


def _ai_provider(provider_id, values):
    if provider_id not in AI_MODEL_PROVIDERS:
        if provider_id and provider_id != "off":
            log.error('[ai] unknown AI service "%s"', provider_id)
        return None
    if not _ai_ready(provider_id, values):
        return None
    label, _connection, model_field, _extra = AI_MODEL_PROVIDERS[provider_id]
    return {"name": provider_id, "label": label, "model": values.get(model_field)}


def ai_providers() -> list:
    """resolveSetup(...).providers: the chosen model, then the configured fallbacks."""
    setting = _ai_setting()
    if setting.get("enabled") is False:
        return []
    values = _ai_values(setting)
    choice = (_env("AI_PROVIDER") or "gemini") if setting.get("provider") == "environment" else setting.get("provider")
    primary = _ai_provider(choice, values)
    if not primary:
        return []
    fallbacks = []
    if setting.get("fallback") is not False:
        listed = setting.get("fallbacks") or []
        seen = []
        for provider_id in listed:
            if provider_id == choice or provider_id in seen:
                seen.append(provider_id)
                continue
            seen.append(provider_id)
            built = _ai_provider(provider_id, values)
            if built:
                fallbacks.append(built)
    return [primary, *fallbacks]


def describe_ai_health() -> dict:
    providers = ai_providers()
    if not providers:
        return {"ok": False, "kind": None}
    return {"ok": True, "kind": ", then ".join(f"{entry['label']} ({entry['model']})" for entry in providers)}


def describe_ai() -> dict:
    setting = _ai_setting()
    enabled = setting.get("enabled") is not False
    choice = ((_env("AI_PROVIDER") or "gemini") if setting.get("provider") == "environment" else setting.get("provider")) if enabled else "off"
    providers = ai_providers()
    values = _ai_values(setting)
    engines = {
        "mistral-ocr": ("Mistral OCR", "mistral", ()),
        "azure-document-intelligence": ("Azure Document Intelligence", "azureDocumentIntelligence", ()),
        "google-document-ai": ("Google Document AI", "googleCloud", ("documentAiProcessorId",)),
        "aws-textract": ("AWS Textract", "aws", ()),
    }
    ocr = None
    engine = engines.get(setting.get("ocr")) if enabled else None
    if engine:
        label, connection, extra = engine
        needed = [key for key, _name, _default, required in AI_CONNECTIONS[connection] if required] + list(extra)
        if all(values.get(key) for key in needed):
            ocr = {"name": setting["ocr"], "label": label, "mode": "always" if setting.get("ocrMode") == "always" else "when_needed"}
    return {"active": providers[0] if providers else None, "fallbacks": providers[1:], "ocr": ocr, "choice": choice,
            "environment": {"provider": _env("AI_PROVIDER") or "gemini", "set": [key for key, name, _default, _required in AI_FIELDS if _env(name)]}}


# ---------------------------------------------------------------------------
# Credit bureau
# ---------------------------------------------------------------------------

PRODUCT109_REQUIRED = [
    ("wsdlUrl", "CRB_WSDL_URL", "WSDL address"),
    ("transportUsername", "CRB_TRANSPORT_USERNAME", "transport username"),
    ("transportPassword", "CRB_TRANSPORT_PASSWORD", "transport password"),
    ("messageUsername", "CRB_MESSAGE_USERNAME", "message username"),
    ("messagePassword", "CRB_MESSAGE_PASSWORD", "message password"),
    ("code", "CRB_CODE", "subscriber code"),
    ("infinityCode", "CRB_INFINITY_CODE", "infinity code"),
]


def product109_env_config() -> dict:
    return {
        "wsdlUrl": _env("CRB_WSDL_URL"),
        "transportUsername": _env("CRB_TRANSPORT_USERNAME"),
        "transportPassword": os.environ.get("CRB_TRANSPORT_PASSWORD") or "",
        "messageUsername": _env("CRB_MESSAGE_USERNAME"),
        "messagePassword": os.environ.get("CRB_MESSAGE_PASSWORD") or "",
        "code": _env("CRB_CODE"),
        "infinityCode": _env("CRB_INFINITY_CODE"),
        "testIdentity": _env("CRB_TEST_IDENTITY"),
        "source": "environment",
    }


def product109_settings_config(setting: dict) -> dict:
    return {
        **{key: setting.get(key) or "" for key, _env_name, _label in PRODUCT109_REQUIRED},
        "testIdentity": setting.get("testIdentity") or "",
        "source": "settings",
    }


def missing_product109(config: dict) -> list:
    return [env if config.get("source") == "environment" else label for key, env, label in PRODUCT109_REQUIRED if not config.get(key)]


def resolve_crb(setting) -> dict:
    if not setting or setting.get("provider") == "environment":
        return {"source": "environment", "provider": _env("CRB_PROVIDER") or "none", "config": product109_env_config()}
    return {"source": "settings", "provider": setting.get("provider"), "config": product109_settings_config(setting)}


def describe_crb() -> dict:
    """The saved setup as it is now (forced reload); the environment if it can't be read."""
    try:
        setting = get_setting("crb")
    except Exception:  # noqa: BLE001 - refreshCrb(...).then(describeCrb, describeCrb)
        setting = None
    resolved = resolve_crb(setting if isinstance(setting, dict) else None)
    provider = resolved["provider"]
    if not provider or provider == "none":
        return {"ok": False, "kind": None, "missing": [], "source": resolved["source"]}
    if provider not in ("demo", "product109"):
        raise RuntimeError(
            f'Unknown CRB_PROVIDER "{provider}". Use "product109", "demo", "none", or add the bureau\'s adapter in api/_lib/crb.'
        )
    missing = missing_product109(resolved["config"]) if provider == "product109" else []
    test_identity = provider == "product109" and bool((resolved["config"].get("testIdentity") or "").strip())
    return {"ok": not missing, "kind": f"{provider} (bureau test identity)" if test_identity else provider, "missing": missing, "source": resolved["source"]}


# ---------------------------------------------------------------------------
# SMS and file storage
# ---------------------------------------------------------------------------


def sms_configured() -> bool:
    config = get_setting("sms")
    return bool(isinstance(config, dict) and config.get("provider") == "africastalking" and config.get("username") and config.get("apiKey"))


def check_blob_store() -> dict:
    """Locally, that the folder exists (or can be made) and is writable."""
    if getattr(settings, "LOS_BLOB_BACKEND", "local") == "s3":
        return {"ok": bool(settings.STORAGES["los_blobs"].get("OPTIONS", {}).get("bucket_name")), "kind": "S3 (private)"}
    folder = Path(getattr(settings, "LOCAL_BLOB_DIR"))
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if not os.access(folder, os.W_OK):
            raise PermissionError("EACCES")
        return {"ok": True, "kind": "local folder"}
    except OSError as error:
        code = {13: "EACCES", 2: "ENOENT", 30: "EROFS", 1: "EPERM"}.get(getattr(error, "errno", None) or 0) or str(error)
        return {"ok": False, "kind": f"local folder, not writable ({code})"}
