"""What stays true when two things happen at once, when a worker is given a run twice or loses it, and when somebody
at a database prompt tries to change what was decided (docs/integrations/INTEGRITY.md).

The tests marked `race` commit, on connections of their own, as two requests or two workers would. The other system
is tests/integration_case.py's Provider."""
import threading
import time
import uuid

import pytest
from django.db import IntegrityError, connection, transaction

from applications import submission
from integrations import sources, sync
from integrations.categories import CATEGORIES
from integrations.models import ApplicationConfiguration, Change, Mapping, Record, RecordVersion, SyncRun, SyncState
from staff.db import execute, fetch_all, fetch_one
from ._integration_servers import Reply
from .buyout_case import blobs, submit  # noqa: F401
from .integration_case import PRICES, Colleague, desk, key, ok, product, provider, refused, versions_of  # noqa: F401
from .test_buyout_security import quiet  # noqa: F401
from .test_draft_concurrency import together

race = pytest.mark.django_db(transaction=True)


def published(desk, *categories):
    id = desk.connect()
    desk.publish(id, *categories)
    return id


def filed(**options):
    answer = submit(amount=20000, tenure=12, **options)
    assert answer.status_code == 200, answer.content
    return answer.json()["id"]


def refuses(name, sql, params=()):
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        execute(sql, list(params))
    assert caught.value.__cause__.diag.constraint_name == name


def kept(desk, case):
    return ok(desk.maker.read(f"/applications/{case}/configuration"))


# --- asking for a run --------------------------------------------------------


@pytest.mark.django_db
def test_one_synchronisation_at_a_time_for_each_category(desk):
    id = published(desk, "loan_products", "interest_rates")
    first = ok(desk.ask(id, "loan_products"))
    answer = desk.ask(id, "loan_products", "full")
    refused(answer, 409, "sync_in_progress")
    assert answer.json()["runId"] == first["id"]
    ok(desk.ask(id, "interest_rates"))  # another category has its own
    sync.run(first["id"])
    ok(desk.ask(id, "loan_products"))  # and once it has finished, it can be asked for again


@pytest.mark.django_db
def test_a_request_key_gives_back_the_run_it_made_and_nothing_else(desk):
    id, request_key = published(desk, "loan_products", "interest_rates"), key()
    first = ok(desk.ask(id, "loan_products", requestKey=request_key))
    assert ok(desk.ask(id, "loan_products", requestKey=request_key))["id"] == first["id"]
    sync.run(first["id"])
    assert ok(desk.ask(id, "loan_products", requestKey=request_key))["id"] == first["id"]  # finished: still that one, not another
    refused(desk.ask(id, "interest_rates", requestKey=request_key), 409, "request_key_reused")
    refused(desk.ask(id, "loan_products", "single", externalId="101", requestKey=request_key), 409, "request_key_reused")
    assert SyncRun.objects.count() == 1


@pytest.mark.django_db
def test_a_cancelled_run_writes_nothing(desk):
    id = published(desk, "loan_products")
    made = ok(desk.ask(id, "loan_products"))
    ok(desk.maker.send(f"/integrations/syncs/{made['id']}/cancellation"))
    assert sync.run(made["id"]) is None and not Record.objects.filter(category="loan_products").exists()
    refused(desk.maker.send(f"/integrations/syncs/{made['id']}/cancellation"), 409, "stale")
    assert ok(desk.maker.read(f"/integrations/syncs/{made['id']}"))["sync"]["status"] == "cancelled"
    assert ok(desk.ask(id, "loan_products"))["id"] != made["id"]  # it no longer holds the category


# --- carrying it out ---------------------------------------------------------------


@pytest.mark.django_db
def test_a_run_delivered_twice_is_carried_out_once(desk):
    id = published(desk, "loan_products")
    made = ok(desk.ask(id, "loan_products"))
    assert sync.run(made["id"]) == "succeeded"
    assert sync.run(made["id"]) is None  # the same message again, or a second worker
    assert versions_of("loan_products") == [(1, "pending")] and SyncRun.objects.get(id=made["id"]).attempt == 1
    assert fetch_one("SELECT count(*)::int AS n FROM audit_log WHERE action='integrations.sync_finished' AND entity_id=%s", [made["id"]])["n"] == 1


