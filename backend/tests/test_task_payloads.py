"""Background task payloads carry ids and non-secret context only (core.task_payload).

Celery serialises task arguments into Redis. Before this, the stage-document, LMS and action
notification tasks received the whole users row (password hash, TOTP secret, recovery codes)
and the whole application row. These tests check the refusal itself, the minimal references
the call sites now send, what workers rebuild, and the bytes that actually land in Redis.
"""
import base64
import json
import os
import threading
import uuid

import pytest
from celery import Celery
from django.test import override_settings

from core import after
from core.task_payload import UnsafeTaskPayload, actor_ref, assert_safe, find_unsafe, load_actor, recorded_request, request_context
from db.models import User

SECRET_HASH = "0123456789abcdef0123456789abcdef:" + "ab" * 64
SECRET_TOTP = "enc:v1:aaaa:bbbb:cccc"


def users_row(**extra):
    return {"id": str(uuid.uuid4()), "name": "Olive Officer", "email": "olive@parity.test", "role": "credit_officer", "password_hash": SECRET_HASH, "totp_secret": SECRET_TOTP, "recovery_codes": ["x"], **extra}


def test_a_whole_users_row_is_refused_naming_keys_not_values():
    with pytest.raises(UnsafeTaskPayload) as refused:
        assert_safe(("app-id", "https://x", users_row()), task="los.application.stage_documents")
    message = str(refused.value)
    assert "password_hash" in message and "totp_secret" in message and "recovery_codes" in message
    assert SECRET_HASH not in message and SECRET_TOTP not in message


@pytest.mark.parametrize("key", ["passwordHash", "totpSecret", "accessToken", "refresh_token", "apiKey", "otp", "code", "Authorization", "token_hash", "client-secret"])
def test_every_secret_key_spelling_is_refused_at_any_depth(key):
    assert find_unsafe([{"outer": [{"inner": {key: "x"}}]}]) == [f"args[0].outer[0].inner.{key}"]
    with pytest.raises(UnsafeTaskPayload):
        assert_safe((), {"nested": {key: "x"}})


def test_minimal_references_pass():
    row = users_row()
    ref = actor_ref(row)
    assert ref == {"id": row["id"], "name": "Olive Officer"}
    assert actor_ref(None) is None and actor_ref({}) is None
    request = type("R", (), {"META": {"HTTP_X_FORWARDED_FOR": "10.0.0.7, 10.0.0.1", "HTTP_USER_AGENT": "UA/1", "HTTP_COOKIE": "los_session=secret"}})()
    context = request_context(request)
    assert context == {"ip": "10.0.0.7", "userAgent": "UA/1"}
    assert_safe(("app", "https://x", ref, context), {"result": {"recommended": True, "decided": None, "accepted": None}, "at_action": {"status": "pending_approval", "assignedOfficer": row["id"]}})


def test_recorded_request_gives_the_audit_the_same_address_and_agent():
    from core.audit import _meta
    from core.security.client_ip import client_ip

    replay = recorded_request({"ip": "10.0.0.7", "userAgent": "UA/1"})
    assert client_ip(replay) == "10.0.0.7" and _meta(replay)["HTTP_USER_AGENT"] == "UA/1"
    assert recorded_request(None) is None


@pytest.mark.django_db
def test_worker_reads_the_actor_label_without_secrets():
    user = User.objects.create(email="olive@parity.test", name="Olive Officer", role="credit_officer", status="active", password_hash=SECRET_HASH, totp_secret=SECRET_TOTP)
    loaded = load_actor({"id": str(user.pk), "name": "stale name"})
    assert loaded == {"id": str(user.pk), "name": "Olive Officer", "email": "olive@parity.test"}
    # Deleted since queueing: the reference's own name still labels the event.
    gone = str(uuid.uuid4())
    assert load_actor({"id": gone, "name": "Gone Person"}) == {"id": gone, "name": "Gone Person", "email": None}
    assert load_actor(None) is None


def test_enqueue_refuses_before_anything_is_queued(monkeypatch):
    queued = []
    monkeypatch.setattr(after.transaction, "on_commit", lambda fn: queued.append(fn))
    task = type("T", (), {"name": "los.application.lms"})()
    with pytest.raises(UnsafeTaskPayload):
        after.enqueue(task, "app-id", users_row())
    assert queued == []
    after.enqueue(task, "app-id", actor_ref(users_row()))
    assert len(queued) == 1


