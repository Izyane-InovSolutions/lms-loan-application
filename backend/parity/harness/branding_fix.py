"""Approved fix #17 (stale branding) on Django: GET /api/v1/branding adds a content `version`,
`ETag: "<version>"` and `Cache-Control: no-cache` (Node: no-store, no ETag, no version).

The recorder calls `checked` on each raw Django response, BEFORE normalising, so the version is
compared with the ETag unmasked and never takes an <id:N> slot (which would renumber every later id
in the test against the Node snapshot). The exchange is then put back in Node's shape, so the rest
of the response is still compared with the Node snapshot. The 304 path is asserted directly in
tests/test_branding.py::test_public_branding."""
import re

PATH = "/api/v1/branding"
VERSION = re.compile(r"^[0-9a-f]{16}$")


def checked(method: str, path: str, status: int, body, headers: dict):
    """Asserts the #17 additions on a Django branding 200 and returns the body without `version`;
    `headers` (the recorded subset) is edited in place to Node's no-store, no-ETag shape."""
    if method != "GET" or path != PATH or status != 200 or not isinstance(body, dict):
        return body
    body = dict(body)
    version = body.pop("version", None)
    assert isinstance(version, str) and VERSION.match(version), f"GET {PATH} must carry a 16-hex content version (#17)"
    assert headers.get("etag") == f'"{version}"', f"GET {PATH} must send ETag \"<version>\" (#17)"
    assert headers.get("cache-control") == "no-cache", f"GET {PATH} must send Cache-Control: no-cache (#17)"
    headers.pop("etag")
    headers["cache-control"] = "no-store"
    return body
