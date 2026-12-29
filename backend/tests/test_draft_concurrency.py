"""Concurrent writes to one applicant draft (applications/draft_public.py, core/kv.py lock/transaction).

Uploads that finished together used to read the draft, add their document and write the whole
draft back, so the last one erased the others; an autosave (PUT /api/draft) during an upload did
the same with its older copy. Every draft read-modify-write now holds the draft's lock and commits
in a Redis transaction, and one slot takes one upload at a time.

The requests go through the real routes from real threads (released together by a barrier), with
the real Redis and LOCAL_BLOB_DIR pointed at a temporary folder.
"""
import secrets
import threading
import uuid
from contextlib import contextmanager

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client

from applications import draft_public
from core.kv import KVBusy, kv

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.fixed("#18")]


def pdf(label: str, padding: int = 0) -> bytes:
    stream = f"BT /F1 12 Tf 30 60 Td ({label}) Tj ET".encode()
    head = b"%PDF-1.4\n" + (b"%" + b"p" * padding + b"\n" if padding else b"")
    return head + b"1 0 obj\n<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


@pytest.fixture
def blob_dir(tmp_path, settings):
    settings.LOCAL_BLOB_DIR = tmp_path / "blob"
    return settings.LOCAL_BLOB_DIR


@pytest.fixture
def draft():
    token, email = secrets.token_hex(24), f"race-{uuid.uuid4().hex[:10]}@unit.test"
    kv.set(f"draftToken:{token}", email, ex=600)
    kv.set(f"draft:{email}", {"id": str(uuid.uuid4()), "loanType": "personal", "documents": {}}, ex=600)  # as POST /api/draft makes it
    yield {"token": token, "email": email}
    kv.delete(f"draftToken:{token}", f"draft:{email}", f"draftLock:{email}")


def upload(draft, field, data, name="doc.pdf"):
    return Client().post("/api/draft/documents", {"fieldKey": field, "file": SimpleUploadedFile(name, data, content_type="application/pdf")}, HTTP_AUTHORIZATION=f"Bearer {draft['token']}")


def together(jobs):
    """Runs the callables at the same moment on their own threads; returns their results in order."""
    barrier, results = threading.Barrier(len(jobs)), [None] * len(jobs)

    def run(index, job):
        try:
            barrier.wait()
            results[index] = job()
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(index, job)) for index, job in enumerate(jobs)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)
    return results


def files(blob_dir):
    return {path.relative_to(blob_dir).as_posix(): path.read_bytes() for path in blob_dir.rglob("*") if path.is_file()} if blob_dir.exists() else {}


@pytest.mark.parametrize("count", [2, 5, 10, 20])
def test_uploads_at_the_same_moment_are_all_kept(draft, blob_dir, count):
    fields = [f"personal.documents.custom.slot{index}" for index in range(count)]
    payloads = {field: pdf(field) for field in fields}
    answers = together([lambda field=field: upload(draft, field, payloads[field]) for field in fields])
    assert [answer.status_code for answer in answers] == [200] * count
    documents = kv.get(f"draft:{draft['email']}")["documents"]
    # Every upload recorded once, each record pointing at its own file, and no file left over.
    assert sorted(documents) == sorted(fields)
    stored = files(blob_dir)
    assert len(stored) == count
    for field, ref in documents.items():
        assert stored[ref["pathname"]] == payloads[field] and ref["size"] == len(payloads[field])
    # The answers are the records.
    assert {answer.json()["fieldKey"]: answer.json()["pathname"] for answer in answers} == {field: ref["pathname"] for field, ref in documents.items()}
    assert kv.get(f"draftLock:{draft['email']}") is None


