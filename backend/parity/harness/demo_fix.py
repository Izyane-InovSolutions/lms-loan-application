"""Approved fix #19 on Django in production: no demo access, so GET /api/v1/auth/me says
`demoEnabled: false` where Node, with LOS_DEMO_ENABLED=true, says true.

The recorder calls `checked` on each raw Django response: the new value is asserted, then put back as
Node's, so the rest of the response is still compared with the Node snapshot. Demo access itself is
tested where Django has it (the tests marked `demo`), and its refusal in test_demo_production.py."""
from . import config

PATH = "/api/v1/auth/me"


def checked(method: str, path: str, status: int, body):
    if config.DEMO_ACCESS or method != "GET" or path != PATH or status != 200:
        return body
    assert body["demoEnabled"] is False, f"GET {PATH} must say demoEnabled: false in production (#19)"
    return {**body, "demoEnabled": True}