@pytest.mark.django_db
@pytest.mark.parametrize("when", ["while it retrieves", "before it writes"])
def test_a_worker_that_lost_its_run_writes_nothing(desk, monkeypatch, when):
    """Its heartbeat went quiet, so the run was given to another worker (sync.recover)."""
    id = published(desk, "loan_products")
    desk.provider.lists["products"] += [product("102", "PL02"), product("103", "PL03")]  # two pages
    made, other = ok(desk.ask(id, "loan_products")), uuid.uuid4()

    def taken():
        SyncRun.objects.filter(id=made["id"]).update(lease=other)

    if when == "while it retrieves":
        normalise = sync.normalise
        monkeypatch.setattr(sync, "normalise", lambda *args: (taken(), normalise(*args))[1])
    else:
        retrieve = sync.retrieve
        monkeypatch.setattr(sync, "retrieve", lambda *args: (retrieve(*args), taken())[0])
    assert sync.run(made["id"]) is None
    run = SyncRun.objects.get(id=made["id"])
    assert (run.status, run.lease) == ("running", other)  # the other worker's to finish
    assert not Record.objects.filter(category="loan_products").exists() and not RecordVersion.objects.exists()
    assert SyncState.objects.get(connection_id=id, category="loan_products").last_success_at is None


@pytest.mark.django_db
def test_a_connection_changed_while_a_run_was_retrieving_is_tried_again(desk, monkeypatch):
    id = published(desk, "loan_products")
    made = ok(desk.ask(id, "loan_products"))
    retrieve = sync.retrieve

    def changed(*args):
        found = retrieve(*args)
        ok(desk.maker.send(f"/integrations/connections/{id}", {"testPath": "/v1/ping?changed=1"}, method="patch"))
        return found

    monkeypatch.setattr(sync, "retrieve", changed)
    assert sync.run(made["id"]) == "retrying"
    run = SyncRun.objects.get(id=made["id"])
    assert run.error_code in ("changed_meanwhile", "not_in_service") and not Record.objects.filter(category="loan_products").exists()


@pytest.mark.django_db
def test_too_many_products_leaving_at_once_need_somebody_to_say_so(desk):
    desk.provider.lists["products"] = [product(str(number), f"PL{number}") for number in range(101, 106)]
    id = published(desk, "loan_products")
    assert desk.sync(id, "loan_products")["status"] == "succeeded"
    desk.provider.lists["products"] = [product("101", "PL101")] + [product(str(number), f"PL{number}", state="CLOSED", rev=2) for number in range(102, 106)]
    run = desk.sync(id, "loan_products")
    assert (run["status"], run["errorCode"]) == ("failed", "too_many_losses") and not Record.objects.filter(status="discontinued").exists()
    refused(Colleague("integration_officer").send("/integrations/syncs", {"connectionId": id, "category": "loan_products", "acceptLosses": True}), 403, "forbidden")
    run = desk.sync(id, "loan_products", acceptLosses=True)
    assert run["status"] == "succeeded" and run["counts"]["discontinued"] == 4 and Record.objects.filter(status="discontinued").count() == 4


@pytest.mark.django_db
def test_an_empty_list_can_be_accepted_by_somebody_who_may_approve(desk):
    id = desk.external("loan_products")
    desk.provider.lists["products"] = []
    assert desk.sync(id, "loan_products")["errorCode"] == "empty_answer"
    run = desk.sync(id, "loan_products", acceptLosses=True)
    assert run["status"] == "succeeded" and run["counts"]["missing"] + run["counts"]["discontinued"] == 1


# --- what the database refuses -----------------------------------------------------