def test_autosaves_during_uploads_keep_every_document(draft, blob_dir):
    fields = [f"personal.documents.custom.slot{index}" for index in range(10)]

    def save(step):
        return Client().put("/api/draft", {"loanType": "personal", "currentStep": step, "personalData": {"personalInfo": {"firstName": f"Step{step}"}}},
                            content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {draft['token']}")

    jobs = [lambda field=field: upload(draft, field, pdf(field)) for field in fields] + [lambda step=step: save(step) for step in range(10)]
    answers = together(jobs)
    assert [answer.status_code for answer in answers] == [200] * len(jobs)
    stored = kv.get(f"draft:{draft['email']}")
    assert sorted(stored["documents"]) == sorted(fields)
    assert stored["personalData"]["personalInfo"]["firstName"].startswith("Step")


@pytest.mark.parametrize("same_name", [True, False], ids=["same filename", "different filenames"])
def test_uploads_to_one_slot_end_with_one_record_matching_its_file(draft, blob_dir, same_name):
    field = "personal.documents.payslips"
    payloads = [pdf("payslip", padding=10 + index) for index in range(10)]  # each a different size
    names = ["payslip.pdf" if same_name else f"payslip-{index}.pdf" for index in range(10)]
    answers = together([lambda index=index: upload(draft, field, payloads[index], names[index]) for index in range(10)])
    assert [answer.status_code for answer in answers] == [200] * 10
    documents = kv.get(f"draft:{draft['email']}")["documents"]
    assert list(documents) == [field]
    ref = documents[field]
    # The stored file and its record come from the same upload.
    winner = next(index for index, data in enumerate(payloads) if len(data) == ref["size"])
    assert files(blob_dir)[ref["pathname"]] == payloads[winner] and ref["filename"] == names[winner]


def test_a_draft_cleared_during_an_upload_is_not_brought_back_and_the_file_is_removed(draft, blob_dir, monkeypatch):
    put_blob = draft_public.put_blob

    def put_then_clear(*args, **kwargs):
        stored = put_blob(*args, **kwargs)
        kv.delete(f"draft:{draft['email']}")  # the applicant deletes the draft meanwhile
        return stored

    monkeypatch.setattr(draft_public, "put_blob", put_then_clear)
    answer = upload(draft, "personal.documents.payslips", pdf("payslip"))
    assert answer.status_code == 404 and answer.json()["code"] == "not_found"
    assert kv.get(f"draft:{draft['email']}") is None
    assert files(blob_dir) == {}


def test_a_busy_store_answers_503_and_the_slot_keeps_its_previous_file(draft, blob_dir, monkeypatch):
    field = "personal.documents.payslips"
    first, second = pdf("first"), pdf("second", padding=40)
    assert upload(draft, field, first, "payslip.pdf").status_code == 200
    before = kv.get(f"draft:{draft['email']}")["documents"][field]

    @contextmanager
    def busy(email):
        raise KVBusy(email)
        yield  # pragma: no cover

    monkeypatch.setattr(draft_public, "draft_lock", busy)
    answer = upload(draft, field, second, "payslip.pdf")  # the same file name: replaced in place
    assert answer.status_code == 503 and answer.json()["code"] == "busy"
    assert kv.get(f"draft:{draft['email']}")["documents"][field] == before
    assert files(blob_dir) == {before["pathname"]: first}


def test_a_failed_upload_to_a_new_name_leaves_no_file(draft, blob_dir, monkeypatch):
    field = "personal.documents.payslips"
    assert upload(draft, field, pdf("first"), "first.pdf").status_code == 200
    before = kv.get(f"draft:{draft['email']}")["documents"][field]

    def conflicted(*args, **kwargs):
        raise KVBusy("draft")

    monkeypatch.setattr(draft_public.kv, "transaction", conflicted)
    assert upload(draft, field, pdf("second"), "second.pdf").status_code == 503
    assert kv.get(f"draft:{draft['email']}")["documents"][field] == before
    assert list(files(blob_dir)) == [before["pathname"]]


def test_the_lock_is_exclusive_waits_and_releases_only_its_own_token():
    key = f"draftLock:unit-{uuid.uuid4().hex}"
    with kv.lock(key, ttl_ms=5000, wait_ms=100):
        with pytest.raises(KVBusy):
            with kv.lock(key, ttl_ms=5000, wait_ms=100):
                pass
    assert kv.get(key) is None
    # An expired holder's lock is taken over, and its late release leaves the new holder's lock.
    kv.client.execute_command("SET", key, "someone-else", "PX", 50)
    with kv.lock(key, ttl_ms=5000, wait_ms=2000):
        kv.client.execute_command("EVAL", "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end", 1, key, "someone-else")
        assert kv.client.execute_command("GET", key) not in (None, b"someone-else")
    assert kv.get(key) is None


def test_a_transaction_retries_on_a_conflicting_write_and_never_loses_it():
    key = f"unit-txn-{uuid.uuid4().hex}"
    kv.set(key, {"documents": {"a": 1}}, ex=60)
    calls = []

    def add_b(read):
        current = read(key)
        if not calls:  # another writer lands between this read and the commit
            kv.set(key, {"documents": {**current["documents"], "c": 3}}, ex=60)
        calls.append(1)
        return {key: {"documents": {**current["documents"], "b": 2}}}

    kv.transaction([key], add_b, ex=60)
    assert len(calls) == 2 and kv.get(key) == {"documents": {"a": 1, "c": 3, "b": 2}}
    kv.delete(key)
