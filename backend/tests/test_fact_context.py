"""Node golden checks for explanatory text, geocoding and identity masking."""
import itertools

from applications import fact_reasons as r, geo, identity
from applications.products import obj
from tests import golden

MODULE = "test_fact_context"


def test_unknown_fact_reasons_and_sources_match_node():
    documents = [[], [{"docType": "payslips", "createdAt": "2026-12-01T00:05:00Z"}], [{"docType": "payslips", "aiAnalysis": {"matchesExpectedType": False, "detectedType": "invoice"}}], [{"docType": "payslips", "aiAnalysis": {"matchesExpectedType": True, "legibility": "illegible"}}], [{"docType": "payslips", "aiAnalysis": {"matchesExpectedType": True, "legibility": "legible"}}]]
    samples = [{"application": {"loanType": form, "data": {"employmentInfo": {"occupation": occupation, "nationality": nationality}, "directorInfo": {"applicantNationality": nationality}}, "submittedAt": "2026-12-01T00:00:00Z", "checks": {"figures": {"netPay": {"byName": "Ada Officer"}}}}, "documents": docs, "facts": facts, "context": {"aiOn": ai, "crbProvider": ai}}
               for form, occupation, nationality, docs, facts, ai in itertools.product(("personal", "business"), ("Employed", "Self-employed"), ("Zambia", "Malawi"), documents, ({}, {"stated_income": None}, {"net_monthly_pay": 6000, "debt_to_income": .5, "collateral_value": 10000}), (False, True))]
    for source, _, expected in golden.expectations(MODULE, "fact-reasons-and-sources", samples, None, input_digest=True):
        for index, sample in enumerate(samples):
            assert {"details": r.fact_reason_details(sample["application"], sample["documents"], sample["facts"], sample["context"]), "sources": r.fact_sources(sample["application"], sample["facts"])} == expected[index], f"{index} ({source})"


def test_geocoder_result_refusals_and_optional_network_match_node(monkeypatch):
    samples = [{"application": {"loanType": "personal", "data": {"employmentInfo": {"residentialAddress": address}}}, "point": point, "mode": mode}
               for address, point, mode in itertools.product(("", "Home", "12 Main Road, Lusaka"), (None, {"latitude": -15.416666, "longitude": 28.283333, "accuracyMeters": 10}), ("off", "hit", "empty", "failed"))]
    for source, _, expected in golden.expectations(MODULE, "geocoder-address-distance", samples, None):
        for index, sample in enumerate(samples):
            monkeypatch.setenv("GEOCODER", "" if sample["mode"] == "off" else "nominatim")
            def response(path, params, sample=sample):
                if sample["mode"] == "failed":
                    raise RuntimeError("offline")
                if path == "reverse":
                    return {"display_name": "Kabulonga, Lusaka, Lusaka District, Zambia"}
                assert params == {"q": "12 Main Road, Lusaka", "limit": "1", "countrycodes": "zm"}
                return [] if sample["mode"] == "empty" else [{"lat": "-15.45", "lon": "28.3", "display_name": "Woodlands, Lusaka, Lusaka Province, Zambia"}]
            monkeypatch.setattr(geo, "nominatim", response)
            assert geo.address_distance(sample["application"], sample["point"]) == expected[index], f"{index} ({source})"


def test_identity_normalization_and_masking_match_node():
    values = [None, "", "123456/78/9", "+260 977 123 456", "0977-123-456", " ada@example.test ", "bad", "AB-123456"]
    actual = [[identity.normalise_id(value), identity.phone_key(value), identity.mask_email(value), identity.mask_phone(value), identity.mask_id(value)] for value in values]
    for source, _, expected in golden.expectations(MODULE, "identity-normalise-and-mask", values, None):
        assert actual == expected, source
