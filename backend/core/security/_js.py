"""JavaScript semantics the Node backend relies on, reproduced exactly.

The security formats shared with Node (seals, KV values, cookies, secrets) are built with
JavaScript built-ins: ``JSON.stringify``, ``String()``, ``String.prototype.trim``,
``Date.prototype.toISOString`` and ``decodeURIComponent``. Python's nearest equivalents differ
in small ways (``json.dumps(1.0)`` is ``"1.0"`` where JS gives ``"1"``; ``str.strip`` and
``trim`` disagree on U+FEFF; Python leaves lone surrogates unescaped). Every module in
``core.security`` goes through these helpers so the bytes match Node's.
"""

from __future__ import annotations

import datetime as _dt
import decimal
import hmac
import math
import re
import uuid
from typing import Any

__all__ = [
    "JsTypeError",
    "UriError",
    "decode_uri_component",
    "iso_string",
    "js_number",
    "js_string",
    "js_trim",
    "js_truthy",
    "json_stringify",
    "now_ms",
    "timing_safe_equal",
    "to_epoch_ms",
    "truncate_to_ms",
    "utf8",
]


class JsTypeError(TypeError):
    """What JS would throw as a TypeError or RangeError (e.g. ``toISOString`` of an invalid date)."""


class UriError(ValueError):
    """What ``decodeURIComponent`` throws (``URIError: URI malformed``)."""


# ECMAScript WhiteSpace + LineTerminator: the set String.prototype.trim removes.
_JS_WHITESPACE = (
    "\u0009\u000a\u000b\u000c\u000d   "
    "           "
    "    　﻿"
)


def js_trim(value: str) -> str:
    """``String.prototype.trim``. Unlike ``str.strip`` it removes U+FEFF and keeps U+001C–U+001F."""
    return value.strip(_JS_WHITESPACE)


def js_truthy(value: Any) -> bool:
    """JS truthiness: ``[]`` and ``{}`` are truthy; ``0``, ``NaN``, ``''`` and ``None`` are not."""
    if value is None or value is False:
        return False
    if value is True:
        return True
    if isinstance(value, (int, float, decimal.Decimal)):
        return not (value == 0 or (isinstance(value, float) and math.isnan(value)))
    if isinstance(value, str):
        return value != ""
    return True


# --------------------------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------------------------

_MAX_SAFE = 2**53


def js_number(value: int | float | decimal.Decimal) -> str:
    """``Number.prototype.toString()`` (radix 10): the form ``String(n)`` and ``JSON.stringify`` use.

    Python's ``repr`` already gives the shortest round-tripping digits, as ECMAScript requires;
    only the placement of the decimal point and the exponent notation differ (ECMA-262
    Number::toString: plain notation while the decimal exponent n is in (-6, 21], else
    ``1.5e+21`` / ``1e-7`` style).
    """
    if isinstance(value, bool):
        raise JsTypeError("booleans are not numbers")
    if isinstance(value, int) and abs(value) < _MAX_SAFE:
        return str(value)
    number = float(value)
    if math.isnan(number):
        return "NaN"
    if math.isinf(number):
        return "Infinity" if number > 0 else "-Infinity"
    if number == 0:
        return "0"  # also -0
    sign = "-" if number < 0 else ""
    _sign, digit_tuple, exponent = decimal.Decimal(repr(abs(number))).as_tuple()
    all_digits = "".join(map(str, digit_tuple))
    digits = all_digits.rstrip("0") or "0"
    exponent += len(all_digits) - len(digits)  # value = digits × 10^exponent
    k = len(digits)
    n = exponent + k
    if k <= n <= 21:
        text = digits + "0" * (n - k)
    elif 0 < n <= 21:
        text = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        text = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        mantissa = digits if k == 1 else digits[0] + "." + digits[1:]
        text = f"{mantissa}e{'+' if e >= 0 else '-'}{abs(e)}"
    return sign + text


# --------------------------------------------------------------------------------------------
# Dates
# --------------------------------------------------------------------------------------------


def truncate_to_ms(moment: _dt.datetime) -> _dt.datetime:
    """Drops sub-millisecond precision, as a JS ``Date`` does (V8 truncates, never rounds).

    Postgres keeps microseconds; Node only ever sees milliseconds. Anything Django writes that
    Node will read back into a ``Date`` and compare or re-hash (the signature seal, session
    expiry) must be truncated first.
    """
    return moment.replace(microsecond=moment.microsecond - moment.microsecond % 1000)