@pytest.mark.django_db
def test_the_database_never_changes_what_was_decided(desk, blobs):  # noqa: F811
    id = desk.external(*PRICES)
    case = filed()
    approved = RecordVersion.objects.filter(status="approved").first()
    for sql in ("UPDATE configuration_record_versions SET values='{}' WHERE id=%s", "UPDATE configuration_record_versions SET status='rejected' WHERE id=%s",
                "UPDATE configuration_record_versions SET decision_note='Changed later' WHERE id=%s", "DELETE FROM configuration_record_versions WHERE id=%s"):
        refuses("los_configuration_fixed", sql, [approved.id])
    decided = Change.objects.filter(status="applied").first()
    for sql in ("UPDATE integration_changes SET status='pending' WHERE id=%s", "UPDATE integration_changes SET payload='{}' WHERE id=%s", "DELETE FROM integration_changes WHERE id=%s"):
        refuses("los_configuration_fixed", sql, [decided.id])
    mapping = Mapping.objects.filter(status="active").first()
    refuses("los_configuration_fixed", "UPDATE integration_mappings SET fields='[]' WHERE id=%s", [mapping.id])
    refuses("los_configuration_fixed", "DELETE FROM integration_mappings WHERE id=%s", [mapping.id])
    row = ApplicationConfiguration.objects.get(application_id=case)
    refuses("los_configuration_fixed", "UPDATE configuration_snapshots SET content='{}' WHERE id=%s", [row.snapshot_id])
    with pytest.raises(IntegrityError, match="snapshot"), transaction.atomic():
        execute("SET CONSTRAINTS ALL IMMEDIATE")  # Django's foreign keys are checked at commit
        execute("DELETE FROM configuration_snapshots WHERE id=%s", [row.snapshot_id])  # an application still keeps it
    execute("SET CONSTRAINTS ALL DEFERRED")
    refuses("los_added_only", "UPDATE application_configurations SET pinned=false WHERE id=%s", [row.id])
    refuses("los_added_only", "DELETE FROM application_configurations WHERE id=%s", [row.id])
    # What is still to be decided can be decided, by the LOS or anybody else, but nothing else about it changes.
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    desk.sync(id, "interest_rates")
    waiting = RecordVersion.objects.get(status="pending")
    refuses("los_configuration_fixed", "UPDATE configuration_record_versions SET values='{}' WHERE id=%s", [waiting.id])
    execute("UPDATE configuration_record_versions SET status='rejected', decided_by_name='At a prompt' WHERE id=%s", [waiting.id])
    assert ok(desk.maker.read(f"/applications/{case}/configuration"))["product"]["interestRate"] == 0.025


@pytest.mark.django_db
def test_a_version_decided_once_cant_be_decided_again(desk):
    id = published(desk, "loan_products")
    desk.sync(id, "loan_products")
    ok(desk.match("loan_products", internalKey="personal"))
    [version] = desk.pending()
    ok(desk.checker.send("/integrations/versions/decisions", {"versionIds": [version["id"]], "decision": "approve", "note": "Compared"}))
    for decision in ("approve", "reject"):
        refused(desk.checker.send("/integrations/versions/decisions", {"versionIds": [version["id"]], "decision": decision, "note": "Again"}), 409, "stale")
    assert versions_of("loan_products") == [(1, "approved")]


# --- at the same moment --------------------------------------------------------------


@race
@pytest.mark.parametrize("same_key", [False, True], ids=["several people", "the same request again"])
def test_asked_for_at_the_same_moment_one_synchronisation_is_queued(desk, quiet, same_key):  # noqa: F811
    id = published(desk, "loan_products")
    people, request_key = [Colleague("admin") for _ in range(5)], key()
    answers = together([lambda person=person: person.send("/integrations/syncs", {"connectionId": id, "category": "loan_products", **({"requestKey": request_key} if same_key else {})}) for person in people])
    assert SyncRun.objects.count() == 1
    if same_key:
        assert [answer.status_code for answer in answers] == [200] * 5 and len({answer.json()["id"] for answer in answers}) == 1
    else:
        assert sorted(answer.status_code for answer in answers) == [200, 409, 409, 409, 409]
        assert {answer.json()["code"] for answer in answers if answer.status_code == 409} == {"sync_in_progress"}


@race
def test_two_workers_given_one_run_carry_it_out_once(desk, quiet):  # noqa: F811
    id = published(desk, "loan_products")
    made = ok(desk.ask(id, "loan_products"))
    outcomes = together([lambda: sync.run(made["id"]) for _ in range(4)])
    assert sorted(outcomes, key=str) == [None, None, None, "succeeded"]
    assert versions_of("loan_products") == [(1, "pending")] and Record.objects.filter(category="loan_products").count() == 1


@race
def test_a_decision_and_a_synchronisation_at_the_same_moment(desk, quiet):  # noqa: F811
    """The run files the source's next version while somebody approves the one before: one goes first, entirely."""
    id = published(desk, "interest_rates")
    desk.sync(id, "interest_rates")
    ok(desk.match("interest_rates", internalKey="personal"))
    [version] = desk.pending()
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    made = ok(desk.ask(id, "interest_rates"))
    decided, outcome = together([lambda: desk.checker.send("/integrations/versions/decisions", {"versionIds": [version["id"]], "decision": "approve", "note": "Compared"}), lambda: sync.run(made["id"])])
    assert outcome == "succeeded"
    if decided.status_code == 200:
        assert versions_of("interest_rates") == [(1, "approved"), (2, "pending")]
    else:
        refused(decided, 409, "stale")
        assert versions_of("interest_rates") == [(1, "replaced"), (2, "pending")]


