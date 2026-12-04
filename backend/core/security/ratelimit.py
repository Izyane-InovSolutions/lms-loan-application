"""Fixed-window counters: a port of ``api/_lib/rateLimit.js``.

``count = INCR key``; when ``count == 1``, ``EXPIRE key window``. Every call counts, allowed
ones included; ``under_limit`` is ``count <= max``. Keys are ``los:<scope>:<sha256hex(String(value))>``
so emails and addresses are never stored in the clear. The same two Redis commands as Node, on
the same keys, so a limit is shared across both backends during the cut-over.
"""

from __future__ import annotations

from typing import Any

from core.kv import kv as _kv

from .client_ip import client_ip
from .tokens import sha256_hex

__all__ = ["count_attempt", "ip_of", "rate_key", "under_limit"]


def rate_key(scope: str, value: Any) -> str:
    """``los:<scope>:<sha256 hex of String(value)>``."""
    return f"los:{scope}:{sha256_hex(value)}"


def count_attempt(key: str, window_seconds: int, *, store: Any = None) -> int:
    """Counts one attempt and returns the count so far in this window."""
    store = store or _kv
    count = store.incr(key)
    if count == 1:
        store.expire(key, window_seconds)
    return count


def under_limit(key: str, max_count: int, window_seconds: int, *, store: Any = None) -> bool:
    """Counts an attempt; True while ``count <= max_count``."""
    return count_attempt(key, window_seconds, store=store) <= max_count


def ip_of(request: Any) -> str:
    """The caller's address for per-IP limits, or ``'unknown'``."""
    return client_ip(request) or "unknown"
