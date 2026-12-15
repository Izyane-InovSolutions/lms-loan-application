"""Lusaka reporting calendar against JS, including midnight, leap years and year rollover."""
import datetime as dt
import json
from pathlib import Path
import subprocess

import pytest

from core.json import dumps
from reports import periods
from tests import golden
from tests.node_env import offline_env

MODULE = "test_report_periods"


def test_reporting_calendar_matches_node():
    dates = ["2026-12-07T07:00:00Z", "2026-12-31T21:59:59Z", "2026-12-31T22:00:00Z", "2024-02-29T12:00:00Z", "2025-03-01T00:00:00Z", "2000-01-01T00:00:00Z"]
    keys = [*periods.QUICK, "month:2026-12", "month:2026-01", "month:2024-02", "month:1999-12", "month:2099-12", "month:2026-13", "today", ""]
    samples = [{"now": now, "key": key} for now in dates for key in keys]
    script = """
import {isPeriod,periodRange,periodDates,periodLabel,pastMonths} from './frontend/src/config/reportPeriods.js';
let input='';for await(const c of process.stdin)input+=c;
console.log(JSON.stringify(JSON.parse(input).map(({now,key})=>{const date=new Date(now),valid=isPeriod(key,date);return {valid,label:periodLabel(key),...(valid?{range:periodRange(key,date),dates:periodDates(key,date)}:{}),months:pastMonths(3,date)}})));
"""
    def run_node():
        result = subprocess.run([golden.node_executable(), "--input-type=module", "-e", script], cwd=Path(__file__).resolve().parents[2], env=offline_env(), input=json.dumps(samples), capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)
    found = golden.expectations(MODULE, "reporting-calendar", samples, run_node)
    actual = []
    for sample in samples:
        now, key = sample["now"], sample["key"]
        valid = periods.is_period(key, now)
        actual.append({"valid": valid, "label": periods.period_label(key), **({"range": periods.period_range(key, now), "dates": periods.period_dates(key, now)} if valid else {}), "months": periods.past_months(3, now)})
    actual = json.loads(dumps(actual))
    for source, _, expected in found:
        assert actual == expected, source


def test_report_normalization_asserts_dates_and_preserves_other_values(monkeypatch):
    import httpx
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "parity"))
    from harness.report_dates import checked
    response = httpx.Response(200, request=httpx.Request("GET", "http://test/api/v1/reports/branches"))
    response.elapsed = dt.timedelta(seconds=1)
    body = {"period": "30", "label": "30 days", "dates": periods.period_dates("30"), "totals": {"submitted": 7, "requested": 5000}}
    normalized = checked(body, response)
    assert normalized == {**body, "dates": "<report-dates:30>"}
    assert body["dates"] != normalized["dates"]
    with pytest.raises(AssertionError, match="Incorrect live report dates"):
        checked({**body, "dates": "1 Jan – 2 Jan 2000"}, response)
    with pytest.raises(AssertionError, match="Incorrect report period label"):
        checked({**body, "label": "Wrong period"}, response)
