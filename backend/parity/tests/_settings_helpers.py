"""Shared pieces for the settings-admin tests (settings, branding, legal, templates,
workflow config, data wipe, demo).

Two things about the Node process the database reset can't undo, handled here:

- **Settings cached in memory** (two-factor roles, the credit bureau setup, the KYC token;
  up to 30 s). A test that changes `security`, `crb` or `kyc` puts them back through the API
  at the end: `keep_settings("crb")`.
- **Workflow versions cached by number** (api/_lib/workflowVersions.js `byVersion`, kept for
  the life of the process). If two tests each publish a version 2 with different contents,
  the second one is answered with the first one's. So a test that publishes a workflow first
  moves the baseline's version 1 to a number of its own (`own_workflow_versions`), the same
  number on every run, so every version it publishes is unique to it. Version numbers are
  masked in the snapshots anyway (harness/normalise.py).
"""

import re
import struct
import zlib

import pytest

from harness import config, people
from harness.client import Api

API = "/api/v1"
SETTINGS = f"{API}/settings"

# Every key PUT /settings/{key} has a validator for (api/_handlers/settings.js VALIDATORS).
WRITABLE_KEYS = [
    "kyc", "branding", "lms", "lmsConnection", "zra", "crb", "workflow", "offers", "prescreen",
    "products", "partners", "branches", "collateral", "loanTypes", "retention", "notifications",
    "sms", "ai", "customerOptions", "stages", "documents", "security",
]
ALL_KEYS = WRITABLE_KEYS + ["removedRoles"]

# The settings whose secrets are masked on read: key → secret fields.
SECRET_FIELDS = {
    "lmsConnection": ["apiSecret", "password"],
    "zra": ["apiKey", "username", "password"],
    "crb": ["transportPassword", "messagePassword"],
    "sms": ["apiKey"],
    "kyc": ["apiKey", "bearerToken", "password", "clientSecret"],
    "ai": [
        "geminiApiKey", "mistralApiKey", "anthropicApiKey", "openaiApiKey", "azureOpenaiApiKey",
        "googleServiceAccount", "awsSecretAccessKey", "azureDocumentIntelligenceApiKey", "openaiCompatibleApiKey",
    ],
}


def cases(rows):
    """Parametrize rows whose last item is the expected message, each named after that
    message (short, so snapshot file names stay well within Windows' path limit)."""
    named = []
    for n, row in enumerate(rows):
        label = row[-1] if isinstance(row[-1], str) else f"case{n}"
        named.append(pytest.param(*row, id=re.sub(r"[^A-Za-z0-9]+", "-", label).strip("-")[:40]))
    return named


# ---------------------------------------------------------------------------
# Stub addresses: the stub port differs per slot, so it never reaches a snapshot
# ---------------------------------------------------------------------------


def stub(path: str = "") -> str:
    return f"{config.STUB_URL}{path}"


def _scrub(value):
    if isinstance(value, str):
        return value.replace(config.STUB_URL, "<stub>").replace(config.STUB_URL.replace("127.0.0.1", "localhost"), "<stub-by-name>")
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


@pytest.fixture(autouse=True)
def scrub_stub_urls(recorder):
    """Writes the stand-ins' address as <stub> in the snapshot (it runs before the snapshot
    check, which is the recorder's own teardown)."""
    yield
    recorder.exchanges[:] = [_scrub(exchange) for exchange in recorder.exchanges]


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def settings_of(api: Api) -> dict:
    """Every setting as GET /settings shows it, not recorded."""
    return api.get(SETTINGS, record=False, expect=200).json()["settings"]


def first_template_history(api, response):
    """#16: assert the approved first-history difference; retain all other snapshot fields."""
    payload = response.json()
    custom = [kind["key"] for kind in payload["kindList"] if not kind["builtIn"]]
    for key in custom:
        item = payload["kinds"][key]
        if config.TARGET == "django":
            assert len(item["history"]) == 1
            assert item["history"][0] == {name: item["published"][name] for name in ("id", "version", "status", "source", "title", "publishedAt")}
            api.recorder.exchanges[-1]["body"]["kinds"][key]["history"] = []
        else:
            assert item["history"] == []


def as_written(public: dict, key: str) -> dict:
    """A setting as read, turned back into a body that writes the same thing: a secret that
    isn't set is cleared (null), one that is set is kept ("")."""
    body = {k: v for k, v in public.items() if not k.endswith("Set")}
    for field in SECRET_FIELDS.get(key, []):
        body[field] = "" if public.get(f"{field}Set") else None
    return body


@pytest.fixture
def keep_settings(recorder):
    """keep_settings("security", "crb"): when the test ends, those settings are written back
    as they were, through the API (record=False), so Node's in-memory copy matches the
    baseline again."""
    admin = Api(recorder, "admin")
    admin.login(people.email("admin"))
    kept = {}

    def keep(*keys):
        current = settings_of(admin)
        for key in keys:
            kept.setdefault(key, as_written(current[key], key))

    yield keep
    for key, body in kept.items():
        admin.put(f"{SETTINGS}/{key}", json=body, record=False, check_contract=False, expect=200)


@pytest.fixture
def own_workflow_versions(request, baseline):
    """Moves the baseline's workflow version 1 to a number only this test uses (see the
    module docstring). Returns that number."""
    conn = baseline[0]
    number = 1000 + (zlib.crc32(request.node.nodeid.encode()) % 50000) * 20
    conn.execute("UPDATE workflow_versions SET version = %s WHERE version = 1", (number,))
    return number


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


BOUNDARY = "parity-boundary-7f3c9a"


def multipart(files: dict = None, fields: dict = None) -> dict:
    """Request kwargs for a multipart upload, built up front: httpx streams `files=`, and the
    harness reads `request.content`, which a streamed request doesn't have (RequestNotRead).
    files: {name: (filename, bytes, content type)}; fields: {name: text}."""
    parts = []
    for name, value in (fields or {}).items():
        parts.append(f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    for name, (filename, data, content_type) in (files or {}).items():
        head = f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'
        parts.append(head.encode() + data + b"\r\n")
    body = b"".join(parts) + f"--{BOUNDARY}--\r\n".encode()
    return {"data": body, "headers": {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}}


def png(width: int = 2, height: int = 2) -> bytes:
    """A small, valid RGB PNG."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\x1b\x4f\x72" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def pdf(title: str = "Parity sample") -> bytes:
    """A one-page PDF (the same construction as the demo's sample files)."""
    text = f"{title} - parity test document"
    stream = f"BT /F1 18 Tf 60 760 Td ({text}) Tj ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    body = "%PDF-1.4\n"
    offsets = []
    for index, obj in enumerate(objects):
        offsets.append(len(body))
        body += f"{index + 1} 0 obj\n{obj}\nendobj\n"
    xref = len(body)
    body += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    body += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF"
    return body.encode()
