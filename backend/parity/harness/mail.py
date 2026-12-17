"""Reads what the backend emailed, from Mailpit (compose.yaml)."""

import re
import time

import httpx

from . import config

_http = httpx.Client(base_url=config.MAILPIT_URL, timeout=10)


def clear() -> None:
    _http.delete("/api/v1/messages").raise_for_status()


def messages_to(address: str, *, wait: float = 5.0, at_least: int = 1) -> list:
    """Messages sent to `address`, newest first. Email can go out after the response, so
    this waits up to `wait` seconds for `at_least` of them."""
    deadline = time.monotonic() + wait
    while True:
        found = _http.get("/api/v1/search", params={"query": f'to:"{address}"'}).raise_for_status().json()["messages"]
        if len(found) >= at_least or time.monotonic() > deadline:
            return found
        time.sleep(0.2)


def body(message_id: str) -> dict:
    """{'Subject', 'Text', 'HTML', …} of one message."""
    return _http.get(f"/api/v1/message/{message_id}").raise_for_status().json()


def latest_code(address: str) -> str:
    """The six-digit code in the newest message to `address`."""
    found = messages_to(address)
    assert found, f"no email was sent to {address}"
    match = re.search(r"\b(\d{6})\b", body(found[0]["ID"])["Text"])
    assert match, f"the newest email to {address} has no six-digit code"
    return match.group(1)
