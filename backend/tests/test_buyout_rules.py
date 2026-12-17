"""The credit department's rules (loan_policy.py): who puts them in force, which version a case keeps, and switching
the feature on and off safely (activation.py)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from applications import activation, loan_policy, prescreen
from core.kv import kv
from core.middleware import PROBE_HEADER, probe_signature
from core.settings_store import get_setting, set_setting
from staff.db import execute, fetch_all, fetch_one, now
from .buyout_case import Person, blobs, bureau_account, declared, external, file_report, new_role, office, rows_of, set_policy, start_draft, submit, told  # noqa: F401
from .test_buyout_payments import ok, refused

pytestmark = pytest.mark.django_db
HERE = "/settings/loanPurposes"


def versions(status=None):
    return [row["version"] for row in fetch_all("SELECT version, status FROM loan_policy_versions ORDER BY version") if status in (None, row["status"])]


def save(person, **sections):
    return person.send(HERE, sections, method="put")


def decide(person, decision="approve", version=None, note="Credit committee, 16 December"):
    return person.send(f"{HERE}/versions/{version or versions('draft')[0]}/decision", {"decision": decision, "note": note})


def in_force(office, **sections):  # noqa: F811
    ok(save(office.admin, **sections))
    ok(decide(Person("admin")))


# --- drafts and approval ---------------------------------------------------


def test_rules_change_only_when_a_second_person_approves_them(office):  # noqa: F811
    ok(save(office.admin, buyouts={"maximumLoans": 3}, note="Fewer loans"))
    assert loan_policy.get_policy()["buyouts"]["maximumLoans"] == 5
    refused(decide(office.admin), 403, "four_eyes")
    refused(decide(Person("admin"), note=""), 400, "reason_required")
    assert decide(office.officer).status_code == 403
    second = Person("admin")
    view = ok(decide(second))
    assert view["loanPurposes"]["buyouts"]["maximumLoans"] == 3 and view["draft"] is None
    refused(decide(second, version=versions("current")[0]), 409, "stale")


def test_a_newer_draft_replaces_the_one_waiting_and_a_rejected_one_changes_nothing(office):  # noqa: F811
    ok(save(office.admin, buyouts={"maximumLoans": 3}))
    ok(save(Person("admin"), buyouts={"maximumLoans": 4}))
    assert len(versions("draft")) == len(versions("withdrawn")) == 1
    ok(decide(office.admin, "reject"))
    assert loan_policy.get_policy()["buyouts"]["maximumLoans"] == 5 and len(versions("rejected")) == 1


def test_the_starting_rules_can_be_approved_as_they_are_and_only_once(office):  # noqa: F811
    assert not activation.policy_check(loan_policy.get_policy())["ok"]
    ok(save(office.admin, buyouts={"maximumLoans": 5}, note="Agreed as they are"))
    refused(decide(office.admin), 403, "four_eyes")
    ok(decide(Person("admin")))
    assert activation.policy_check(loan_policy.get_policy())["ok"] and loan_policy.get_policy()["buyouts"]["maximumLoans"] == 5
    refused(save(office.admin, buyouts={"maximumLoans": 5}), 400, "unchanged")


@pytest.mark.parametrize("sections, words", [
    ({"purposes": {"EXTERNAL_LOAN_BUYOUT": {"products": ["nothing"]}}}, "loan products"), ({"purposes": {"EXTERNAL_LOAN_BUYOUT": {"approverRoles": ["customer"]}}}, "who approves"),
    ({"purposes": {"EXTERNAL_LOAN_BUYOUT": {"documents": ["One", "one"]}}}, "different documents"), ({"consolidation": {"minimumLoans": 9}}, "can’t need more loans"),
    ({"nonPerforming": {"treatment": {"written_off": "reject"}}}, "choose ignore"), ({"nonPerforming": {"products": {"nothing": {"written_off": "flag"}}}}, "Accounts by product"),
    ({"notices": {"topUpPaid": {"headline": "Paid", "body": "We paid {balance}"}}}, "can’t be filled in"), ({"notices": {"topUpPaid": {"headline": "Paid", "body": "{amount"}}}, "missing its pair"),
    ({"lms": {"loansMethod": "//elsewhere.test/loans"}}, "path on the LMS address"), ({"reminders": {"escalateToRoles": ["customer"]}}, "escalated to"), ({"settlements": {"confirmWithinDays": 0}}, "between 1 and 180")])
def test_rules_that_cant_work_are_refused_with_the_reason(office, sections, words):  # noqa: F811
    answer = save(office.admin, **sections)
    assert answer.status_code == 400 and words in answer.json()["message"], answer.content
    assert versions("draft") == []


def test_the_rules_dont_switch_anything_on(office):  # noqa: F811
    set_setting("loanPurposes", {"enabled": False})
    refused(save(office.admin, enabled=True, buyouts={"maximumLoans": 3}), 400, "invalid_input")
    in_force(office, buyouts={"maximumLoans": 3})
    assert loan_policy.switched_on() is False


def test_a_product_can_lose_its_own_rules(office):  # noqa: F811
    in_force(office, nonPerforming={"products": {"personal": {"written_off": "flag"}}})
    assert loan_policy.get_policy()["nonPerforming"]["products"] == {"personal": {"written_off": "flag"}}
    in_force(office, nonPerforming={"products": {}})
    assert loan_policy.get_policy()["nonPerforming"]["products"] == {}


# --- which version a case follows ------------------------------------------


def test_a_case_keeps_the_rules_it_was_filed_under(office):  # noqa: F811
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000")
    first = case.view()["rules"]
    in_force(office, buyouts={"maximumTopUp": 1000})
    later = office.external(external("Copper Bank", "CB-1001"), purpose="BUYOUT_WITH_TOPUP", amount=66000, income="40000")
    assert case.view()["rules"]["version"] == first["version"] != later.view()["rules"]["version"]
    ok(case.verified().to_approval().approve())  # K35,000 left over, as its own rules allow


def test_somebody_who_decides_cases_can_move_one_to_the_current_rules_with_a_reason(office):  # noqa: F811
    case = office.external(purpose="BUYOUT_WITH_TOPUP", amount=100000, income="40000").taken().verified()
    in_force(office, buyouts={"maximumTopUp": 1000})
    move = lambda person=office.officer, **body: person.send(case.path("/policy"), body)  # noqa: E731
    refused(move(), 400, "reason_required")
    assert move(office.verifier, reason="Committee asked for it").status_code == 403
    ok(move(reason="Committee asked for it"))
    refused(move(reason="Committee asked for it"), 409, "unchanged")
    refused(case.to_approval().approve(), 409, "top_up_limit")


def test_how_the_system_runs_follows_todays_rules_for_every_case(office):  # noqa: F811
    case = office.external()
    in_force(office, reminders={"staffAfterDays": 3}, lms={"bookBeforeTopUp": "never"}, buyouts={"maximumLoans": 3})
    policy = loan_policy.policy_of(case.id)
    assert (policy["reminders"]["staffAfterDays"], policy["lms"]["bookBeforeTopUp"], policy["buyouts"]["maximumLoans"]) == (3, "never", 5)


# --- what the rules do -----------------------------------------------------


def test_a_consolidation_needs_as_many_loans_as_the_rules_say(office):  # noqa: F811
    wanted = {"type": "LOAN_CONSOLIDATION", "loans": [external()]}
    refused(submit(purpose=wanted), 400, "loans_required")
    email = "joins@unit.test"
    loan = office.own_loan(email)
    both = office.file({"type": "LOAN_CONSOLIDATION", "loans": [external(), {"kind": "internal", "loanId": str(loan["id"])}]}, email=email, amount=85000, income="40000")
    assert [row["kind"] for row in both.buyouts] == ["external", "internal"]


def test_a_consolidation_gives_no_top_up_unless_the_rules_allow_it(office):  # noqa: F811
    loans = [external(settlement=30000), external("Copper Bank", "CB-1001", 30000)]
    case = office.external(*loans, purpose="LOAN_CONSOLIDATION", amount=80000, income="40000").verified().to_approval()
    refused(case.approve(), 409, "settlement_surplus")
    set_policy(consolidation={"allowTopUp": True})
    ok(case.under_current_rules().approve())


def test_there_is_a_limit_for_each_kind_of_loan(office):  # noqa: F811
    set_policy(buyouts={"maximumExternalLoans": 1})
    refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external(), external("Copper Bank", "CB-1001")]}), 400, "too_many_loans")


def test_a_purpose_can_name_who_approves_it(office):  # noqa: F811
    new_role("credit_manager", ["cases.work", "cases.decide"])
    set_policy(purposes={"EXTERNAL_LOAN_BUYOUT": {"approverRoles": ["credit_manager"]}})
    case = office.external().verified().to_approval()
    refused(case.approve(), 403, "approver_role")
    ok(office.external(external("Copper Bank", "CB-1001"), purpose="BUYOUT_WITH_TOPUP").verified().to_approval().approve())  # another purpose


def test_documents_the_rules_ask_for_must_come_with_each_loan(office):  # noqa: F811
    from .buyout_case import pdf
    set_policy(purposes={"EXTERNAL_LOAN_BUYOUT": {"documents": ["Loan agreement"]}})
    wanted = {"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external()]}
    assert "Loan agreement (Zambezi Bank)" in refused(submit(purpose=wanted), 400, "missing_documents")
    case = office.file(wanted, files={"buyout.0.quotation": pdf(), "buyout.0.support0": pdf()})
    assert "Loan agreement" in str(fetch_all("SELECT label FROM application_documents WHERE application_id=%s", [case.id]))


@pytest.mark.parametrize("treatment, code", [("ignore", None), ("flag", None), ("clear", "letter_missing"), ("letter", "letter_missing"), ("refuse", "account_refused")])
def test_each_treatment_of_an_account(office, treatment, code):  # noqa: F811
    """What a status means is the rules' to say. None of them declines anybody."""
    set_policy(nonPerforming={"treatment": {"written_off": treatment}})
    case = office.file(None, amount=5000, tenure=6).taken()
    file_report(case.id, [bureau_account()])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    holding = [need["code"] for need in case.view()["requirements"] if need["blocksApproval"]]
    assert holding == ([code] if code else [])
    answer = case.to_approval().approve()
    refused(answer, 409, "obligations_open") if code else ok(answer)
    assert case.row["status"] == ("pending_approval" if code else "approved")


