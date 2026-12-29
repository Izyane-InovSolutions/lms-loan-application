"""JSON exactly as the Node backend writes it (`JSON.stringify` over Drizzle rows).

Every response body goes through `dumps`, so modules return plain Python values and get
Node's bytes:

- keys in insertion order, except that integer-like keys come first in ascending order, as
  in every JS object (`{"b": 1, "2": 0}` → `{"2":0,"b":1}`);
- compact separators, non-ASCII left as is, only `"`, `\\` and control characters escaped
  (and lone surrogates, as `\\udXXX`, like well-formed JSON.stringify);
- numbers as JS prints them: `1.0` → `1`, `1e-7` → `1e-7`, `1e21` → `1e+21`, NaN/Infinity → `null`;
- `Decimal` (Postgres numeric; Drizzle `mode: 'number'`) → a JSON number, never a string;
- `datetime` → `YYYY-MM-DDTHH:MM:SS.mmmZ` in UTC (JS `Date#toJSON`; naive values are UTC,
  microseconds are truncated to milliseconds as JS `Date` does);
- `date` → `YYYY-MM-DD` (Drizzle's default string mode for `date` columns);
- `UUID` → lower-case string;
- the `OMIT` sentinel drops a key, like `undefined` in a JS object literal.

`camelize(row)` turns a snake_case database row (a dict) into Node's camelCase keys.
"""

from __future__ import annotations

import datetime as dt
import math
import re
import uuid
from decimal import Decimal
from json.encoder import encode_basestring

from django.http import HttpResponse
from rest_framework.renderers import BaseRenderer


class _Omit:
    """Stands for JS `undefined`: a key with this value is left out of the object."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self):
        return "OMIT"

    def __bool__(self):
        return False


OMIT = _Omit()

# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------


def js_number(value) -> str:
    """A number as JavaScript's Number#toString prints it (ECMA-262 Number::toString)."""
    if isinstance(value, bool):
        raise TypeError("bool is not a number here")
    if isinstance(value, int) and abs(value) < 10**21:
        return str(value)
    x = float(value)
    if math.isnan(x) or math.isinf(x):
        return "null"
    if x == 0:
        return "0"
    if x < 0:
        return "-" + js_number(-x)
    # repr() gives the shortest round-tripping digits, as the JS algorithm requires.
    sign, digits, exponent = Decimal(repr(x)).as_tuple()
    s = "".join(map(str, digits)).rstrip("0") or "0"
    # Trailing zeros removed above move into the exponent.
    exponent += len(digits) - len(s)
    k = len(s)
    n = exponent + k
    if k <= n <= 21:
        return s + "0" * (n - k)
    if 0 < n <= 21:
        return s[:n] + "." + s[n:]
    if -6 < n <= 0:
        return "0." + "0" * (-n) + s
    e = n - 1
    sign_e = "+" if e >= 0 else "-"
    mantissa = s if k == 1 else s[0] + "." + s[1:]
    return f"{mantissa}e{sign_e}{abs(e)}"


