"""The API documentation pages (core/api_docs.py), over HTTP: what they answer and where their files
come from. Who may see them in each environment is in test_environment.py."""
import json
import re
from importlib.metadata import version
from pathlib import Path

import pytest
import yaml
from django.test import Client
from drf_spectacular.validation import validate_schema

from core.api_docs import _FILES, ASSETS, REDOC_LOGO

BACKEND = Path(__file__).resolve().parent.parent
METHODS = ("get", "post", "put", "patch", "delete")


def linked(html):
    """Every address a page's tags load."""
    return re.findall(r'<(?:script|link|img|iframe)\b[^>]*?\b(?:src|href)="([^"]*)"', html)


def test_swagger_page():
    r = Client().get("/api/docs")
    html = r.content.decode()
    assert r.status_code == 200 and r["Content-Type"].startswith("text/html")
    assert "<title>Loan Origination System API</title>" in html and '<div id="swagger-ui"></div>' in html
    script = Client().get("/api/docs?script=")
    assert script.status_code == 200 and script["Content-Type"].startswith("application/javascript")
    start = script.content.decode()
    assert 'url: "/api/schema"' in start and "SwaggerUIBundle({" in start
    assert json.loads(re.search(r"swaggerSettings = (\{.*?\});", start, re.S)[1]) == {"deepLinking": True, "validatorUrl": None}


def test_redoc_page():
    r = Client().get("/api/redoc")
    html = r.content.decode()
    assert r.status_code == 200 and r["Content-Type"].startswith("text/html")
    assert "<title>Loan Origination System API</title>" in html and '<redoc spec-url="/api/schema"></redoc>' in html


@pytest.mark.parametrize("page, pinned", [
    ("/api/docs", {"/api/docs/assets/swagger-ui-5.33.1/swagger-ui.css", "/api/docs/assets/swagger-ui-5.33.1/swagger-ui-bundle.js",
                   "/api/docs/assets/swagger-ui-5.33.1/swagger-ui-standalone-preset.js", "/api/docs/assets/swagger-ui-5.33.1/favicon-32x32.png", "/api/docs?script="}),
    ("/api/redoc", {"/api/docs/assets/redoc-2.5.4/bundles/redoc.standalone.js"}),
])
def test_pages_load_only_pinned_files_from_this_site(page, pinned):
    r = Client().get(page)
    html = r.content.decode()
    assert set(linked(html)) == pinned
    assert "//" not in html.replace("<!DOCTYPE html>", ""), "an address on another site"
    for address in pinned:
        assert Client().get(address).status_code == 200, address
    # And the browser is told to refuse anything else: no other site, no inline script, no eval.
    policy = dict(part.strip().split(" ", 1) for part in r["Content-Security-Policy"].split(";"))
    assert policy["default-src"] == "'none'" and policy["script-src"] == "'self'" and policy["connect-src"] == "'self'"
    assert not re.search(r"<script(?![^>]*\bsrc=)", html) and "http" not in r["Content-Security-Policy"]


def test_the_files_are_the_pinned_versions():
    """The versions in the addresses are those of the files served, and of the pinned package."""
    files = {address: Client().get(address) for address in ASSETS}
    assert {r.status_code for r in files.values()} == {200}
    swagger = files["/api/docs/assets/swagger-ui-5.33.1/swagger-ui-bundle.js"]
    assert b'PACKAGE_VERSION:"5.33.1"' in swagger.content and b"SwaggerUIBundle" in swagger.content
    redoc = files["/api/docs/assets/redoc-2.5.4/bundles/redoc.standalone.js"]
    assert b'" ReDoc Version: ","2.5.4"' in redoc.content
    for address, r in files.items():
        kind = {"css": "text/css", ".js": "application/javascript", "png": "image/png"}[address[-3:]]
        assert r["Content-Type"].startswith(kind) and r["X-Content-Type-Options"] == "nosniff", address
        assert r["Cache-Control"] == "private, max-age=31536000, immutable", address
    assert f"drf-spectacular-sidecar=={version('drf-spectacular-sidecar')}" in (BACKEND / "requirements.txt").read_text(encoding="utf-8").splitlines()


def test_the_files_are_the_packages_own_but_for_redocs_outside_logo():
    """A new version that writes the logo differently fails here, so it can't come back unnoticed."""
    for address, (source, _) in ASSETS.items():
        packaged, served = (_FILES / source).read_bytes(), Client().get(address).content
        assert packaged.count(REDOC_LOGO) == ("redoc" in source), address
        assert served == packaged.replace(REDOC_LOGO, b"null") and b"cdn.redoc.ly" not in served, address


@pytest.mark.parametrize("name", ["", "nope.js", "swagger-ui-5.33.1/swagger-ui-bundle.js.map", "swagger-ui-5.33.1/../../../../__init__.py",
                                  "swagger-ui-5.33.1/%2e%2e/%2e%2e/%2e%2e/%2e%2e/__init__.py", "redoc-9.9.9/bundles/redoc.standalone.js"])
def test_no_other_file_is_served(name):
    r = Client().get(f"/api/docs/assets/{name}")
    assert r.status_code == 404 and r.content == b"Not found"


def test_schema_is_valid_and_describes_every_operation():
    r = Client().get("/api/schema")
    assert r.status_code == 200 and r["Content-Type"].startswith("application/vnd.oai.openapi") and r["Cache-Control"] == "no-store"
    schema = yaml.safe_load(r.content)
    validate_schema(schema)
    served = {(method, path) for path, item in schema["paths"].items() for method in item if method in METHODS}
    node, django, integrations = [{(method, path) for path, item in yaml.safe_load((BACKEND / "contract" / name).read_text(encoding="utf-8"))["paths"].items() for method in item if method in METHODS}
                                  for name in ("openapi.node.yaml", "openapi.django.yaml", "openapi.integrations.yaml")]
    assert served == node | django | integrations
    assert len(integrations) == 45 and not integrations & (node | django)  # docs/integrations/: added, nothing replaced
    assert len(node) == 169 and len(django) == 38 and ("get", "/api/v1/applications/{id}/crb") in django
