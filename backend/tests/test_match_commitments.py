"""Approved fix #12 on the product-match preview: a negative commitment is refused."""
import pytest

from applications import matching
from core.http import HttpError


@pytest.mark.fixed("#12")
@pytest.mark.parametrize("value", [-5, "-5", "-0.01"])
def test_negative_commitments_are_refused(monkeypatch, value):
    monkeypatch.setattr(matching, "get_setting", lambda key: None)
    monkeypatch.setattr(matching, "build_loan_types", lambda raw: [{"key": "salary", "form": "personal"}])
    monkeypatch.setattr(matching, "build_products", lambda raw: pytest.fail("checked before any product lookup"))
    with pytest.raises(HttpError) as caught:
        matching.match_draft(None, "salary", {}, {"commitments": value})
    assert caught.value.status == 400
    assert caught.value.code == "invalid_amount"