def to_epoch_ms(moment: _dt.datetime) -> int:
    """Milliseconds since the epoch, like ``Date#getTime()`` (truncated). Naive means UTC."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_dt.timezone.utc)
    delta = moment - _dt.datetime(1970, 1, 1, tzinfo=_dt.timezone.utc)
    return (delta.days * 86_400 + delta.seconds) * 1000 + delta.microseconds // 1000


def from_epoch_ms(ms: int) -> _dt.datetime:
    """``new Date(ms)`` as an aware UTC datetime."""
    return _dt.datetime(1970, 1, 1, tzinfo=_dt.timezone.utc) + _dt.timedelta(milliseconds=ms)


def now_ms() -> int:
    """``Date.now()``."""
    return to_epoch_ms(_dt.datetime.now(_dt.timezone.utc))


def iso_string(value: Any) -> str:
    """``new Date(value).toISOString()``: always UTC, always milliseconds, always ``Z``.

    ``value`` may be a ``datetime`` (naive is taken as UTC), epoch milliseconds, or an ISO
    string. Sub-millisecond digits are truncated, as V8 does. Years outside 0–9999 use the
    six-digit signed form. An invalid date raises :class:`JsTypeError` (JS: ``RangeError``).
    """
    if isinstance(value, bool):
        raise JsTypeError("Invalid time value")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise JsTypeError("Invalid time value")
        ms = int(value)
    elif isinstance(value, _dt.datetime):
        ms = to_epoch_ms(value)
    elif isinstance(value, _dt.date):
        ms = to_epoch_ms(_dt.datetime(value.year, value.month, value.day))
    elif isinstance(value, str):
        try:
            ms = to_epoch_ms(_dt.datetime.fromisoformat(value.replace("Z", "+00:00")))
        except ValueError as error:
            raise JsTypeError("Invalid time value") from error
    else:
        raise JsTypeError("Invalid time value")
    if abs(ms) > 8.64e15:
        raise JsTypeError("Invalid time value")
    days, rest = divmod(ms, 86_400_000)
    year, month, day = _civil_from_days(days)
    hours, rest = divmod(rest, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    year_text = f"{year:04d}" if 0 <= year <= 9999 else f"{'+' if year > 0 else '-'}{abs(year):06d}"
    return f"{year_text}-{month:02d}-{day:02d}T{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}Z"


def _civil_from_days(days: int) -> tuple[int, int, int]:
    # Inverse of days_from_civil (H. Hinnant), proleptic Gregorian, any year, as JS uses.
    z = days + 719468
    era = z // 146097  # Python's // already floors (the C original corrects for truncation)
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    d = doy - (153 * mp + 2) // 5 + 1
    m = mp + 3 if mp < 10 else mp - 9
    return (y + 1 if m <= 2 else y, m, d)


# --------------------------------------------------------------------------------------------
# Strings and JSON
# --------------------------------------------------------------------------------------------


def js_string(value: Any) -> str:
    """``String(value)`` for the plain values these modules meet."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, decimal.Decimal)):
        return js_number(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (list, tuple)):
        return ",".join("" if item is None else js_string(item) for item in value)
    if isinstance(value, dict):
        return "[object Object]"
    if isinstance(value, _dt.datetime):
        raise JsTypeError("String(Date) is locale text; convert the date explicitly")
    return str(value)


_SHORT_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
# Control characters, quote, backslash and lone surrogates (well-formed JSON.stringify, ES2019).
_NEEDS_ESCAPE = re.compile('["\\\\\x00-\x1f\ud800-\udfff]')


def _escape(match: re.Match[str]) -> str:
    char = match.group(0)
    return _SHORT_ESCAPES.get(char) or f"\\u{ord(char):04x}"


def _quote(text: str) -> str:
    # A Python str holds code points, so a surrogate here is always a lone one (a valid pair
    # would be a single astral code point): exactly the case JS escapes.
    return '"' + _NEEDS_ESCAPE.sub(_escape, text) + '"'


_OMIT = object()


def _stringify(value: Any) -> Any:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, (int, float, decimal.Decimal)):
        if not isinstance(value, int) and not math.isfinite(float(value)):
            return "null"
        return js_number(value)
    if isinstance(value, uuid.UUID):
        return _quote(str(value))
    if isinstance(value, (_dt.datetime, _dt.date)):
        return _quote(iso_string(value))  # Date#toJSON
    if isinstance(value, (list, tuple)):
        parts = []
        for item in value:
            encoded = _stringify(item)
            parts.append("null" if encoded is _OMIT else encoded)
        return "[" + ",".join(parts) + "]"
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            encoded = _stringify(item)
            if encoded is _OMIT:
                continue
            parts.append(_quote(key if isinstance(key, str) else js_string(key)) + ":" + encoded)
        return "{" + ",".join(parts) + "}"
    if callable(value):
        return _OMIT  # like a function or undefined: dropped from objects, null in arrays
    raise JsTypeError(f"Cannot JSON.stringify a {type(value).__name__}")


