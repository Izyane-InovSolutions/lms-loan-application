"""The shared Redis key-value store, encoded exactly as Node's ``api/_lib/redisKv.js``.

Node and Django read and write the same keys during the cut-over (drafts, one-time codes, locks,
rate limits; ``backend/docs/coverage/platform.md`` §3.2), so the encoding must match:

* **write**: every value is ``JSON.stringify``-ed, strings included: ``"1"`` is stored as
  ``"\\"1\\""`` and the number ``1`` as ``"1"``. :func:`core.security._js.json_stringify` gives the
  same bytes as JS (``1.0`` is written ``1``; dict key order is kept).
* **read**: the raw value is ``JSON.parse``-d, falling back to the raw string when it isn't JSON
  (``NaN``/``Infinity`` are not JSON here either). A missing key is None.
* ``incr`` works on the plain JSON number, so counters are integers both ways.

Do not use Django's cache framework on these keys: it pickles values. Usage::

    from core.kv import kv
    kv.set("otp:login:a@b.co", {"id": "...", "code": "123456", "createdAt": 1764...}, ex=600)
    record = kv.get("otp:login:a@b.co")
"""

from __future__ import annotations

import json
import threading
from typing import Any

from core.security._js import json_stringify

__all__ = ["KV", "decode", "encode", "kv"]


def _no_constants(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def decode(raw: bytes | str | None) -> Any:
    """``JSON.parse`` the stored text, or return it as is when it is not JSON. None stays None."""
    if raw is None:
        return None
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else raw
    try:
        return json.loads(text, parse_constant=_no_constants)
    except ValueError:
        return text


def encode(value: Any) -> str:
    """``JSON.stringify(value)``, byte-identical to Node."""
    encoded = json_stringify(value)
    if encoded is None:
        raise TypeError("This value has no JSON form (JS would store 'undefined').")
    return encoded


class KV:
    """``get / set / delete / incr / expire / exists`` with Node's semantics.

    ``client`` is a ``redis.Redis`` (any object with ``execute_command`` works); without one
    the client is created on first use from ``settings.REDIS_URL`` with Node's timeouts.
    """

    def __init__(self, client: Any = None, url: str | None = None) -> None:
        self._client = client
        self._url = url
        self._lock = threading.Lock()

    @property
    def client(self) -> Any:
        if self._client is None:
            with self._lock:
                if self._client is None:
                    import redis
                    from django.conf import settings

                    # ioredis: connectTimeout 5000 ms; a few retries rather than hanging.
                    self._client = redis.Redis.from_url(
                        self._url or settings.REDIS_URL,
                        socket_connect_timeout=5,
                        socket_timeout=10,
                        retry_on_timeout=True,
                    )
        return self._client

    def get(self, key: str) -> Any:
        """The decoded value, or None when the key does not exist."""
        return decode(self.client.execute_command("GET", key))

    def set(
        self,
        key: str,
        value: Any,
        *,
        ex: int | None = None,
        px: int | None = None,
        nx: bool = False,
        xx: bool = False,
        keep_ttl: bool = False,
    ) -> str | None:
        """``SET key json [EX|PX|KEEPTTL] [NX|XX]``: ``"OK"``, or None when NX/XX stopped it.

        As in Node, options are tested for truthiness and only one expiry option applies
        (``ex`` first, then ``px``, then ``keep_ttl``); ``nx`` wins over ``xx``.
        """
        args: list[Any] = ["SET", key, encode(value)]
        if ex:
            args += ["EX", int(ex)]
        elif px:
            args += ["PX", int(px)]
        elif keep_ttl:
            args.append("KEEPTTL")
        if nx:
            args.append("NX")
        elif xx:
            args.append("XX")
        result = self.client.execute_command(*args)
        if result is None:
            return None
        return result.decode() if isinstance(result, bytes) else ("OK" if result is True else str(result))

    def delete(self, *keys: str) -> int:
        """``DEL``: the number of keys removed (Node's ``kv.del``)."""
        if not keys:
            return 0
        return int(self.client.execute_command("DEL", *keys))

    def incr(self, key: str) -> int:
        """``INCR``: the new count, a number."""
        return int(self.client.execute_command("INCR", key))

    def expire(self, key: str, seconds: int) -> int:
        """``EXPIRE``: 1 if the timeout was set, 0 if the key does not exist."""
        return int(self.client.execute_command("EXPIRE", key, int(seconds)))

    def exists(self, *keys: str) -> int:
        """``EXISTS``: how many of the keys exist."""
        return int(self.client.execute_command("EXISTS", *keys))


kv = KV()
