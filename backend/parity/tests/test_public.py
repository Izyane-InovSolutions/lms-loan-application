"""What anyone can read without signing in."""

import pytest


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/branding",
        "/api/v1/customer-options",
        "/api/v1/products",
        "/api/v1/legal/terms",
        "/api/v1/legal/privacy",
    ],
)
def test_public_read(anon, path):
    anon.get(path, expect=200)


def test_staff_only_reads_refuse_anonymous_visitors(anon):
    r = anon.get("/api/v1/users", expect=401)
    assert r.json()["code"] == "unauthenticated"