def json_stringify(value: Any) -> str | None:
    """``JSON.stringify(value)`` with no replacer or indent: byte-identical output.

    Returns ``None`` where JS returns ``undefined``. ``None`` is ``null``: Python has no
    ``undefined``, so a missing array element must be passed as ``None`` (JS writes ``null``
    for it too). Dict keys keep insertion order (JS would put integer-like keys first; such
    keys never occur in these formats).
    """
    encoded = _stringify(value)
    return None if encoded is _OMIT else encoded


# --------------------------------------------------------------------------------------------
# URI decoding, bytes and comparisons
# --------------------------------------------------------------------------------------------

_PERCENT_RUN = re.compile(r"(?:%[0-9A-Fa-f]{2})+")


def decode_uri_component(text: str) -> str:
    """``decodeURIComponent``: every ``%XX`` run must be valid UTF-8, else :class:`UriError`.

    Unlike ``urllib.parse.unquote`` it never substitutes U+FFFD, and a ``%`` not followed by
    two hex digits is an error rather than kept as is.
    """
    out = []
    position = 0
    for match in _PERCENT_RUN.finditer(text):
        literal = text[position : match.start()]
        if "%" in literal:
            raise UriError("URI malformed")
        out.append(literal)
        run = match.group(0)
        raw = bytes(int(run[i + 1 : i + 3], 16) for i in range(0, len(run), 3))
        try:
            out.append(raw.decode("utf-8", errors="strict"))
        except UnicodeDecodeError as error:
            raise UriError("URI malformed") from error
        position = match.end()
    tail = text[position:]
    if "%" in tail:
        raise UriError("URI malformed")
    out.append(tail)
    return "".join(out)


_SURROGATE = re.compile("[\ud800-\udfff]")


def utf8(text: str) -> bytes:
    """A JS string as Node encodes it (``Buffer.from(text)``, ``hash.update(text)``).

    Lone surrogates become U+FFFD (EF BF BD), as Node's UTF-8 encoder does.
    """
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        return _SURROGATE.sub("�", text).encode("utf-8")


def timing_safe_equal(left: bytes, right: bytes) -> bool:
    """``crypto.timingSafeEqual``, except that unequal lengths return False instead of throwing."""
    return len(left) == len(right) and hmac.compare_digest(left, right)


# ECMAScript Date Time String Format (YYYY, YYYY-MM, YYYY-MM-DD, optionally THH:mm[:ss[.sss…]]
# and Z or ±HH:mm; years may be ±YYYYYY). V8 reads any number of fraction digits (keeps 3).
_ISO_DATE = re.compile(
    r"(?P<year>[+-]\d{6}|\d{4})(?:-(?P<month>\d{2})(?:-(?P<day>\d{2}))?)?"
    r"(?:T(?P<hour>\d{2}):(?P<minute>\d{2})(?::(?P<second>\d{2})(?:\.(?P<fraction>\d+))?)?(?P<zone>Z|[+-]\d{2}:\d{2})?)?\Z",
    re.ASCII,
)
# What V8's fallback parser does with the same digits once the strict format fails (spaces
# around a date, a space before the time): a full date, read as LOCAL time unless a zone is
# given, even when there is no time. A padded `T` form is invalid in V8.
_LEGACY_ISO = re.compile(
    r"(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})"
    r"(?: (?P<hour>\d{2}):(?P<minute>\d{2})(?::(?P<second>\d{2})(?:\.(?P<fraction>\d+))?)?(?P<zone>Z|[+-]\d{2}:\d{2})?)?\Z",
    re.ASCII,
)
_JS_DATE_MAX_MS = 8.64e15


def _iso_fields(part: dict, *, local: bool, zone) -> _dt.datetime | None:
    """The instant an ISO-shaped match names, with V8's range rules, or None."""
    if part["year"] == "-000000":
        return None
    year, month, day = int(part["year"]), int(part["month"] or 1), int(part["day"] or 1)
    hour, minute, second = int(part["hour"] or 0), int(part["minute"] or 0), int(part["second"] or 0)
    millis = int((part["fraction"] or "0")[:3].ljust(3, "0"))
    # V8: month 1-12, any day 1-31 (rolling over past the month's end: 2026-02-31 is 3 March),
    # hour up to 24:00 exactly.
    if not (1 <= month <= 12 and 1 <= day <= 31 and hour <= 24 and minute <= 59 and second <= 59):
        return None
    if hour == 24 and (minute or second or (part["fraction"] and int(part["fraction"]))):
        return None
    offset = part["zone"]
    if offset == "Z":
        tz = _dt.timezone.utc
    elif offset:
        hours, minutes = int(offset[1:3]), int(offset[4:6])
        if hours > 23 or minutes > 59:
            return None
        tz = _dt.timezone((1 if offset[0] == "+" else -1) * _dt.timedelta(hours=hours, minutes=minutes))
    else:
        tz = zone if local else _dt.timezone.utc
    try:
        moment = _dt.datetime(year, month, 1, 0, minute, second, millis * 1000, tzinfo=tz)
        moment += _dt.timedelta(days=day - 1, hours=hour)
        return moment.astimezone(_dt.timezone.utc)
    except (ValueError, OverflowError):
        return None