def holding(monkeypatch, module, name):
    """Stops whoever calls module.name just after it returns, inside its transaction, until `release` is set."""
    reached, release, real = threading.Event(), threading.Event(), getattr(module, name)

    def held(*args, **kwargs):
        result = real(*args, **kwargs)
        reached.set()
        assert release.wait(60)
        return result

    monkeypatch.setattr(module, name, held)
    return reached, release


def started(job):
    def run():
        try:
            answers.append(job())
        finally:
            connection.close()
    answers = []
    thread = threading.Thread(target=run)
    thread.start()
    return thread, answers


@race
@pytest.mark.parametrize("first", ["the case", "the switch"])
def test_a_case_filed_while_the_source_changes_keeps_what_it_was_checked_against(desk, blobs, quiet, monkeypatch, first):  # noqa: F811
    """Each waits for the other's transaction (snapshots.capture and pin_existing take the same table's locks), and the
    case ends up with what it was checked against when it was filed, never with a mixture."""
    id = desk.connect()
    desk.ready(id, *PRICES)
    proposal, ours = desk.switch(id, *PRICES), desk.offered()
    reached, release = holding(monkeypatch, submission, "capture") if first == "the case" else holding(monkeypatch, sources, "pin_existing")
    jobs = {"the case": lambda: submit(amount=20000, tenure=12), "the switch": lambda: desk.agree(proposal)}
    later = "the switch" if first == "the case" else "the case"
    one, one_answer = started(jobs[first])
    assert reached.wait(60)
    other, other_answer = started(jobs[later])
    time.sleep(1.5)
    assert other.is_alive()  # waiting for the first one's transaction
    release.set()
    for thread in (one, other):
        thread.join(120)
    answers = {first: one_answer[0], later: other_answer[0]}
    assert answers["the case"].status_code == 200, answers["the case"].content
    case = answers["the case"].json()["id"]
    configuration = kept(desk, case)
    assert not configuration["followsToday"] and configuration["product"]["interestRate"] == ours["interestRate"] and configuration["product"]["maxAmount"] == ours["maxAmount"]
    assert [entry["reason"] for entry in configuration["history"]] == (["switched", "submitted"] if first == "the case" else ["submitted"])
    assert desk.offered()["interestRate"] == 0.025  # and the next one is offered the LMS's


def one_after_the_other(first_job, second_job, reached, release):
    """Starts the first, waits until it is held inside its transaction, starts the second, and lets the first go."""
    one, one_answer = started(first_job)
    assert reached.wait(60)
    other, other_answer = started(second_job)
    time.sleep(1.5)
    waited = other.is_alive()
    release.set()
    for thread in (one, other):
        thread.join(120)
    return one_answer[0], other_answer[0], waited


@race
@pytest.mark.parametrize("first", ["the run", "the switch"])
def test_a_synchronisation_while_the_source_changes_never_puts_in_force_what_nobody_approved(desk, quiet, monkeypatch, first):  # noqa: F811
    """A run's write and a switch's approval take the same lock (sync.hold), so one waits for the other. If the switch
    goes first, it is applied, and the version the run brings waits for approval. If the run goes first, the switch's
    checks, run again inside its approval, find that version waiting and refuse: the source stays as it was until
    somebody decides it. Either way, only what was approved is ever offered."""
    id = desk.connect()
    desk.ready(id, *PRICES)
    proposal, ours = ok(desk.switch(id, *PRICES)), desk.offered()["interestRate"]
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    made = ok(desk.ask(id, "interest_rates"))

    def approve_the_switch():
        return desk.checker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Read and compared"})
    jobs = {"the run": lambda: sync.run(made["id"]), "the switch": approve_the_switch}
    reached, release = holding(monkeypatch, sync.Intake, "take") if first == "the run" else holding(monkeypatch, sources, "pin_existing")
    one, other, waited = one_after_the_other(jobs[first], jobs["the switch" if first == "the run" else "the run"], reached, release)
    assert waited  # the second waited for the first one's transaction
    outcome, decided = (one, other) if first == "the run" else (other, one)
    assert outcome == "succeeded" and versions_of("interest_rates") == [(1, "approved"), (2, "pending")]
    source = ok(desk.maker.read("/integrations/sources/interest_rates"))
    if first == "the switch":
        assert ok(decided)["status"] == "applied" and (source["source"], source["connection"]["id"]) == ("external", id)
        assert desk.offered()["interestRate"] == 0.025  # the approved version, not the one waiting
    else:
        refused(decided, 409, "not_ready")
        assert source["source"] == "internal" and desk.offered()["interestRate"] == ours  # still the LOS's own
        desk.approve("interest_rates")
        assert ok(approve_the_switch())["status"] == "applied" and desk.offered()["interestRate"] == 0.03  # the proposal waited, and goes through once nothing is


