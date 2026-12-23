"""The explicit recovery of missing offer documents (recover_offer_documents), which replaces
Node's generation inside GET /applications/{id}: lists by default, generates only with
--apply, skips cases that have them, and is safe to run twice."""
import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from configuration.management.commands import recover_offer_documents as command
from db.models import Application


def case(reference, status):
    return str(Application.objects.create(reference=reference, submission_key=f"key-{reference}", loan_type="personal", status=status, applicant_email=f"{reference}@parity.test",
        applicant_name="Ada Banda", amount=5000, tenure=6, total_repayable=5600, monthly_instalment=933.33, state="offer", workflow_version=1, data={}).pk)


@pytest.fixture
def generated(monkeypatch):
    made = {}

    def documents_of(application_id):
        return {"offer_letter": {"unsigned": {"id": "doc"}}} if application_id in made else {}

    def ensure(application_id):
        made[application_id] = made.get(application_id, 0) + 1
        return documents_of(application_id)

    monkeypatch.setattr(command, "offer_documents_of", documents_of)
    monkeypatch.setattr(command, "ensure_offer_documents", ensure)
    return made


def run(*args):
    out = io.StringIO()
    call_command("recover_offer_documents", *args, stdout=out, stderr=io.StringIO())
    return out.getvalue()


@pytest.mark.django_db
def test_lists_without_changing_then_generates_once(generated):
    approved, accepted = case("LOS-2026-900001", "approved"), case("LOS-2026-900002", "accepted")
    case("LOS-2026-900003", "in_review")
    listing = run()
    assert "LOS-2026-900001 (approved)" in listing and "LOS-2026-900002 (accepted)" in listing and "900003" not in listing
    assert generated == {}
    assert "Generated documents for 2 case(s); 0 not generated." in run("--apply")
    assert generated == {approved: 1, accepted: 1}
    assert run("--apply") == "Every approved case has its offer documents.\n"
    assert generated == {approved: 1, accepted: 1}


@pytest.mark.django_db
def test_one_case_and_failures_are_reported(generated, monkeypatch):
    target = case("LOS-2026-900004", "disbursed")
    case("LOS-2026-900005", "approved")
    monkeypatch.setattr(command, "ensure_offer_documents", lambda application_id: (_ for _ in ()).throw(RuntimeError("template missing")))
    with pytest.raises(CommandError):
        run("--apply", "--id", target)
    with pytest.raises(CommandError):
        run("--id", "not-a-uuid")
