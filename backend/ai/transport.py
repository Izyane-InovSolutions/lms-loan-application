"""Synchronous facade over cancellable HTTP calls with a whole-call deadline."""
import asyncio
import functools
import json
import ssl

import certifi
import httpx


@functools.lru_cache(maxsize=1)
def ssl_context():
    """httpx's own default for trust_env=False (certifi's CA bundle), built once per process.
    Building it reads and parses the whole bundle (about a second on some hosts), which made
    every outbound call that slow; an SSLContext is safe to share between threads."""
    return ssl.create_default_context(cafile=certifi.where())


async def _fetch(url, *, method, headers, data, timeout_ms, follow_redirects=True):
    try:
        async with asyncio.timeout(max(timeout_ms / 1000, .001)):
            async with httpx.AsyncClient(trust_env=False, verify=ssl_context(), follow_redirects=follow_redirects, timeout=max(timeout_ms / 1000, .001)) as client:
                return await client.request(method, url, headers=headers, content=data)
    except (httpx.TimeoutException, TimeoutError) as error:
        raise TimeoutError("The operation was aborted due to timeout") from error


def fetch(url, *, method="GET", headers=None, data=None, timeout_ms=85000, follow_redirects=True):
    return asyncio.run(_fetch(url, method=method, headers=headers or {}, data=data, timeout_ms=timeout_ms, follow_redirects=follow_redirects))


def parse_json(value):
    def invalid(constant):
        raise ValueError("Invalid JSON constant " + constant)
    return json.loads(value, parse_constant=invalid)


def response_json(response):
    return parse_json(response.text)
