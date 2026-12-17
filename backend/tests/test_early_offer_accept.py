"""The signed early-offer success path (accept_through_early_offer), which the parity harness
can't reach: Node needs a lender offer document signed before approval on the approved terms.
The workflow move and stage-document lookups are stubbed; the consent row is real."""
import pytest

from applications import early_offer
from db.models import Application
from staff.db import fetch_all
from workflow import runtime

STATE = {"id": "offer", "type": "offer", "offer": {"onAccept": "accepted"}}
APPROVED = {"amount": 5000, "tenure": 6, "total": 5600}
DOCUMENT = {"id": "doc-1", "label": "Loan Offer", "kind": "loan_offer", "done": True}


def application():
    row = Application.objects.create(reference="LOS-2026-910001", submission_key="key-910001", loan_type="personal", status="approved", applicant_email="ada@parity.test",
        applicant_name="Ada Banda", amount=5000, tenure=6, total_repayable=5600, monthly_instalment=933.33, state="offer", workflow_version=1, data={})
    return {"id": str(row.pk), "status": "approved"}


def check_for(app, *, signed, meta=None):
    return {"application": app, "state": STATE, "document": DOCUMENT, "row": {"id": "doc-1", "meta": meta or {}}, "signedOn": signed,
        "approved": APPROVED, "matches": signed["amount"] == APPROVED["amount"] and signed["tenure"] == APPROVED["tenure"], "reason": None}


@pytest.fixture
def moves(monkeypatch):
    made = []

    def transition(app, target, *, expect_state, changes, event):
        made.append({"target": target, "expect": expect_state, "changes": changes, "event": event})
        return {"application": {**app, "status": target}, "target": target}

    monkeypatch.setattr(runtime, "system_transition", transition)
    return made


def consents(application_id):
    return fetch_all("SELECT type,granted,method,notice_version,captured_by FROM consents WHERE application_id=%s", [application_id])


@pytest.mark.django_db(transaction=True)
def test_matching_terms_accept_and_record_consent(monkeypatch, moves):
    app = application()
    monkeypatch.setattr(early_offer, "early_offer_check", lambda application_id: check_for(app, signed=dict(APPROVED)))
    result = early_offer.accept_through_early_offer(app["id"])
    assert result["target"] == "accepted" and result["document"] == DOCUMENT
    assert moves == [{"target": "accepted", "expect": "offer", "changes": {"accepted_at": moves[0]["changes"]["accepted_at"]},
        "event": {"type": "status", "message": "Offer accepted: the customer signed the Loan Offer on these terms", "visible_to_customer": True}}]
    assert consents(app["id"]) == [{"type": "offer", "granted": True, "method": "early_offer_signed", "notice_version": "offer:K5000x6m:total K5600:document doc-1", "captured_by": None}]


@pytest.mark.django_db(transaction=True)
def test_a_lost_race_records_nothing(monkeypatch):
    app = application()
    monkeypatch.setattr(early_offer, "early_offer_check", lambda application_id: check_for(app, signed=dict(APPROVED)))
    monkeypatch.setattr(runtime, "system_transition", lambda *args, **kwargs: None)
    assert early_offer.accept_through_early_offer(app["id"]) is None
    assert consents(app["id"]) == []


@pytest.mark.django_db(transaction=True)
def test_changed_terms_are_said_once_and_never_accept(monkeypatch, moves):
    app, said, meta = application(), [], {}
    monkeypatch.setattr(early_offer, "early_offer_check", lambda application_id: check_for(app, signed={"amount": 4000, "tenure": 6, "total": 4480}, meta=dict(meta)))
    monkeypatch.setattr(early_offer, "update_document_meta", lambda row, changes: meta.update(changes))
    monkeypatch.setattr(early_offer, "add_event", lambda **event: said.append(event["message"]))
    assert early_offer.accept_through_early_offer(app["id"]) is None
    assert early_offer.accept_through_early_offer(app["id"]) is None
    assert said == ["The signed Loan Offer was for K4,000 over 6 months (K4,480 to repay); the approval is K5,000 over 6 months (K5,600 to repay), so the offer goes out to accept as usual"]
    assert meta == {"offerCheck": "K5,000 over 6 months (K5,600 to repay)"}
    assert moves == [] and consents(app["id"]) == []


def test_no_check_means_nothing_to_accept(monkeypatch):
    monkeypatch.setattr(early_offer, "early_offer_check", lambda application_id: None)
    assert early_offer.accept_through_early_offer("00000000-0000-0000-0000-000000000000") is None