def js_new_date(value: Any, *, local_zone: str | None = None, free_form: bool = True) -> _dt.datetime | None:
    """``new Date(value)`` as an aware UTC datetime (millisecond precision), or None for an
    Invalid Date. The one port of V8's Date parsing; golden-tested against Node
    (tests/test_js_date.py).

    - Numbers, booleans and null are epoch milliseconds (``Number(value)``). Beyond ±8.64e15
      is invalid. Valid JS instants past Python's years 1-9999 are clamped to datetime.min
      or max, so "in the future" and "in the past" checks still hold.
    - Strings in the ECMAScript format: a date alone is UTC, a date-time without an offset is
      local time (``local_zone``, default settings.TIME_ZONE, Node's TZ).
    - V8's fallback parser: a padded or space-separated ``YYYY-MM-DD[ HH:mm…]`` is local time,
      and a padded ``T`` form is invalid.
    - Other free-form text ("Nov 20 2026", "11/20/2026", lower-case ``t``/``z``) is read with
      dateutil as local time when ``free_form`` is true. That agrees with V8 for the common
      English forms. With ``free_form=False`` such text is refused instead, which is narrower
      than Node, and safe.
    - Known gaps, both refused where V8 guesses: ``-000000-…``, and ISO years beyond 9999.
    """
    from zoneinfo import ZoneInfo

    if value is None or isinstance(value, (bool, int, float)):
        ms = float(value or 0)
        if not math.isfinite(ms) or abs(ms) > _JS_DATE_MAX_MS:
            return None
        try:
            return from_epoch_ms(int(ms))
        except (OverflowError, ValueError):
            return _dt.datetime.max.replace(tzinfo=_dt.timezone.utc) if ms > 0 else _dt.datetime.min.replace(tzinfo=_dt.timezone.utc)
    if local_zone is None:
        from django.conf import settings

        local_zone = getattr(settings, "TIME_ZONE", "UTC")
    zone = ZoneInfo(local_zone)
    raw = js_string(value)
    match = _ISO_DATE.match(raw)
    if match:
        return _iso_fields(match.groupdict(), local=match["hour"] is not None, zone=zone)
    stripped = js_trim(raw)
    match = _LEGACY_ISO.match(stripped)
    if match:
        return _iso_fields(match.groupdict(), local=True, zone=zone)
    if _ISO_DATE.match(stripped):
        return None  # a padded T form: invalid in V8
    if not free_form or not re.search(r"[0-9]", stripped):
        return None
    # Text dateutil would read differently from V8 is refused: storing another date is worse
    # than refusing. That covers:
    # - non-ASCII digits (V8 refuses them);
    # - numeric-only text ("5", "12.5", "20261120"), where V8's legacy rules differ;
    # - "GMT+0200" or "UTC-1" offsets, which dateutil inverts (the POSIX sign);
    # - a T form without HH:mm ("2026-11-20T10"), which V8 refuses.
    if (any(ch.isdigit() and not ch.isascii() for ch in stripped)
            or re.fullmatch(r"[0-9.,\s]+", stripped)
            or re.search(r"(?i)\b(?:GMT|UTC)\s*[+-]", stripped)
            or (re.search(r"[0-9][Tt][0-9]", stripped) and not re.search(r"[0-9][Tt][0-9]{2}:[0-9]{2}", stripped))):
        return None
    try:
        from dateutil import parser as _dateutil

        parsed = _dateutil.parse(stripped, default=_dt.datetime(2001, 1, 1))
    except (ValueError, OverflowError):
        return None
    parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=zone)
    try:
        return truncate_to_ms(parsed.astimezone(_dt.timezone.utc))
    except (ValueError, OverflowError):
        return None


def js_date_parse(text: str, *, local_zone: str | None = None) -> _dt.datetime | None:
    """``new Date(String(text))``, as a UTC datetime or None. See :func:`js_new_date`."""
    return js_new_date(js_string(text), local_zone=local_zone)
