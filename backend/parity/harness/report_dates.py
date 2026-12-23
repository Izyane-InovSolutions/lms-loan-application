"""Assert live report calendar labels before replacing only their clock-dependent spelling."""
import copy
import datetime as dt
import importlib.util

from . import config

_spec = importlib.util.spec_from_file_location("los_report_calendar", config.REPO_ROOT / "backend/reports/periods.py")
calendar = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(calendar)


def checked(body, response):
    if not response.request.url.path.startswith("/api/v1/reports/") or response.status_code != 200:
        return body
    after = dt.datetime.now(dt.timezone.utc)
    try:
        before = after - response.elapsed
    except RuntimeError:
        before = after
    body = copy.deepcopy(body)

    def walk(value):
        if isinstance(value, dict):
            if {"period", "label", "dates"} <= value.keys():
                period = value["period"]
                assert calendar.is_period(period, after), f"Invalid report period: {period!r}"
                assert value["label"] == calendar.period_label(period), f"Incorrect report period label: {value!r}"
                expected = [calendar.period_dates(period, before), calendar.period_dates(period, after)]
                assert value["dates"] in expected, f"Incorrect live report dates for {period!r}: {value['dates']!r}; expected {expected!r}"
                if value["dates"] is not None:
                    value["dates"] = f"<report-dates:{period}>"
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(body)
    return body