def test_task_signatures_take_references_not_rows():
    """The call sites' argument shapes (workflow/action_routes.py, customer_routes.py,
    applications/submission.py) against the task signatures."""
    import inspect
    from applications import tasks

    assert list(inspect.signature(tasks.send_stage_documents.run).parameters) == ["application_id", "origin", "actor", "context"]
    assert list(inspect.signature(tasks.send_to_lms.run).parameters) == ["application_id", "actor"]
    assert list(inspect.signature(tasks.customer_update.run).parameters) == ["application_id", "notification", "origin"]
    assert list(inspect.signature(tasks.action_notifications.run).parameters) == ["actor", "action", "result", "application_id", "at_action", "origin"]


def test_no_call_site_passes_a_viewer_or_row_directly():
    """Every enqueue() wraps users in actor_ref and sends application ids, not rows."""
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    offenders, calls = [], 0
    for folder in ("accounts", "applications", "configuration", "core", "reports", "staff", "workflow", "partners"):
        for path in root.glob(f"{folder}/**/*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "enqueue":
                    calls += 1
                    for arg in node.args[1:]:
                        if isinstance(arg, ast.Name) and arg.id in {"viewer", "staff", "actor", "user", "application", "updated", "row"}:
                            offenders.append(f"{path.name}:{node.lineno} {arg.id}")
    assert calls >= 12 and offenders == []


# ---------------------------------------------------------------------------
# What reaches a real Redis broker
# ---------------------------------------------------------------------------

REDIS_URL = os.environ.get("REDIS_URL", "")


def _redis_or_skip():
    import redis

    if not REDIS_URL:
        pytest.skip("REDIS_URL is not set")
    try:
        client = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=1)
        client.ping()
        return client
    except Exception:
        pytest.skip("Redis is not reachable")


def test_the_message_in_redis_holds_only_references_and_the_publish_hook_refuses_secrets(monkeypatch):
    client = _redis_or_skip()
    from los.celery import app

    queue = f"los-payload-test-{uuid.uuid4().hex[:8]}"
    assert app.conf.broker_url == REDIS_URL
    # Publish for real: an eager apply_async never reaches the broker (or send_task).
    monkeypatch.setitem(app.conf, "task_always_eager", False)
    try:
        row = users_row()
        app.send_task("los.application.stage_documents", args=["app-id", "https://los.test", actor_ref(row), {"ip": "10.0.0.7", "userAgent": "UA/1"}], queue=queue)
        raw = client.lrange(queue, 0, -1)
        assert len(raw) == 1
        envelope = json.loads(raw[0])
        body = json.loads(base64.b64decode(envelope["body"]))
        assert body[0] == ["app-id", "https://los.test", {"id": row["id"], "name": "Olive Officer"}, {"ip": "10.0.0.7", "userAgent": "UA/1"}]
        everything = raw[0].decode() + json.dumps(body)
        for secret in (SECRET_HASH, SECRET_TOTP, "password_hash", "totp_secret", "recovery_codes", "olive@parity.test"):
            assert secret not in everything
        # LosCelery.send_task (los/celery.py) stops a direct send of a whole row, and so a
        # task.delay() that bypasses enqueue.
        import applications.tasks  # noqa: F401 - registers the tasks on the LOS app

        with pytest.raises(UnsafeTaskPayload):
            app.send_task("los.application.lms", args=["app-id", row], queue=queue)
        with pytest.raises(UnsafeTaskPayload):
            # Through the LOS app's registry: other tests create throwaway "current" apps.
            app.tasks["los.application.lms"].apply_async(args=["app-id", row], queue=queue)
        assert client.llen(queue) == 1
    finally:
        client.delete(queue)


def test_a_broker_outage_runs_the_task_in_process_instead_of_dropping_it(monkeypatch):
    app = Celery("outage-test", broker="redis://127.0.0.1:1/0")
    app.conf.broker_connection_retry = False
    app.conf.broker_connection_max_retries = 0
    app.conf.broker_transport_options = {"max_retries": 0}
    app.conf.task_publish_retry = False
    ran = threading.Event()
    monkeypatch.setattr(after, "connection", type("C", (), {"close": staticmethod(lambda: None)})())

    @app.task(name="t.mandatory")
    def mandatory(application_id):
        assert application_id == "app-id"
        ran.set()

    with override_settings(CELERY_TASK_ALWAYS_EAGER=False):
        after.dispatch(mandatory, ("app-id",), on_failure=lambda *a: None)
    assert ran.wait(10), "the task was dropped when the broker refused it"
