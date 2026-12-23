"""Shared Lusaka reporting calendar (src/config/reportPeriods.js); no Django dependency."""
import datetime as dt
import re

LUSAKA = dt.timezone(dt.timedelta(hours=2))
QUICK = {"this-month": "This month", "last-month": "Last month", "30": "30 days", "60": "60 days", "90": "90 days", "all": "All time"}
COMPARED_PERIODS = tuple(QUICK)
DEFAULT_PERIOD = "this-month"
MONTH = re.compile(r"month:([0-9]{4})-(0[1-9]|1[0-2])\Z")
SHORT_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept", "Oct", "Nov", "Dec")
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def instant(now=None):
    if now is None:
        return dt.datetime.now(dt.timezone.utc)
    if isinstance(now, str):
        now = dt.datetime.fromisoformat(now.replace("Z", "+00:00"))
    return now.replace(tzinfo=dt.timezone.utc) if now.tzinfo is None else now


def today(now=None):
    return instant(now).astimezone(LUSAKA).date()


def midnight(year, month, day=1):
    year, month = divmod(year * 12 + month - 1, 12)
    return (dt.datetime(year, month + 1, 1, tzinfo=LUSAKA) + dt.timedelta(days=day - 1)).astimezone(dt.timezone.utc)


def is_period(key, now=None):
    if not isinstance(key, str):
        return False
    if key in QUICK:
        return True
    match = MONTH.fullmatch(key)
    if not match:
        return False
    current = today(now)
    year, month = int(match[1]), int(match[2])
    return year >= 2000 and year * 12 + month <= current.year * 12 + current.month


def period_range(key, now=None):
    date = today(now)
    tomorrow = midnight(date.year, date.month, date.day + 1)
    if key == "all":
        return {"from": None, "to": None}
    if key == "this-month":
        start, end = midnight(date.year, date.month), tomorrow
    elif key == "last-month":
        start, end = midnight(date.year, date.month - 1), midnight(date.year, date.month)
    elif isinstance(key, str) and (match := MONTH.fullmatch(key)):
        year, month = int(match[1]), int(match[2])
        start, end = midnight(year, month), min(midnight(year, month + 1), tomorrow)
    else:
        start, end = midnight(date.year, date.month, date.day - (int(key) - 1)), tomorrow
    return {"from": start, "to": end}


def day_label(value, with_year):
    day = value.astimezone(LUSAKA).date()
    return f"{day.day} {SHORT_MONTHS[day.month - 1]}" + (f" {day.year}" if with_year else "")


def period_dates(key, now=None):
    interval = period_range(key, now)
    if interval["from"] is None:
        return None
    last = interval["to"] - dt.timedelta(days=1)
    same_year = interval["from"].astimezone(LUSAKA).year == last.astimezone(LUSAKA).year
    return day_label(interval["from"], not same_year) + " – " + day_label(last, True)


def period_label(key):
    if isinstance(key, str) and key in QUICK:
        return QUICK[key]
    match = MONTH.fullmatch(key) if isinstance(key, str) else None
    return f"{MONTH_NAMES[int(match[2]) - 1]} {int(match[1])}" if match else key


def past_months(count=24, now=None):
    date = today(now)
    result = []
    for index in range(max(0, int(count))):
        year, month = divmod(date.year * 12 + date.month - 2 - index, 12)
        key = f"month:{year:04}-{month + 1:02}"
        result.append([key, period_label(key)])
    return result
