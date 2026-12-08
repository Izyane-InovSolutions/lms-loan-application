"""Document-kind settings (api/_lib/templates.js validateDocumentKinds)."""
import re
import unicodedata

from core.security._js import js_string, js_truthy
from core.settings_store import get_setting
from staff.inputs import text
from staff.roles import js_length
from workflow.definition import TEMPLATE_LABELS, array, obj, unique
from workflow.versions import get_draft_workflow, get_published_workflow


def validate_kinds(value):
    stored = get_setting("documents").get("kinds", [])
    keys = set(TEMPLATE_LABELS)
    labels = {label.lower() for label in TEMPLATE_LABELS.values()}
    kinds = []
    for raw in array(value.get("kinds"))[:30]:
        entry = obj(raw)
        label = re.sub(r"\s+", " ", text(entry.get("label"), 80))
        if js_length(label) < 2:
            raise ValueError("Give each document a name of at least two characters.")
        if label.lower() in labels:
            raise ValueError(f"There is already a document called “{label}”.")
        labels.add(label.lower())
        key = entry.get("key")
        if not any(kind.get("key") == key for kind in stored):
            key = re.sub(r"[^a-z0-9]+", "_", unicodedata.normalize("NFKD", js_string(key if js_truthy(key) else label).lower())).strip("_")[:40]
        if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", key):
            key = ("document_" + js_string(key))[:40]
        base, n = key, 2
        while key in keys:
            key, n = f"{base[:36]}_{n}", n + 1
        keys.add(key)
        signed = js_truthy(entry.get("requiresSignature"))
        kinds.append({"key": key, "label": label, "description": text(entry.get("description"), 200), "requiresSignature": signed, "acceptsOffer": signed and js_truthy(entry.get("acceptsOffer")), "retired": js_truthy(entry.get("retired"))})
    if sum(kind["acceptsOffer"] for kind in kinds) > 1:
        raise ValueError("Only one document can accept the offer when signed.")
    for old in stored:
        if not any(kind["key"] == old["key"] for kind in kinds):
            raise ValueError(f"“{old['label']}” can’t be deleted once added. Retire it instead.")
    for kind in kinds:
        old = next((entry for entry in stored if entry.get("key") == kind["key"]), {})
        if not kind["retired"] or old.get("retired"):
            continue
        published, draft = get_published_workflow(), get_draft_workflow()
        states = [*(published or {}).get("definition", {}).get("states", []), *(draft or {}).get("definition", {}).get("states", [])]
        named = unique([state.get("label") for state in states if any(entry.get("kind") == kind["key"] for entry in state.get("documents", []))])
        if named:
            names = ", ".join(f"“{name}”" for name in named)
            raise ValueError(f"“{kind['label']}” is sent at {names} in the workflow. Take it off there before retiring it.")
    return {"kinds": kinds}