def test_an_assessment_is_enough_for_some_accounts_and_not_where_a_letter_is_required(office):  # noqa: F811
    for treatment, enough in (("clear", True), ("letter", False)):
        set_policy(nonPerforming={"treatment": {"written_off": treatment}})
        case = office.file(None, amount=5000, tenure=6).taken()
        file_report(case.id, [bureau_account()])
        ok(office.officer.send(case.path("/non-performing-accounts")))
        ok(office.officer.send(case.path(f"/non-performing-accounts/{case.accounts[0]['id']}/assessment"), {"outcome": "acceptable", "note": "Repaid in full last year"}))
        assert case.needs() == ([] if enough else ["letter_missing"])


def test_one_product_can_treat_accounts_differently(office):  # noqa: F811
    set_policy(nonPerforming={"treatment": {"written_off": "clear"}, "products": {"personal": {"written_off": "flag"}}})
    case = office.file(None, amount=5000, tenure=6).taken()
    file_report(case.id, [bureau_account()])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    ok(case.to_approval().approve())


def test_an_account_in_arrears_is_delinquent_only_after_the_days_the_rules_give(office):  # noqa: F811
    set_policy(nonPerforming={"treatment": {"delinquent": "flag"}, "delinquentAfterDays": 60})
    case = office.file(None, amount=5000, tenure=6).taken()
    late = {"arrearAmount": 900, "worstArrear": 90}
    file_report(case.id, [bureau_account("CURRENT", 900, "201XXXX111", **late, arrearDays=59), bureau_account("CURRENT", 900, "202XXXX222", **late, arrearDays=60)])
    ok(office.officer.send(case.path("/non-performing-accounts")))
    assert [(row["account_reference"], row["category"]) for row in case.accounts] == [("202XXXX222", "delinquent")]