@race
@pytest.mark.parametrize("first", ["the run", "the case"])
def test_a_case_filed_while_a_synchronisation_activates_a_new_rate_keeps_the_rate_it_was_checked_against(desk, blobs, quiet, monkeypatch, first):  # noqa: F811
    """With activation `automatic`, a run puts a new rate in force as it writes. A case being filed at that moment
    keeps the rate it read and was checked against, whichever commits first, and the next case gets the new one."""
    id = desk.external(*PRICES)
    proposal = ok(desk.maker.send("/integrations/sources/interest_rates/policy", {"policy": {"activation": "automatic"}, "reason": "Their rates are authoritative"}, method="put"))
    ok(desk.checker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Agreed with risk"}))
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    made = ok(desk.ask(id, "interest_rates"))
    jobs = {"the run": lambda: sync.run(made["id"]), "the case": lambda: submit(amount=20000, tenure=12)}
    reached, release = holding(monkeypatch, sync.Intake, "take") if first == "the run" else holding(monkeypatch, submission, "capture")
    one, other, _ = one_after_the_other(jobs[first], jobs["the case" if first == "the run" else "the run"], reached, release)
    outcome, answer = (one, other) if first == "the run" else (other, one)
    assert outcome == "succeeded" and answer.status_code == 200, answer.content
    configuration = kept(desk, answer.json()["id"])
    assert configuration["product"]["interestRate"] == 0.025 and [entry["reason"] for entry in configuration["history"]] == ["submitted"]
    assert versions_of("interest_rates")[-1] == (2, "approved") and desk.offered()["interestRate"] == 0.03
    assert kept(desk, filed())["product"]["interestRate"] == 0.03


@race
def test_people_are_told_once_what_needs_them(desk, quiet):  # noqa: F811
    """After the transaction that makes it true, and not again for every failure in a row."""
    id = published(desk, "loan_products")
    desk.sync(id, "loan_products")
    label = CATEGORIES["loan_products"].label
    staff = {desk.maker.id, desk.checker.id}
    approvers = [str(row["user_id"]) for row in fetch_all("SELECT user_id FROM notifications WHERE title=%s", [f"{label}: 1 to approve"])]
    assert staff <= set(approvers) and len(approvers) == len(set(approvers))
    desk.provider.broken(Reply(401, json_body={"error": "expired"}))
    for _ in range(3):
        assert desk.sync(id, "loan_products")["status"] == "failed"
    told = [str(row["user_id"]) for row in fetch_all("SELECT user_id FROM notifications WHERE title=%s", [f"{label} could not be retrieved"])]
    assert staff <= set(told) and len(told) == len(set(told))  # once each, for three failures in a row
    assert SyncState.objects.get(connection_id=id, category="loan_products").failures == 3


@race
@pytest.mark.parametrize("in_use", [False, True], ids=["the first draft", "a mapping in use"])
def test_mappings_saved_at_the_same_moment_leave_one_draft(desk, quiet, in_use):  # noqa: F811
    """However they interleave, there is one draft afterwards: a save that finds a draft withdraws it, and a save that
    meets another's new draft at the same moment loses to the index (integration_mappings_draft_key) and is told to
    refresh. Nobody's draft is replaced without a trace: every save that succeeded is the draft or a withdrawn one."""
    id = desk.connect()
    if in_use:
        desk.publish(id, "interest_rates")
    place, people, drafts = f"/integrations/connections/{id}/mappings/interest_rates", [Colleague("admin") for _ in range(4)], []
    for size in range(10, 14):
        draft = desk.mapping("interest_rates")
        drafts.append({**draft, "request": {**draft["request"], "pagination": {**draft["request"]["pagination"], "size": size}}})
    answers = together([lambda person=person, draft=draft: person.send(place, draft, method="put") for person, draft in zip(people, drafts, strict=True)])
    saved = [answer for answer in answers if answer.status_code == 200]
    assert saved and all(answer.status_code == 200 or answer.json()["code"] == "stale" for answer in answers)
    rows = Mapping.objects.filter(connection_id=id, category="interest_rates")
    [draft] = rows.filter(status="draft")
    assert draft.request["pagination"]["size"] in {entry["request"]["pagination"]["size"] for entry in drafts}
    assert rows.filter(status="withdrawn").count() == len(saved) - 1 and rows.filter(status="active").count() == (1 if in_use else 0)
