"""Frozen golden cases: Node is retired, so a case is checked against its recorded fixture only."""
import json

import pytest

from tests import golden


@pytest.fixture
def fixtures(tmp_path, monkeypatch):
    """A fixtures folder holding one module, ``frozen_demo``, recorded from Node."""
    def write(cases):
        data = {"format": golden.FORMAT, "module": "frozen_demo", "cases": cases,
                "provenance": {"source": "node", "nodeReferenceCommit": "6bf11c9", "nodeVersion": "v24.14.1"}}
        (tmp_path / "frozen_demo.json").write_text(json.dumps(data), encoding="utf-8")
        golden._fixture.cache_clear()
    monkeypatch.setattr(golden, "FIXTURES", tmp_path)
    monkeypatch.delenv(golden.OFFLINE_FLAG, raising=False)
    monkeypatch.delenv(golden.RECORD_FLAG, raising=False)
    yield write
    golden._fixture.cache_clear()


def test_a_frozen_case_is_checked_against_its_fixture_without_node(fixtures):
    fixtures([{"id": "sum", "input": {"a": 1}, "output": [2]}])
    found = golden.expectations("frozen_demo", "sum", {"a": 1}, None)
    assert [(source, output) for source, _, output in found] == [("fixture frozen_demo:sum", [2])]


def test_a_frozen_case_still_refuses_an_input_that_differs_from_the_recording(fixtures):
    fixtures([{"id": "sum", "input": {"a": 1}, "output": [2]}])
    with pytest.raises(AssertionError, match="differs from the recorded one"):
        golden.expectations("frozen_demo", "sum", {"a": 2}, None)


def test_recording_marks_a_frozen_case_and_still_checks_its_fixture(fixtures, monkeypatch, tmp_path):
    """Re-recording a module must not fail on its frozen cases: they are marked, never captured."""
    fixtures([{"id": "sum", "input": {"a": 1}, "output": [2]}])
    capture = tmp_path / "capture"
    capture.mkdir()
    monkeypatch.setenv(golden.RECORD_FLAG, "1")
    monkeypatch.setenv(golden.CAPTURE_DIR, str(capture))
    found = golden.expectations("frozen_demo", "sum", {"a": 1}, None)
    assert [(source, output) for source, _, output in found] == [("fixture frozen_demo:sum", [2])]
    lines = (capture / "frozen_demo.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [{"id": "sum", "frozen": True}]


def test_a_frozen_exporter_compares_the_recorded_files_without_running_the_script(fixtures):
    text = golden.committed("backend/pytest.ini")
    fixtures([{"id": "export", "input": {"script": "backend/retired-exporter.mjs"}, "output": {"backend/pytest.ini": text}}])
    golden.check_exporter("frozen_demo", "export", "backend/retired-exporter.mjs", frozen=True)


def test_a_frozen_exporter_fails_when_a_generated_file_drifts(fixtures):
    fixtures([{"id": "export", "input": {"script": "backend/retired-exporter.mjs"}, "output": {"backend/pytest.ini": "something else\n"}}])
    with pytest.raises(AssertionError, match="backend/pytest.ini differs"):
        golden.check_exporter("frozen_demo", "export", "backend/retired-exporter.mjs", frozen=True)


def test_re_recording_refuses_to_drop_a_recorded_case(tmp_path, monkeypatch):
    """A frozen case captures nothing when its module is re-recorded: the recorder must not drop it."""
    from tests.golden import record
    monkeypatch.setattr(record, "FIXTURES", tmp_path)
    (tmp_path / "mixed_demo.json").write_text(json.dumps({"cases": [{"id": "live"}, {"id": "frozen"}]}), encoding="utf-8")
    assert record.dropped_cases("mixed_demo", [{"id": "live"}]) == ["frozen"]
    assert record.dropped_cases("mixed_demo", [{"id": "live"}, {"id": "frozen"}, {"id": "new"}]) == []
    assert record.dropped_cases("new_demo", [{"id": "live"}]) == []


def _committed(tmp_path, cases, provenance=None):
    data = {"format": 1, "module": "mixed_demo", "cases": cases,
            "provenance": provenance or {"source": "node", "nodeReferenceCommit": "6bf11c9", "nodeVersion": "v24.14.1"}}
    (tmp_path / "mixed_demo.json").write_text(json.dumps(data), encoding="utf-8")


def test_re_recording_a_mixed_module_carries_its_frozen_cases_forward_unchanged(tmp_path, monkeypatch):
    from tests.golden import record
    monkeypatch.setattr(record, "FIXTURES", tmp_path)
    frozen = {"id": "frozen", "input": {"a": 1}, "output": ["from Node's api/"]}
    _committed(tmp_path, [{"id": "live", "input": {}, "output": "old"}, frozen])
    captured = [{"id": "live", "input": {}, "output": "new"}, {"id": "frozen", "frozen": True}]
    cases = record.carry_frozen("mixed_demo", captured)
    assert cases[0] == {"id": "live", "input": {}, "output": "new"}
    assert cases[1] == {**frozen, "frozenFrom": {"source": "node", "nodeReferenceCommit": "6bf11c9", "nodeVersion": "v24.14.1"}}
    assert record.dropped_cases("mixed_demo", cases) == []


def test_a_case_frozen_twice_keeps_the_provenance_it_was_recorded_with(tmp_path, monkeypatch):
    from tests.golden import record
    monkeypatch.setattr(record, "FIXTURES", tmp_path)
    original = {"source": "node", "nodeReferenceCommit": "6bf11c9", "nodeVersion": "v24.14.1"}
    carried = {"id": "frozen", "input": {}, "output": 1, "frozenFrom": original}
    _committed(tmp_path, [carried], {"source": "node", "nodeReferenceCommit": "later", "nodeVersion": "v26"})
    assert record.carry_frozen("mixed_demo", [{"id": "frozen", "frozen": True}]) == [carried]


def test_a_frozen_case_missing_from_the_committed_fixture_is_refused(tmp_path, monkeypatch):
    from tests.golden import record
    monkeypatch.setattr(record, "FIXTURES", tmp_path)
    _committed(tmp_path, [{"id": "live", "input": {}, "output": 1}])
    with pytest.raises(ValueError, match="frozen case 'gone' is not in fixtures/mixed_demo.json"):
        record.carry_frozen("mixed_demo", [{"id": "gone", "frozen": True}])
