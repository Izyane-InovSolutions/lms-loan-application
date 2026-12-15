"""Small helpers shared by the dashboard, overview and performance reports.

Postgres does the money arithmetic (numeric sums, exact); these turn its results into the
JSON numbers Node returns: `Number(value) || 0` on a numeric string is the double nearest to
the exact decimal, which is what `float(Decimal)` gives.
"""
import datetime as dt
import functools
import math

from core.roles import _locale_key
from core.security._js import truncate_to_ms
from applications.customer import vocabulary

DAY_MS = 24 * 60 * 60 * 1000
APPROVED_STATUSES = ["approved", "accepted", "disbursed"]

# Node never sets a session time zone, so its day buckets (date_trunc('day', ...)) follow the
# database's own default (Africa/Lusaka in backend/deploy/docker/compose.yaml). Django's connection
# runs in UTC; this is the server default it would otherwise have had.
DB_TIME_ZONE = "(SELECT reset_val FROM pg_settings WHERE name = 'TimeZone')"


def open_statuses():
    """OPEN_STATUSES (src/config/applications.js), in their order."""
    return [status for status, entry in vocabulary()["statuses"].items() if entry.get("open")]


def status_label(status):
    """statusLabel: no labels are registered on the server, so the default label."""
    return (vocabulary()["statuses"].get(status) or {}).get("label") or status


def as_int(value):
    """`Number(value) || 0` for a count."""
    if value is None:
        return 0
    number = float(value)
    return 0 if math.isnan(number) else int(number) if number.is_integer() else number


def as_number(value):
    """`Number(value) || 0` for a numeric (money, averages) result."""
    if value is None:
        return 0
    number = float(value)
    return 0 if math.isnan(number) or number == 0 else number


def optional_number(value):
    """`value === null ? null : Number(value)`."""
    return None if value is None else float(value)


def ms_before(moment, ms):
    """`new Date(moment.getTime() - ms)` (Date truncates fractional milliseconds toward zero)."""
    epoch = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
    total = (moment - epoch) // dt.timedelta(milliseconds=1) - ms
    return epoch + dt.timedelta(milliseconds=math.trunc(total))


def latest(*moments):
    found = [truncate_to_ms(moment) for moment in moments if moment is not None]
    return max(found) if found else None


def locale_compare(a, b):
    """String#localeCompare, as approximated for role names elsewhere (core.roles)."""
    left, right = _locale_key(a or ""), _locale_key(b or "")
    return -1 if left < right else 1 if left > right else 0


def js_sort(items, compare):
    """Array#sort with a comparator (stable, like V8's TimSort)."""
    return sorted(items, key=functools.cmp_to_key(compare))


def sign(number):
    return -1 if number < 0 else 1 if number > 0 else 0


def float_sum(values):
    """`values.reduce((total, value) => total + value, 0)`: Node adds the per-row figures as
    doubles, in order. Each figure is already the double of an exact numeric sum."""
    total = 0
    for value in values:
        total = total + value
    return total
