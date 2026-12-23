"""Approved fix #17 (stale branding): GET /branding has a content version, an ETag of it,
`Cache-Control: no-cache`, and answers a matching If-None-Match with 304."""
import pytest
from django.test import Client

from configuration.routes import branding_version, etag_matches
from core.settings_store import set_setting


@pytest.mark.fixed("#17")
@pytest.mark.django_db(transaction=True)
def test_version_etag_and_not_modified():
    client = Client()
    first = client.get("/api/v1/branding")
    assert first.status_code == 200 and first["Cache-Control"] == "no-cache"
    body = first.json()
    version = body.pop("version")
    assert version == branding_version(body) and len(version) == 16
    assert first["ETag"] == f'"{version}"'
    again = client.get("/api/v1/branding", HTTP_IF_NONE_MATCH=f'"{version}"')
    assert again.status_code == 304 and again.content == b"" and again["ETag"] == first["ETag"] and again["Cache-Control"] == "no-cache"
    set_setting("branding", {"name": "Version Check Lending"})
    changed = client.get("/api/v1/branding", HTTP_IF_NONE_MATCH=f'"{version}"')
    assert changed.status_code == 200 and changed.json()["name"] == "Version Check Lending"
    assert changed.json()["version"] != version and changed["ETag"] != first["ETag"]


@pytest.mark.django_db(transaction=True)
def test_logo_endpoints_keep_nodes_body():
    """The version is GET /branding's only: the logo upload and removal return
    {"branding": public_branding()}, which stays exactly Node's."""
    from configuration.branding import public_branding
    assert set(public_branding()) == {"name", "logoUrl", "contact", "theme"}


@pytest.mark.parametrize("header, expected", [
    (None, False), ("", False), ('"abc"', True), ('W/"abc"', True), ('"x", "abc"', True), ("*", True), ('"abcd"', False), ("abc", False),
])
def test_if_none_match_parsing(header, expected):
    assert etag_matches(header, '"abc"') is expected