@pytest.mark.parametrize("rule, status", [("manual_review", "submitted"), ("as_usual", "declined")])
def test_the_automatic_decline_leaves_these_cases_to_an_officer_unless_the_rules_say_otherwise(office, monkeypatch, rule, status):  # noqa: F811
    set_policy(nonPerforming={"automaticDecline": rule})
    set_setting("prescreen", {**get_setting("prescreen"), "autoDecline": True})
    monkeypatch.setattr(prescreen, "evaluate_rules", lambda *args: {"outcome": "decline", "results": []})
    case, normal = office.clearance(amount=5000, tenure=6), office.file(None, amount=5000, tenure=6)
    for one in (case, normal):
        prescreen.run_prescreen(one.id)
    assert (case.row["status"], normal.row["status"]) == (status, "declined")
    kept = [row for row in rows_of("application_events", case.id, "id") if "kept for an officer" in row["message"]]
    assert len(kept) == (status == "submitted")


# --- the estimate ----------------------------------------------------------


def guess(client, token=None, **values):
    body = {"productId": "personal", "purpose": "BUYOUT_WITH_TOPUP", "amount": 100000, "tenure": 24, "income": "40000", "commitments": "3000", "loans": [external()], **values}
    return client.post("/api/v1/loan-purposes/estimate", data=json.dumps(body), content_type="application/json", **({"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}))


def test_the_estimate_gives_the_sums_the_page_shows_and_stores_nothing(office, client):  # noqa: F811
    found = ok(guess(client))
    assert (found["settlements"], found["netPayable"] + found["chargesTotal"], found["complete"], found["problem"]) == (65000, 35000, True, None)
    assert found["affordability"]["current"]["commitments"] == 3000 and found["affordability"]["projected"]["commitments"] == 0 and found["affordability"]["applied"] == "current"
    assert fetch_one("SELECT count(*)::int AS n FROM loan_buyouts")["n"] == 0
    short = ok(guess(client, amount=60000))
    assert short["problem"]["code"] == "settlement_shortfall" and short["smallestAmount"] >= 65000
    assert ok(guess(client, amount=short["smallestAmount"]))["problem"] is None


def test_the_estimate_reads_own_loans_only_for_whoever_they_belong_to(office, client):  # noqa: F811
    loan = office.own_loan("mine@unit.test")
    asked = {"purpose": "INTERNAL_LOAN_BUYOUT", "loans": [{"kind": "internal", "loanId": str(loan["id"])}], "amount": 20000}
    assert guess(client, **asked).status_code == 401
    assert ok(guess(client, start_draft("mine@unit.test"), **asked))["loans"][0]["repayment"] == 1764.58
    assert ok(guess(client, start_draft("other@unit.test"), **asked))["loans"] == []


@pytest.mark.parametrize("values, code", [({"purpose": "NORMAL_LOAN"}, "purpose_unavailable"), ({"amount": "much"}, "invalid_amount"), ({"tenure": 2.5}, "invalid_tenure"), ({"productId": "none"}, "purpose_unavailable")])
def test_the_estimate_refuses_what_makes_no_sense(office, client, values, code):  # noqa: F811
    refused(guess(client, **values), 400, code)


# --- switching it on and off -----------------------------------------------


class Edge:
    """The workspace's public address: every route goes to Django, except those another backend still answers."""

    def __init__(self, other=(), silent=()):
        edge = self
        self.other, self.silent, self.asked = other, silent, []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                edge.asked.append(self.path)
                mine = not any(part in self.path for part in edge.other)
                self.send_response(502 if any(part in self.path for part in edge.silent) else 204 if mine else 401)
                if mine:
                    self.send_header(PROBE_HEADER, probe_signature(self.headers[PROBE_HEADER]))
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()


@pytest.fixture
def edge(monkeypatch, office, settings):  # noqa: F811
    made = Edge()
    monkeypatch.setenv("LOS_PROBE_URL", made.url)
    settings.CELERY_TASK_ALWAYS_EAGER = True
    for key in (activation.BEAT_KEY, "los:obligations:rechecked"):
        kv.client.delete(key)
    set_setting("loanPurposes", {"enabled": False})
    yield made
    made.server.shutdown()
    made.server.server_close()


def switch(person, enabled=True, note="Go-live agreed on 16 December"):
    return person.send(f"{HERE}/activation", {"enabled": enabled, "note": note})


def failing(answer):
    return [entry["key"] for entry in answer.json()["checks"] if entry["blocking"] and not entry["ok"]]


def test_it_goes_on_only_once_every_check_passes(office, edge):  # noqa: F811
    first = switch(office.admin)
    refused(first, 409, "not_ready")
    assert failing(first) == ["policy"]  # nobody has approved the starting values
    assert loan_policy.switched_on() is False
    in_force(office, buyouts={"maximumLoans": 4})
    assert switch(office.officer).status_code == 403
    refused(switch(office.admin, note=""), 400, "reason_required")
    ok(switch(office.admin))
    assert loan_policy.switched_on() is True and len(edge.asked) == 2 * len(activation.probe_paths())
    refused(switch(office.admin), 409, "invalid_state")
    ok(switch(office.admin, False))
    assert loan_policy.switched_on() is False


@pytest.mark.parametrize("group", ["/applications/", "/admin/workflow", "/settings", "/reports", "/me", "/notifications"])
def test_one_route_answered_by_another_backend_keeps_it_off(office, edge, group):  # noqa: F811
    in_force(office, buyouts={"maximumLoans": 4})
    assert any(group in path for path in activation.probe_paths())
    edge.other = (group,)
    answer = switch(office.admin)
    refused(answer, 409, "not_ready")
    assert failing(answer) == ["routes"] and loan_policy.switched_on() is False


def test_a_route_that_cant_be_confirmed_keeps_it_off_too(office, edge):  # noqa: F811
    in_force(office, buyouts={"maximumLoans": 4})
    edge.silent = ("/reports",)
    assert failing(switch(office.admin)) == ["routes"]


def test_without_enough_people_or_database_checks_it_stays_off(office, edge):  # noqa: F811
    in_force(office, buyouts={"maximumLoans": 4})
    execute("ALTER TABLE applications DISABLE TRIGGER los_obligations_guard")
    execute("UPDATE users SET status='disabled' WHERE role IN ('verification_officer')")
    execute("UPDATE users SET status='disabled' WHERE role='admin' AND id<>%s", [office.admin.id])
    execute("UPDATE users SET status='disabled' WHERE role='loan_officer'")
    assert failing(switch(office.admin)) == ["people", "database"]


def test_without_a_worker_or_its_schedule_it_stays_off(office, edge, settings, monkeypatch):  # noqa: F811
    from celery import current_app
    in_force(office, buyouts={"maximumLoans": 4})
    settings.CELERY_TASK_ALWAYS_EAGER, answers = False, []
    monkeypatch.setattr(current_app.control, "ping", lambda timeout: answers)
    assert failing(switch(office.admin)) == ["worker", "schedule"]
    answers.append({"unit": {"ok": "pong"}})
    kv.client.set(activation.BEAT_KEY, '"2026-12-16T08:00:00.000Z"', ex=60)
    ok(switch(office.admin))


def test_node_running_the_daily_work_keeps_it_off(office, edge):  # noqa: F811
    in_force(office, buyouts={"maximumLoans": 4})
    key = f"los:cron:daily:{now().date().isoformat()}"
    kv.set(key, {"startedAt": "now"}, ex=60)
    try:
        assert failing(switch(office.admin)) == ["nodeJobs"]
    finally:
        kv.client.delete(key)


def test_another_backend_answering_later_suspends_it_and_tells_the_administrators(office, edge, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(activation, "notify_users", lambda ids, **values: sent.append((list(ids), values["title"])))
    case = office.file(None)
    set_policy()
    started = office.external()
    assert activation.recheck() is None and loan_policy.switched_on()
    edge.silent = ("/reports",)  # an edge that is down proves nothing
    assert activation.recheck() is None
    edge.other = ("/applications/",)
    assert "Another backend" in activation.recheck()
    assert loan_policy.switched_on() is False and office.admin.id in [str(id) for id in sent[0][0]]
    assert activation.recheck() is None and len(sent) == 1  # told once
    refused(submit(purpose={"type": "EXTERNAL_LOAN_BUYOUT", "loans": [external("Copper Bank", "CB-1001")]}), 400, "purpose_unavailable")
    refused(started.to_approval().approve(), 409, "obligations_open")  # one already filed is still guarded
    ok(case.to_approval().approve())  # and an ordinary loan goes on
    in_force(office, buyouts={"maximumLoans": 4})
    assert loan_policy.switched_on() is False  # approving rules doesn't lift it
    edge.other, edge.silent = (), ()
    ok(switch(office.admin))
    assert loan_policy.switched_on() is True


def test_only_a_signed_question_is_answered_before_the_route(client, office):  # noqa: F811
    nonce = "ab" * 16
    answer = client.get("/api/v1/applications", HTTP_X_LOS_PROBE=nonce)
    assert (answer.status_code, answer[PROBE_HEADER], answer.content) == (204, probe_signature(nonce), b"")
    for wrong in ("AB" * 16, "ab", "ab" * 16 + "\n"):
        assert client.get("/api/v1/applications", HTTP_X_LOS_PROBE=wrong).status_code == 401
    assert PROBE_HEADER not in client.get("/api/v1/applications").headers