def number(value):
    """A database numeric as the Python value that renders like Drizzle's `Number(...)`."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        f = float(value)
        return int(f) if f.is_integer() and abs(f) < 2**53 else f
    return value


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------


def js_datetime(value: dt.datetime) -> str:
    """`Date#toJSON`: UTC, milliseconds (truncated), `Z`."""
    if value.tzinfo is not None:
        value = value.astimezone(dt.timezone.utc)
    ms = value.microsecond // 1000
    year = value.year
    year_text = f"{year:04d}" if 0 <= year <= 9999 else f"{'+' if year > 0 else '-'}{abs(year):06d}"
    return f"{year_text}-{value.month:02d}-{value.day:02d}T{value.hour:02d}:{value.minute:02d}:{value.second:02d}.{ms:03d}Z"


def parse_js_datetime(text: str) -> dt.datetime:
    """The reverse of js_datetime, for tests and for values that come back from the client."""
    return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=dt.timezone.utc)


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------

_CAMEL = re.compile(r"_([a-z0-9])")


def camel_key(key: str) -> str:
    """`created_at` → `createdAt`, `approval_min` → `approvalMin`."""
    return _CAMEL.sub(lambda m: m.group(1).upper(), key)


def camelize(row, *, rename=None, exclude=()):
    """A snake_case row (dict) as Node's camelCase object. `rename` maps a column to a
    different key where Drizzle's field name isn't the mechanical one; `exclude` drops columns.
    Nested values (jsonb) are left exactly as stored."""
    if row is None:
        return None
    rename = rename or {}
    return {rename.get(k, camel_key(k)): v for k, v in row.items() if k not in exclude}


def rows(cursor):
    """Every row of an executed cursor as a dict keyed by column name."""
    columns = [col.name for col in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def row(cursor):
    """The first row of an executed cursor as a dict, or None."""
    found = cursor.fetchone()
    if found is None:
        return None
    return dict(zip([col.name for col in cursor.description], found))


# ---------------------------------------------------------------------------
# Serialising
# ---------------------------------------------------------------------------

_SURROGATE = re.compile("[\ud800-\udfff]")


def _string(value: str) -> str:
    out = encode_basestring(value)
    if _SURROGATE.search(out):
        out = _SURROGATE.sub(lambda m: f"\\u{ord(m.group(0)):04x}", out)
    return out


def _is_array_index(key: str) -> bool:
    # JS orders "array index" keys (canonical non-negative integers below 2**32 - 1) first.
    return key.isdigit() and key.isascii() and (key == "0" or key[0] != "0") and int(key) < 4294967295


def _ordered_items(mapping):
    items = [(str(k) if not isinstance(k, str) else k, v) for k, v in mapping.items()]
    if any(_is_array_index(k) for k, _ in items):
        indexed = sorted((item for item in items if _is_array_index(item[0])), key=lambda item: int(item[0]))
        items = indexed + [item for item in items if not _is_array_index(item[0])]
    return items


def _encode(value, out: list) -> None:
    if value is None or value is OMIT:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, str):
        out.append(_string(value))
    elif isinstance(value, (int, float)):
        out.append(js_number(value))
    elif isinstance(value, Decimal):
        out.append("null" if not value.is_finite() else js_number(float(value)))
    elif isinstance(value, dict):
        out.append("{")
        first = True
        for key, item in _ordered_items(value):
            if item is OMIT or callable(item):
                continue
            if not first:
                out.append(",")
            first = False
            out.append(_string(key))
            out.append(":")
            _encode(item, out)
        out.append("}")
    elif isinstance(value, (list, tuple)):
        out.append("[")
        for index, item in enumerate(value):
            if index:
                out.append(",")
            # JS writes undefined (and functions) in arrays as null.
            _encode(None if item is OMIT or callable(item) else item, out)
        out.append("]")
    elif isinstance(value, dt.datetime):
        out.append(f'"{js_datetime(value)}"')
    elif isinstance(value, dt.date):
        out.append(f'"{value.isoformat()}"')
    elif isinstance(value, uuid.UUID):
        out.append(f'"{str(value).lower()}"')
    elif hasattr(value, "to_json"):
        _encode(value.to_json(), out)
    elif isinstance(value, (set, frozenset)):
        # JSON.stringify(new Set()) is {}; never rely on it.
        out.append("{}")
    else:
        raise TypeError(f"{type(value).__name__} is not JSON serialisable")


def dumps(value) -> str:
    """`JSON.stringify(value)`."""
    out: list = []
    _encode(value, out)
    return "".join(out)


# ---------------------------------------------------------------------------
# Parsing request bodies (server.js: JSON.parse of the raw body)
# ---------------------------------------------------------------------------

import json as _json  # noqa: E402

_MAX_SAFE = 2**53


def _parse_int(text: str):
    value = int(text)
    # A JS number: integers past 2**53 lose precision exactly as they would in Node.
    return value if abs(value) <= _MAX_SAFE else float(text)


def _reject_constant(name: str):
    raise ValueError(f"{name} is not valid JSON")


def loads(text: str):
    """`JSON.parse(text)`: no NaN/Infinity, big integers become doubles."""
    return _json.loads(text, parse_int=_parse_int, parse_constant=_reject_constant)


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------


def json_response(data, status: int = 200, headers=None) -> HttpResponse:
    """An HttpResponse with Node's body and `Content-Type: application/json` (no charset, as res.json)."""
    response = HttpResponse(dumps(data).encode("utf-8"), status=status, content_type="application/json")
    for name, value in (headers or {}).items():
        response[name] = value
    return response


class NodeJSONRenderer(BaseRenderer):
    """DRF renderer that writes `dumps(data)`: use it for every API view."""

    media_type = "application/json"
    format = "json"
    charset = None

    def render(self, data, accepted_media_type=None, renderer_context=None):
        if data is None:
            return b""
        return dumps(data).encode("utf-8")
