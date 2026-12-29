"""What is built on buyouts and clearance letters: the report, the settings, the notifications people really get, a
person's data export and erasure, and answers that match the API documentation."""
import json

import pytest
from openapi_schema_validator import OAS30Validator

from applications import loan_policy
from core.contract import additions
from core.settings_store import get_public_setting, get_setting, set_setting
from staff.db import execute, fetch_all, fetch_one
from .buyout_case import Person, audits_of, blobs, bureau_account, day, declared, external, file_report, new_role, office, rows_of, set_policy, submit, told  # noqa: F401

pytestmark = pytest.mark.django_db


def ok(answer):
    assert answer.status_code == 200, answer.content
    return answer.json()


def documented(body, schema):
    """`body` is what the API documentation says this answer is, and nothing more."""
    errors = OAS30Validator({"$ref": f"#/components/schemas/{schema}", "components": additions()["components"]}).iter_errors(body)
    assert [(list(error.path), error.message[:200]) for error in errors] == []
    return body


# --- the report ------------------------------------------------------------


def counted(person, query="period=all"):
    report = documented(ok(person.read(f"/reports/obligations?{query}")), "ObligationsReport")
    return {entry["key"]: (entry["count"], entry["value"]) for entry in report["lists"] if entry["count"]}


def test_each_case_is_counted_where_it_stands(office):  # noqa: F811
    assert counted(office.admin) == {}
    email = "own@unit.test"
    loan = office.own_loan(email)
    submit(email, {"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}, amount=20000, files={})
    office.file(None, amount=5000, tenure=6)
    buyout = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000")
    letters = office.clearance(amount=5000, tenure=6)
    assert counted(office.admin) == {"internalBuyouts": (1, 0), "externalBuyouts": (1, 65000), "buyoutsWithTopUp": (1, 65000), "clearanceApplications": (1, 0), "reportedAccounts": (1, 0), "pendingVerification": (3, 65000)}
    ok(letters.judge_letter("REJECTED"))
    buyout.verified().accepted()
    now = counted(office.admin)
    assert (now["pendingVerification"], now["rejectedLetters"], now["outstandingSettlements"]) == ((1, 0), (1, 0), (1, 65000))
    payment = buyout.started()
    ok(office.checker.send(buyout.path(f"/settlements/{payment}/fail"), {"outcome": "failed", "reason": "Wrong branch code"}))
    assert counted(office.admin)["failedSettlements"] == (1, 65000)
    buyout.settle()
    now = counted(office.admin)
    assert "failedSettlements" not in now and "outstandingSettlements" not in now and "completedBuyouts" not in now  # paid, not yet reconciled
    ok(buyout.close())
    assert counted(office.admin)["completedBuyouts"] == (1, 65000)


def test_a_replaced_letter_isnt_counted_as_rejected(office):  # noqa: F811
    case = office.clearance(amount=5000, tenure=6)
    ok(case.judge_letter("REJECTED"))
    ok(case.applicant.upload(f"/me/applications/{case.id}/non-performing-accounts/{case.accounts[0]['id']}/letters", referenceNo="KF/2", issuedOn=day(-1), clearedOn=day(-2)))
    assert counted(office.admin) == {"clearanceApplications": (1, 0), "reportedAccounts": (1, 0), "pendingVerification": (1, 0)}


def test_waiting_to_be_verified_counts_what_is_really_waiting(office):  # noqa: F811
    """A loan taken off the case waits for nobody, and nor does a letter on a closed case."""
    released, letter, closed = office.external(), office.clearance(amount=5000, tenure=6), office.clearance(declared("Copper Bank", "2064567579"), amount=5000, tenure=6)
    execute("UPDATE loan_buyouts SET status='released' WHERE application_id=%s", [released.id])
    execute("UPDATE applications SET status='declined' WHERE id=%s", [closed.id])
    found = ok(office.admin.read("/reports/obligations?list=pendingVerification"))
    assert [row["id"] for row in found["cases"]] == [letter.id] and found["total"] == 1


def test_a_list_names_its_cases_and_only_those_the_viewer_could_open(office):  # noqa: F811
    here, elsewhere = office.external(), office.external(external("Other Bank", "OB-12345"))
    execute("UPDATE applications SET branch_id=CASE WHEN id=%s THEN 'lusaka' ELSE 'ndola' END", [here.id])
    report = documented(ok(office.admin.read("/reports/obligations?period=all&list=externalBuyouts")), "ObligationsReport")
    assert {entry["id"] for entry in report["cases"]} == {here.id, elsewhere.id} and report["list"] == "externalBuyouts"
    assert {"reference", "applicantName", "status", "amount", "submittedAt", "purpose", "purposeLabel", "settles"} <= set(report["cases"][0])
    verifier = Person("verification_officer", branch_id="lusaka")
    report = ok(verifier.read("/reports/obligations?period=all&list=externalBuyouts"))
    assert [entry["id"] for entry in report["cases"]] == [here.id] and counted(verifier)["externalBuyouts"][0] == 1


def test_the_report_keeps_to_its_period_lists_and_readers(office):  # noqa: F811
    case = office.external()
    execute("UPDATE applications SET submitted_at=now() - interval '400 days' WHERE id=%s", [case.id])
    assert counted(office.admin, "period=this-month") == {} and counted(office.admin)["externalBuyouts"][0] == 1
    assert office.admin.read("/reports/obligations?list=everything").status_code == 400
    assert office.admin.read("/reports/obligations?period=fortnight").status_code == 400
    assert Person(new_role("notes_only", ["applications.note"])).read("/reports/obligations").status_code == 403
    assert case.applicant.read("/reports/obligations").status_code == 403


# --- settings --------------------------------------------------------------


def test_an_administrator_sets_the_rules_and_the_change_is_recorded(office):  # noqa: F811
    answer = office.admin.send("/settings/loanPurposes", {"buyouts": {"maximumTopUp": 50000}, "clearanceLetters": {"validityDays": 60}}, method="put")
    ok(answer)
    assert loan_policy.get_policy()["buyouts"]["maximumTopUp"] is None  # a draft changes nothing
    [draft] = fetch_all("SELECT version FROM loan_policy_versions WHERE status='draft'")
    ok(Person("admin").send(f"/settings/loanPurposes/versions/{draft['version']}/decision", {"decision": "approve", "note": "Credit committee, 16 December"}))
    policy = loan_policy.get_policy()
    assert (policy["enabled"], policy["buyouts"]["maximumTopUp"], policy["buyouts"]["quotationDays"], policy["clearanceLetters"]["validityDays"]) == (True, 50000, 30, 60)
    shown = documented(ok(office.admin.read("/settings/loanPurposes")), "LoanPurposeSetting")
    assert shown["loanPurposes"] == {key: json.loads(json.dumps(policy[key])) for key in loan_policy.DEFAULTS} and shown["current"]["version"] == draft["version"]
    audits = {row["action"]: row for row in fetch_all("SELECT action, actor_id, detail FROM audit_log WHERE entity_id='loanPurposes'")}
    assert str(audits["settings.loan_policy_drafted"]["actor_id"]) == office.admin.id != str(audits["settings.loan_policy_approved"]["actor_id"])
    assert audits["settings.loan_policy_approved"]["detail"]["changes"]["buyouts.maximumTopUp"] == {"from": None, "to": 50000}
    refused = office.admin.send("/settings/loanPurposes", {"affordability": {"provisionalTreatment": "always"}}, method="put")
    assert refused.status_code == 400 and loan_policy.get_policy() == policy
    for person in (office.officer, office.verifier):
        assert person.send("/settings/loanPurposes", {"enabled": False}, method="put").status_code == 403
        assert person.read("/settings/loanPurposes").status_code == 403


def test_the_settings_page_answers_as_it_did(office):  # noqa: F811
    assert "loanPurposes" not in ok(office.admin.read("/settings"))
    assert get_public_setting("loanPurposes")["enabled"] is True  # it holds no secrets


def test_switching_it_off_keeps_the_checks_on_what_was_started(office):  # noqa: F811
    case = office.external().to_approval()
    set_setting("loanPurposes", {"enabled": False})
    assert case.approve().json()["code"] == "obligations_open"
    ok(case.verify())
    ok(case.approve())


# --- notifications ---------------------------------------------------------


def test_people_really_get_their_notifications(office, settings, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    settings.CELERY_TASK_ALWAYS_EAGER = True
    emails = []
    monkeypatch.setattr("accounts.emails.send_application_update_email", lambda to, **message: emails.append((to, message["headline"])))
    monkeypatch.setattr("accounts.sms.text_customer", lambda *args, **kwargs: None)
    case = office.clearance(amount=5000, tenure=6)
    with django_capture_on_commit_callbacks(execute=True):
        ok(case.applicant.upload(f"/me/applications/{case.id}/non-performing-accounts/{case.accounts[0]['id']}/letters", referenceNo="KF/2", issuedOn=day(-1), clearedOn=day(-2)))
    waiting = fetch_all("SELECT user_id, title, body FROM notifications WHERE type='verification_pending'")
    assert {str(row["user_id"]) for row in waiting} == {office.verifier.id, office.admin.id} and "Kafue Finance" in waiting[0]["body"]
    execute("UPDATE applications SET assigned_officer=%s WHERE id=%s", [office.officer.id, case.id])
    with django_capture_on_commit_callbacks(execute=True):
        ok(case.judge_letter("MORE_INFORMATION_REQUIRED"))
    assert emails == [(case.row["applicant_email"], "We need more about your clearance letter")]
    [row] = fetch_all("SELECT user_id, body FROM notifications WHERE type='verification_decided'")
    assert str(row["user_id"]) == office.officer.id and "more information required" in row["body"]
    assert fetch_one("SELECT count(*)::int AS n FROM error_reports")["n"] == 0


def test_each_thing_that_happens_is_told_to_those_it_concerns(office, told):  # noqa: F811
    """Every notification the brief asks for, in the order one case meets them."""
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000")
    ok(case.verify(decision="REJECTED", comments="Another customer's loan"))
    ok(case.applicant.upload(f"/me/applications/{case.id}/buyouts/{case.buyouts[0]['id']}/quotation", quotationIssuedOn=day()))
    case.verified().accepted()
    payment = case.started()
    ok(office.checker.send(case.path(f"/settlements/{payment}/fail"), {"outcome": "failed", "reason": "Wrong branch code"}))
    case.settle()
    case.settle("top_up")
    assert [message["headline"] for task, _, message in told if task == "customer_update"] == ["We couldn’t accept your settlement quotation", "Your settlement quotation is verified", "We are settling your loan",
        "A payment for your loan is delayed", "We are settling your loan", "Your loan has been settled", "Your top-up has been paid"]
    kinds = [message["type"] for task, _, message in told if task == "notify_staff"]
    assert {"verification_pending", "verification_decided", "settlement_pending", "settlement_problem", "settlement_confirmed"} == set(kinds)
    # Nobody is told of what they did themselves.
    confirmed = next(people for task, people, message in told if task == "notify_staff" and message["type"] == "settlement_pending")
    assert office.payer.user["id"] not in confirmed and office.checker.user["id"] in confirmed


# --- one person's data -----------------------------------------------------


def export(office, email):  # noqa: F811
    return ok(office.admin.read(f"/admin/data-requests/export?email={email}"))


def test_an_export_has_what_is_held_and_erasure_removes_it(office):  # noqa: F811
    case = office.clearance(amount=5000, tenure=6)
    email = case.row["applicant_email"]
    ok(case.judge_letter())
    execute("INSERT INTO loan_reapprovals (application_id, status, before, proposed, reason) VALUES (%s, 'superseded', '{}', '{}', 'Less was owed')", [case.id])
    execute("INSERT INTO lms_manual_bookings (application_id, status, lms_reference, booked_on, amount, decided_at) VALUES (%s, 'rejected', 'LN-1', current_date, 5000, now())", [case.id])
    execute("INSERT INTO obligation_reminders (application_id, kind) VALUES (%s, 'letters')", [case.id])
    held = export(office, email)["loanBuyouts"]
    assert set(held) == {"purposes", "nonPerformingAccounts", "clearanceLetters", "verifications", "affordability", "reapprovals", "lmsBookings", "reminders"} and held["nonPerformingAccounts"][0]["accountReference"] == "1064567579"
    plain = office.file(None, amount=5000, tenure=6)
    assert "loanBuyouts" not in export(office, plain.row["applicant_email"])
    ok(office.admin.send("/admin/data-requests/erase", {"email": email, "confirm": email}))
    for table in ("application_purposes", "non_performing_accounts", "clearance_letters", "obligation_reviews", "affordability_assessments", "loan_reapprovals", "lms_manual_bookings", "obligation_reminders"):
        assert fetch_one(f"SELECT count(*)::int AS n FROM {table}")["n"] == 0, table
    assert "1064567579" not in json.dumps([row["detail"] for row in fetch_all("SELECT detail FROM audit_log")])


def test_an_old_loan_removed_by_retention_leaves_the_buyouts_history(office):  # noqa: F811
    email = "kept@unit.test"
    loan = office.own_loan(email)
    case_id = ok(submit(email, {"type": "INTERNAL_LOAN_BUYOUT", "loans": [{"loanId": str(loan["id"])}]}, amount=20000, files={}))["id"]
    execute("DELETE FROM applications WHERE id=%s", [loan["id"]])
    [buyout] = rows_of("loan_buyouts", case_id)
    assert buyout["facility_application_id"] is None and buyout["account_reference"] == loan["reference"]


# --- the documentation -----------------------------------------------------


def test_the_answers_are_what_the_api_documentation_says(office):  # noqa: F811
    from django.test import Client
    documented(ok(Client().get("/api/v1/loan-purposes")), "LoanPurposes")
    email = "docs@unit.test"
    loan = office.own_loan(email)
    documented(ok(Person("customer", email=email).read("/own-loans")), "OwnLoans")
    case = office.external(external(), {**external("Copperbelt Credit", "CC-77001", 20000, 500)}, purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000")
    file_report(case.id, [bureau_account()])
    case.taken()
    ok(office.officer.send(case.path("/non-performing-accounts")))
    ok(office.officer.upload(case.path(f"/non-performing-accounts/{case.accounts[0]['id']}/letters"), referenceNo="KF/1", issuedOn=day(-3), clearedOn=day(-4), institution="Kafue Finance"))
    documented(case.view(), "ApplicationObligationsWithPurposes")
    documented(ok(case.applicant.read(f"/me/applications/{case.id}/obligations")), "MyObligations")
    ok(case.judge_letter())
    case.verified().accepted()
    case.settle(index=0)
    ok(case.close(index=0))
    failed = case.started(index=1)
    ok(office.checker.send(case.path(f"/settlements/{failed}/fail"), {"outcome": "failed", "reason": "Wrong branch code"}))
    case.settle(index=1)
    case.settle("top_up")
    documented(case.view(), "ApplicationObligationsWithPurposes")
    documented(ok(case.applicant.read(f"/me/applications/{case.id}/obligations")), "MyObligations")
    documented(ok(office.officer.read(case.path("/affordability"))), "AffordabilityPreview")
    plain = office.file(None, amount=5000, tenure=6)
    documented(plain.view(), "ApplicationObligationsWithPurposes")
    documented(ok(plain.applicant.read(f"/me/applications/{plain.id}/obligations")), "MyObligations")
    assert loan and get_setting("loanPurposes")
