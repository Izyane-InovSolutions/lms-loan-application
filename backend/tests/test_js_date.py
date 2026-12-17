"""The one V8 `new Date(value)` port (core.security._js.js_new_date), against Node.

`js_date_golden.json` holds Node's own results, recorded once with provenance. The fixture half
needs no Node. When Node is installed, the recording is also checked against live Node, so
drift in either is caught.

Django must equal Node, except in two cases:
- It may REFUSE (None) a documented input that dateutil or Python would read differently from
  V8. It never returns a different date.
- ±8.64e15 ms, Python's year limit, is clamped to datetime.min or max.
"""
import datetime as dt
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from core.security._js import js_date_parse, js_new_date
from privacy import views as privacy_views
from tests.node_env import offline_env

GOLDEN = json.loads((Path(__file__).with_name("js_date_golden.json")).read_text(encoding="utf-8"))
CASES = [(case["input"], case["node"]) for case in GOLDEN["cases"]]
ROOT = Path(__file__).resolve().parents[2]
CLAMPED = {8.64e15, -8.64e15}
# V8's legacy guesses Django refuses in both modes (documented in js_new_date).
REFUSED_ALWAYS = {"-000000-01-01", "5", "12.5", "0", "Tue Mar 05 2024 10:00:00 GMT+0200"}
# Free-form text the privacy ledger refuses (free_form=False). Narrower than Node, and agreed.
REFUSED_STRICT = REFUSED_ALWAYS | {
    "2020-01-01T10:00:00z", "11/20/2026", "Nov 20 2026", "Jan 5 2020", "2026-11-20t10:00", "2026/11/20",
    "December 17, 1995 03:24:00", "2026-1-5", "1/2/2026 10:30 PM", "5 Jan 2020", "2020-01-05 10:00 +02:00",
    "2026-11-20T10:00:00+0200", "Sat, 21 Nov 2026 10:00:00 GMT",
}


def iso(moment):
    if moment is None:
        return None
    return moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def check(free_form, refused):
    wrong = []
    for value, node in CASES:
        got = js_new_date(value, local_zone="Africa/Lusaka", free_form=free_form)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value in CLAMPED:
            assert got in (dt.datetime.max.replace(tzinfo=dt.timezone.utc), dt.datetime.min.replace(tzinfo=dt.timezone.utc))
            continue
        if isinstance(value, str) and value in refused:
            if got is not None:
                wrong.append((value, iso(got), "expected a refusal"))
            continue
        if iso(got) != node:
            wrong.append((value, iso(got), node))
    return wrong


def test_free_form_mode_equals_node_or_refuses():
    assert check(True, REFUSED_ALWAYS) == []


def test_strict_mode_equals_node_or_refuses_free_form_text():
    assert check(False, REFUSED_STRICT) == []


def test_every_refusal_is_a_case_node_accepts():
    """The refusal lists name only real differences: if Node also refuses one, drop it."""
    node = dict((value, result) for value, result in CASES if isinstance(value, str))
    assert all(node[value] is not None for value in REFUSED_STRICT)


def test_callers_use_the_shared_parser():
    assert privacy_views.js_date("2026-11-20T10:00") == js_new_date("2026-11-20T10:00", free_form=False)
    assert privacy_views.js_date("Nov 20 2026") is None
    assert js_date_parse(" 2026-11-20 ", local_zone="Africa/Lusaka") == dt.datetime(2026, 11, 19, 22, tzinfo=dt.timezone.utc)
    assert js_date_parse(" 2026-11-20T10:00", local_zone="Africa/Lusaka") is None


def node_results(values):
    executable = shutil.which("node")
    if not executable:
        return None
    script = ("let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s)"
              ".map(v=>{const d=new Date(v);return Number.isNaN(d.getTime())?null:d.toISOString()})));")
    result = subprocess.run([executable, "--input-type=module", "-e", script], cwd=ROOT, input=json.dumps(values),
                            capture_output=True, text=True, encoding="utf-8", timeout=30,
                            env={**offline_env(), "TZ": "Africa/Lusaka"})
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_recording_still_matches_live_node():
    live = node_results([value for value, _ in CASES])
    if live is None:
        pytest.skip("Node not installed: the recorded fixture alone is checked")
    assert live == [node for _, node in CASES]
