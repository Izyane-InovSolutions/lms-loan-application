"""Branding: the public name/theme and options, and the logo (upload, serve, remove).

The logo's address carries its upload version (base-36 milliseconds), which differs on every
run: it is masked in the snapshots and checked by pattern, and the request that uses it is
checked here rather than recorded."""

import json
import re

import pytest

from _settings_helpers import API, SETTINGS, multipart, png, pdf, scrub_stub_urls, settings_of  # noqa: F401
from harness import config

LOGO = f"{API}/admin/branding/logo"
PUBLIC_LOGO = f"{API}/branding/logo"
LOGO_URL = re.compile(r"^/api/v1/branding/logo\?v=[0-9a-z]+$")


def upload(api, data, name="logo.png", content_type="image/png", headers=None, **kwargs):
    body = multipart({"file": (name, data, content_type)})
    body["headers"].update(headers or {})
    return api.post(LOGO, mask=("logoUrl",), **body, **kwargs)


@pytest.mark.fixed("#17", snapshot=True)
def test_public_branding(anon):
    """Approved fix #17 on Django: a content version, its ETag, no-cache and 304 (the snapshot is
    still compared, with those additions checked and removed by harness/branding_fix.py)."""
    r = anon.get(f"{API}/branding", expect=200)
    assert r.json()["logoUrl"] is None
    if config.TARGET == "django":
        version = r.json()["version"]
        assert r.headers["cache-control"] == "no-cache" and r.headers["etag"] == f'"{version}"'
        unchanged = anon.get(f"{API}/branding", headers={"If-None-Match": r.headers["etag"]}, record=False, expect=304, check_contract=False)
        assert unchanged.content == b"" and unchanged.headers["etag"] == r.headers["etag"]
    else:
        assert r.headers["cache-control"] == "no-store" and "etag" not in r.headers
    assert anon.get(f"{API}/branding", expect=200).json() == r.json()


def test_customer_options_public(anon):
    r = anon.get(f"{API}/customer-options", expect=200)
    assert r.json() == anon.get(f"{API}/customer-options", expect=200).json()


def test_no_logo_set(anon):
    r = anon.get(PUBLIC_LOGO, expect=404)
    assert r.json() == {"code": "not_found", "message": "No custom logo is set."}


def test_upload_refusals(anon, signed_in):
    assert upload(anon, png(), expect=401).json()["code"] == "unauthenticated"
    assert upload(signed_in("loan_officer"), png(), expect=403).json()["code"] == "forbidden"
    assert upload(signed_in("admin"), png(), headers={"Origin": "http://evil.example"}, expect=403).json()["code"] == "cross_origin"
    assert anon.delete(LOGO, expect=401).json()["code"] == "unauthenticated"
    assert signed_in("loan_officer").delete(LOGO, expect=403).json()["code"] == "forbidden"


def test_upload_serve_replace_and_remove(signed_in, anon):
    admin = signed_in("admin")
    image = png()
    branding = upload(admin, image, expect=200).json()["branding"]
    url = branding["logoUrl"]
    assert LOGO_URL.match(url)
    assert anon.get(f"{API}/branding", expect=200, mask=("logoUrl",)).json()["logoUrl"] == url
    stored = settings_of(admin)["branding"]["logo"]
    assert (stored["contentType"], stored["size"], stored["filename"]) == ("image/png", len(image), "logo.png")
    assert url.endswith(stored["version"]) and stored["pathname"].startswith("branding/logo-") and stored["pathname"].endswith(".png")

    # The versioned address is cached for good; any other address for five minutes.
    r = anon.get(url, record=False, expect=200)
    assert r.content == image
    assert r.headers["content-type"] == "image/png" and r.headers["content-length"] == str(len(image))
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert r.headers["content-security-policy"] == "default-src 'none'"
    r = anon.get(PUBLIC_LOGO, expect=200)
    assert r.headers["cache-control"] == "public, max-age=300" and r.content == image
    assert anon.get(f"{PUBLIC_LOGO}?v=not-the-version", expect=200).headers["cache-control"] == "public, max-age=300"

    # A new upload replaces it (a new version and file).
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 60
    replaced = upload(admin, jpeg, name="logo.jpg", content_type="application/octet-stream", expect=200).json()["branding"]
    assert replaced["logoUrl"] != url
    assert settings_of(admin)["branding"]["logo"]["contentType"] == "image/jpeg"
    assert anon.get(url, record=False, expect=200).headers["cache-control"] == "public, max-age=300"

    # Removed: back to the bundled logo.
    assert admin.delete(LOGO, expect=200).json()["branding"]["logoUrl"] is None
    anon.get(PUBLIC_LOGO, expect=404)
    admin.delete(LOGO, expect=200)
    entries = admin.get(f"{API}/audit", record=False, expect=200).json()["entries"]
    assert [entry["action"] for entry in entries if entry["action"].startswith("settings.logo")] == [
        "settings.logo_removed", "settings.logo_updated", "settings.logo_updated",
    ]


def test_logo_missing_from_storage(signed_in, anon, baseline):
    logo = {"pathname": "branding/logo-gone.png", "url": "branding/logo-gone.png", "contentType": "image/png", "size": 10, "filename": "gone.png", "version": "gone"}
    baseline[0].execute(
        "INSERT INTO settings (key, value) VALUES ('branding', %s::jsonb) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        (json.dumps({"logo": logo}),),
    )
    r = anon.get(f"{PUBLIC_LOGO}?v=gone", expect=404)
    assert r.json() == {"code": "not_found", "message": "The logo is no longer in storage."}


@pytest.mark.parametrize(
    "data, name, code",
    [
        (pdf(), "logo.pdf", "unsupported_type"),
        (b"GIF89a" + b"\x00" * 40, "logo.gif", "unsupported_type"),
        (b"\x00\x00\x00\x18ftypheic" + b"\x00" * 40, "logo.heic", "unsupported_type"),
        (b"tiny", "logo.png", "unsupported_type"),
    ],
    ids=["pdf", "gif", "heic", "too-short"],
)
def test_upload_wrong_type(signed_in, data, name, code):
    r = upload(signed_in("admin"), data, name=name, expect=400)
    assert r.json()["code"] == code


def test_upload_too_large(signed_in):
    admin = signed_in("admin")
    big = png() + b"\x00" * (1024 * 1024)
    r = upload(admin, big, expect=413)
    assert r.json() == {"code": "file_too_large", "message": "That image is too large. Upload a logo of 1 MB or less."}
    huge = png() + b"\x00" * (5 * 1024 * 1024)
    r = upload(admin, huge, expect=413)
    assert r.json()["code"] == "file_too_large"


def test_upload_without_a_file(signed_in):
    admin = signed_in("admin")
    r = admin.post(LOGO, **multipart({"other": ("x.txt", b"hello", "text/plain")}), expect=400)
    assert r.json() == {"code": "invalid_input", "message": "Choose a file to upload."}
    # A JSON body instead of multipart isn't tested: Node never answers it (server.js has
    # already read the body, so the upload parser waits forever).
