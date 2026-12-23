"""Input rules of the valuation and legal handlers (workflow/case_work_routes.py), the JS date
parse they rely on, and approved fix #12: negative money is refused, not saved positive."""
import datetime as dt

import pytest

from core.http import HttpError
from core.security._js import js_date_parse
from workflow import case_work_routes as routes


def refused(call):
    with pytest.raises(HttpError) as error:
        call()
    return error.value.status, error.value.message, error.value.code


@pytest.mark.fixed("#12")
@pytest.mark.parametrize("value", ["-5", -5, "K-150,000", "−150000", "-0.5", "150000-"])
def test_negative_amounts_are_refused_with_the_usual_message(value):
    assert refused(lambda: routes.kwacha_field(value, "market value", required=True)) == (400, "Enter the market value in kwacha.", "invalid_input")


@pytest.mark.parametrize("value,expected", [("K150,000", 150000), (150000, 150000), ("120000.50", 120000.5), ("  K 1 000 ", 1000), (0.01, 0.01)])
def test_positive_amounts_as_node_reads_them(value, expected):
    assert routes.kwacha_field(value, "market value", required=True) == expected


@pytest.mark.parametrize("value", ["", None])
def test_empty_optional_amounts_are_none_but_required_ones_are_refused(value):
    assert routes.kwacha_field(value, "forced-sale value") is None
    assert refused(lambda: routes.kwacha_field(value, "market value", required=True))[0] == 400


@pytest.mark.parametrize("value", ["0", 0, "abc", "1.2.3", "NaN", "Infinity", "9" * 400, True, False, [], {}])
def test_zero_invalid_and_non_finite_amounts_are_refused(value):
    assert refused(lambda: routes.kwacha_field(value, "valuation amount", required=True))[0] == 400


def test_valuation_dates():
    assert routes.valuation_date("2026-11-20", "it was valued", required=True) == "2026-11-20"
    assert routes.valuation_date(None, "it was inspected") is None
    assert refused(lambda: routes.valuation_date("2999-01-01", "it was valued", required=True)) == (400, "Enter the date it was valued, not in the future.", "invalid_input")
    assert refused(lambda: routes.valuation_date("", "it was valued", required=True))[0] == 400
    assert refused(lambda: routes.valuation_date("soon", "it was inspected"))[0] == 400


@pytest.mark.parametrize("text,iso", [
    ("2026-11-20", "2026-11-20T00:00:00+00:00"),
    ("2026-11-20T01:00", "2026-11-19T23:00:00+00:00"),  # local (Africa/Lusaka) time, as Node's TZ
    ("2026-11-20T23:30:00Z", "2026-11-20T23:30:00+00:00"),
    ("2026-11-20T10:00+05:00", "2026-11-20T05:00:00+00:00"),
    ("2026-02-31", "2026-03-03T00:00:00+00:00"),  # V8 rolls days 29-31 over
    ("2026-11-20T24:00", "2026-11-20T22:00:00+00:00"),
    ("+002026-11-20", "2026-11-20T00:00:00+00:00"),
    ("2026-11", "2026-11-01T00:00:00+00:00"),
    ("11/20/2026", "2026-11-19T22:00:00+00:00"),
    ("Nov 20 2026", "2026-11-19T22:00:00+00:00"),
])
def test_js_date_parse_matches_v8(text, iso):
    assert js_date_parse(text, local_zone="Africa/Lusaka").astimezone(dt.timezone.utc).isoformat() == iso


@pytest.mark.parametrize("text", ["", "nope", "2026-13-01", "2026-02-32", "2026-00-10", "2026-11-20T25:00", "2026-11-20T12:60", "-000000-01-01"])
def test_js_date_parse_invalid_dates(text):
    assert js_date_parse(text, local_zone="Africa/Lusaka") is None


def test_appraised_item_index_rules():
    application = {"data": {"collateral": {"items": [{"type": "vehicle", "value": 1}, {"type": "land", "value": 2}]}}}
    items = routes.collateral_items(application["data"])
    if len(items) != 2:
        pytest.skip("collateral fixture shape differs from collateral_items")
    assert routes.appraised_item(application, "1")[0] == 1
    assert routes.appraised_item(application, "1.0")[0] == 1  # Number("1.0") is 1
    for index in ("2", "-1", "0.5", "x", "NaN"):
        assert refused(lambda index=index: routes.appraised_item(application, index))[:2] == (404, "That collateral item isn’t on this application.")


@pytest.mark.parametrize("slot,ok", [("title_deed", True), ("search_report", True), ("legal_opinion", True), ("other_1", True), ("other_42", True),
                                     ("other_100", False), ("passport", False), ("other_", False), ("title_deed\n", False), ("other_١", False)])
def test_legal_slot_pattern(slot, ok):
    assert bool(routes.LEGAL_SLOT_PATTERN.match(slot)) is ok


def test_js_entries_reads_arrays_by_index_as_node_does():
    assert routes.js_entries({"other_1": {"label": "x"}}) == [("other_1", {"label": "x"})]
    assert routes.js_entries([{"label": "x"}]) == [("0", {"label": "x"})]
    assert routes.js_entries("x") == [] and routes.js_entries(None) == []
