"""Synchronous facade over cancellable HTTP calls with a whole-call deadline."""
import asyncio
import json

import httpx


async def _fetch(url, *, method, headers, data, timeout_ms, follow_redirects=True):
    try:
        async with asyncio.timeout(max(timeout_ms / 1000, .001)):
            async with httpx.AsyncClient(trust_env=False, follow_redirects=follow_redirects, timeout=max(timeout_ms / 1000, .001)) as client:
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
