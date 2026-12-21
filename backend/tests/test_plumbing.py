"""Shared plumbing (core/): error shapes, routing (404/405/Allow, order), same-origin, headers,
JSON bodies (400/413), Node-identical JSON, rbac with the built-in roles, audit, after_response.

Expected strings marked "JS" were produced by Node (JSON.stringify / Date#toJSON)."""

import datetime as dt
import uuid
from decimal import Decimal

import pytest
from django.test import Client, override_settings

from core import after, audit, http, json as nj, rbac, roles, routing
from core.middleware import url_host

# ---------------------------------------------------------------------------
# A route table for the tests, declared as a module would
# ---------------------------------------------------------------------------


def _items(request):
    return {"items": [], "q": request.search_params.get("q")}


def _create(request):
    return {"got": http.body(request)}


def _export(request):
    return {"route": "export"}


def _item(request, id):
    return {"route": "item", "id": id}


def _boom(request):
    raise RuntimeError("kaput 12345")


def _fails(request):
    http.set_header(request, "X-Kept", "yes")
    http.fail(409, "Changed by someone else.", "stale", {"current": 3})


def _nothing(request):
    return None


def _decimal(request):
    return {"amount": Decimal("1500.50"), "at": dt.datetime(2026, 1, 2, 3, 4, 5, 678999, tzinfo=dt.timezone.utc)}


def _cached(request):
    from django.http import HttpResponse

    response = HttpResponse(b"x", content_type="text/plain")
    response["Cache-Control"] = "public, max-age=300"
    return response


ROUTES = [
    ("GET", "/items", _items),
    ("POST", "/items", _create),
    ("GET", "/items/:id", _item),
    # Declared after :id, so GET /items/export is the :id route (Node's order), but PUT finds this.
    ("PUT", "/items/export", _export),
    ("DELETE", "/items/:id", _item),
    ("GET", "/boom", _boom),
    ("POST", "/fails", _fails),
    ("POST", "/nothing", _nothing),
    ("GET", "/decimal", _decimal),
    ("GET", "/cached", _cached),
]

STANDALONE = [
    ("POST", "/api/otp/request", _create),
]

HOST = "app.example"


@pytest.fixture(autouse=True)
def routes(monkeypatch):
    reported = []
    monkeypatch.setattr(http, "report_error", lambda *a, **k: reported.append((a, k)))
    with override_settings(LOS_V1_ROUTES=["tests.test_plumbing.ROUTES"], LOS_STANDALONE_ROUTES=["tests.test_plumbing.STANDALONE"], APP_URL="http://app.example"):
        routing.v1_router.cache_clear()
        routing.standalone_router.cache_clear()
        yield reported
        routing.v1_router.cache_clear()
        routing.standalone_router.cache_clear()


@pytest.fixture
def client():
    return Client(HTTP_HOST=HOST)


def body(response):
    return response.content.decode("utf-8")


# ---------------------------------------------------------------------------
# Errors and routing
# ---------------------------------------------------------------------------


def test_unknown_v1_route_is_json_404(client):
    r = client.get("/api/v1/no-such-thing")
    assert r.status_code == 404
    assert body(r) == '{"code":"not_found","message":"Not found."}'
    assert r["Content-Type"] == "application/json"
    assert r["Cache-Control"] == "no-store"
    assert r["X-Content-Type-Options"] == "nosniff"


def test_other_paths_get_plain_text_404(client):
    for path in ("/api/nope", "/api/otp/request/", "/something", "/api/v1"):
        r = client.get(path)
        assert (r.status_code, r.content) == (404, b"Not found"), path
        assert "Content-Type" not in r and "Cache-Control" not in r
        assert r["X-Frame-Options"] == "SAMEORIGIN"


def test_wrong_method_gives_405_with_allow_in_declaration_order(client):
    r = client.patch("/api/v1/items/abc")
    assert r.status_code == 405
    assert body(r) == '{"code":"method_not_allowed","message":"Method not allowed."}'
    assert r["Allow"] == "GET, DELETE"
    r = client.patch("/api/v1/items/export")
    assert r["Allow"] == "GET, PUT, DELETE"
    assert client.head("/api/v1/items").status_code == 405


def test_route_order_and_trailing_slash(client):
    assert client.get("/api/v1/items/export").json() == {"route": "item", "id": "export"}
    assert client.put("/api/v1/items/export", HTTP_ORIGIN="http://app.example").json() == {"route": "export"}
    r = client.get("/api/v1/items/")
    assert r.status_code == 200 and r.json() == {"items": [], "q": None}
    assert client.get("/api/v1/items/a%20b").json()["id"] == "a b"


def test_query_takes_the_first_value_like_urlsearchparams(client):
    assert client.get("/api/v1/items?q=one&q=two").json()["q"] == "one"
    assert client.get("/api/v1/items?q=a+b").json()["q"] == "a b"


def test_malformed_param_escape_is_a_500(client, routes):
    r = client.get("/api/v1/items/%E0%A4%A")
    assert r.status_code == 500 and r.json()["code"] == "server_error"


def test_success_without_a_value_is_ok_true(client):
    r = client.post("/api/v1/nothing", HTTP_ORIGIN="http://app.example")
    assert (r.status_code, body(r)) == (200, '{"ok":true}')
    assert "Allow" not in r and "Vary" not in r


def test_fail_shape_keeps_extra_first_and_headers(client):
    r = client.post("/api/v1/fails")
    assert r.status_code == 409
    assert body(r) == '{"current":3,"code":"stale","message":"Changed by someone else."}'
    assert r["X-Kept"] == "yes"


def test_error_body_key_order_matches_js_spread():
    assert list(http.error_body("m", None, {"message": "x", "a": 1})) == ["message", "a", "code"]
    assert http.error_body("m", None, {"message": "x"}) == {"message": "m", "code": None}


def test_unexpected_error_is_500_and_reported(client, routes):
    r = client.get("/api/v1/boom")
    assert r.status_code == 500
    assert body(r) == '{"code":"server_error","message":"Something went wrong on our side. Please try again."}'
    (args, kwargs), = routes
    assert args[:2] == ("server", "kaput 12345") and kwargs["route"] == "GET /boom"


def test_route_label_and_fingerprint():
    assert http.route_label("GET", "/api/v1/applications/0f8fad5b-d9cb-469f-a165-70867728950e/notes") == "GET /applications/:id/notes"
    # sha1("server|kaput #|GET /boom"), as errors.js computes it.
    import hashlib

    assert http.fingerprint("server", "kaput 12345", "GET /boom") == hashlib.sha1(b"server|kaput #|GET /boom").hexdigest()


def test_view_cache_control_wins(client):
    r = client.get("/api/v1/cached")
    assert r["Cache-Control"] == "public, max-age=300"


# ---------------------------------------------------------------------------
# Same-origin check
# ---------------------------------------------------------------------------


def test_cross_origin_write_is_refused(client):
    r = client.post("/api/v1/items", data="{}", content_type="application/json", HTTP_ORIGIN="http://evil.example")
    assert r.status_code == 403
    assert body(r) == '{"code":"cross_origin","message":"Cross-origin requests are not allowed."}'


def test_same_origin_and_missing_origin_pass(client):
    for headers in ({}, {"HTTP_ORIGIN": "http://app.example"}, {"HTTP_ORIGIN": "https://APP.example:443"}, {"HTTP_ORIGIN": ""}):
        r = client.post("/api/v1/items", data='{"a":1}', content_type="application/json", **headers)
        assert r.status_code == 200, headers


def test_forwarded_host_wins_and_comparison_is_exact(client):
    ok = client.post("/api/v1/nothing", HTTP_ORIGIN="https://public.example", HTTP_X_FORWARDED_HOST="public.example")
    assert ok.status_code == 200
    assert client.post("/api/v1/nothing", HTTP_ORIGIN="http://app.example:8080").status_code == 403
    assert client.post("/api/v1/nothing", HTTP_ORIGIN="null").status_code == 403
    assert Client(HTTP_HOST="App.Example").post("/api/v1/nothing", HTTP_ORIGIN="http://app.example").status_code == 403


def test_reads_skip_the_check_and_404_405_come_first(client):
    assert client.get("/api/v1/items", HTTP_ORIGIN="http://evil.example").status_code == 200
    assert client.post("/api/v1/unknown", HTTP_ORIGIN="http://evil.example").status_code == 404
    assert client.patch("/api/v1/items", HTTP_ORIGIN="http://evil.example").status_code == 405


def test_url_host_matches_whatwg():
    assert url_host("http://Example.COM:80") == "example.com"
    assert url_host("https://a.example:8443/x") == "a.example:8443"
    assert url_host("http://[::1]:3000") == "[::1]:3000"
    for bad in ("null", "example.com", "http://", "http://a:99999"):
        with pytest.raises(ValueError):
            url_host(bad)


def test_standalone_endpoints_get_the_fixes(client):
    """Keep-or-fix #4: same-origin, no-store and a code on /api/otp|draft|ai."""
    r = client.post("/api/otp/request", data='{"email":"a@b.c"}', content_type="text/plain")
    assert r.status_code == 200 and r.json() == {"got": {"email": "a@b.c"}}
    assert r["Cache-Control"] == "no-store"
    r = client.get("/api/otp/request")
    assert r.status_code == 405 and r["Allow"] == "POST"
    assert r.json() == {"code": "method_not_allowed", "message": "Method not allowed"}
    r = client.post("/api/otp/request", HTTP_ORIGIN="http://evil.example")
    assert r.status_code == 403 and r.json()["code"] == "cross_origin"


# ---------------------------------------------------------------------------
# Headers
# ---------------------------------------------------------------------------


def test_security_headers(client):
    r = client.get("/api/v1/items")
    assert r["X-Content-Type-Options"] == "nosniff"
    assert r["X-Frame-Options"] == "SAMEORIGIN"
    assert r["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "Strict-Transport-Security" not in r
    with override_settings(APP_URL="https://app.example"):
        assert client.get("/api/v1/items")["Strict-Transport-Security"] == "max-age=31536000"


def test_buffered_responses_carry_content_length(client):
    """As Node does: without it waitress chunks the body and closes the connection every time."""
    for path in ("/api/v1/items", "/api/v1/no-such-thing", "/something"):
        r = client.get(path)
        assert r["Content-Length"] == str(len(r.content)), path

    from django.http import HttpResponse, StreamingHttpResponse

    from core.middleware import SecurityHeadersMiddleware

    request = type("R", (), {"path": "/api/v1/items"})()
    streamed = SecurityHeadersMiddleware(lambda _: StreamingHttpResponse(iter([b"a", b"b"])))(request)
    empty = SecurityHeadersMiddleware(lambda _: HttpResponse(status=204))(request)
    unchanged = SecurityHeadersMiddleware(lambda _: HttpResponse(b"abc", headers={"Content-Length": "3"}))(request)
    assert "Content-Length" not in streamed and "Content-Length" not in empty and unchanged["Content-Length"] == "3"


# ---------------------------------------------------------------------------
# JSON bodies (server.js)
# ---------------------------------------------------------------------------


def test_body_is_parsed_whatever_the_content_type(client):
    r = client.post("/api/v1/items", data='{"a":[1.0,2]}', content_type="text/plain")
    assert body(r) == '{"got":{"a":[1,2]}}'
    r = client.post("/api/v1/items", data="", content_type="application/json")
    assert r.json() == {"got": {}}


@pytest.mark.fixed("#14")
def test_invalid_json_is_400_before_routing(client):
    for raw in ("{not json", " ", "NaN", "﻿{}"):
        r = client.post("/api/v1/items", data=raw.encode("utf-8"), content_type="application/json")
        assert r.status_code == 400, raw
        assert r.json() == {"code": "invalid_json", "message": "Invalid JSON body."}
        assert r["Cache-Control"] == "no-store"
    assert client.post("/api/v1/no-such-route", data="{x", content_type="application/json").status_code == 400


@pytest.mark.fixed("#14")
def test_body_over_6_mb_is_413_with_uniform_error(client):
    big = b'{"csv":"' + b"x" * (6 * 1024 * 1024) + b'"}'
    r = client.post("/api/v1/items", data=big, content_type="application/json")
    assert r.status_code == 413
    assert r.json() == {"code": "too_large", "message": "The request is too large."}
    assert r["Content-Type"] == "application/json" and r["Cache-Control"] == "no-store"


# ---------------------------------------------------------------------------
# Node-identical JSON (expected values from Node)
# ---------------------------------------------------------------------------

JS_NUMBERS = [
    (0, "0"), (-0.0, "0"), (1, "1"), (1.5, "1.5"), (-2.25, "-2.25"), (100.5, "100.5"), (1e21, "1e+21"),
    (1e-7, "1e-7"), (1.23e-7, "1.23e-7"), (0.000001, "0.000001"), (0.1 + 0.2, "0.30000000000000004"),
    (123456789012345680000.0, "123456789012345680000"), (2.0**53, "9007199254740992"), (5e-324, "5e-324"),
    (1.7976931348623157e308, "1.7976931348623157e+308"), (12.34, "12.34"), (1234.5, "1234.5"),
    (-0.0001, "-0.0001"), (1e20, "100000000000000000000"), (123e-20, "1.23e-18"),
]


@pytest.mark.parametrize("value,expected", JS_NUMBERS)
def test_numbers_print_like_js(value, expected):
    assert nj.dumps(value) == expected


def test_objects_strings_and_key_order_like_js():
    value = {"b": 1, "2": 2, "10": 3, "01": 4, "a": "é \"\\\n\u0001\u007f/"}
    assert nj.dumps(value) == '{"2":2,"10":3,"b":1,"01":4,"a":"é \\"\\\\\\n\\u0001\u007f/"}'
    assert nj.dumps({"x": "\ud800"}) == '{"x":"\\ud800"}'
    assert nj.dumps({"a": nj.OMIT, "b": [nj.OMIT], "c": float("nan")}) == '{"b":[null],"c":null}'


def test_dates_like_date_tojson():
    utc = dt.timezone.utc
    assert nj.dumps(dt.datetime(2026, 1, 2, 3, 4, 5, 678000, tzinfo=utc)) == '"2026-01-02T03:04:05.678Z"'
    assert nj.dumps(dt.datetime(1999, 12, 31, 23, 59, 59, 999999, tzinfo=utc)) == '"1999-12-31T23:59:59.999Z"'
    assert nj.dumps(dt.datetime(2026, 6, 1)) == '"2026-06-01T00:00:00.000Z"'
    plus2 = dt.timezone(dt.timedelta(hours=2))
    # JS: new Date("2026-03-04 05:06:07.123999+02").toJSON()
    assert nj.js_datetime(dt.datetime(2026, 3, 4, 5, 6, 7, 123999, tzinfo=plus2)) == "2026-03-04T03:06:07.123Z"
    assert nj.dumps(dt.date(2026, 2, 3)) == '"2026-02-03"'


def test_decimals_uuids_and_rows():
    assert nj.dumps({"amount": Decimal("1500.50"), "lat": Decimal("-15.4167000")}) == '{"amount":1500.5,"lat":-15.4167}'
    assert nj.dumps(uuid.UUID("0F8FAD5B-D9CB-469F-A165-70867728950E")) == '"0f8fad5b-d9cb-469f-a165-70867728950e"'
    assert nj.camelize({"created_at": 1, "approval_min": 2, "id": 3}) == {"createdAt": 1, "approvalMin": 2, "id": 3}
    assert nj.number(Decimal("10.00")) == 10 and nj.number(Decimal("10.25")) == 10.25


def test_json_parse_like_js():
    # JS: JSON.stringify(JSON.parse("[1.0, 9007199254740993, 1e400]"))
    assert nj.dumps(nj.loads("[1.0, 9007199254740993, 1e400]")) == "[1,9007199254740992,null]"
    for bad in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(ValueError):
            nj.loads(bad)


def test_renderer_is_used_by_views(client):
    r = client.get("/api/v1/decimal")
    assert body(r) == '{"amount":1500.5,"at":"2026-01-02T03:04:05.678Z"}'
    assert r["Content-Type"] == "application/json"


# ---------------------------------------------------------------------------
# rbac with the built-in roles
# ---------------------------------------------------------------------------


@pytest.fixture
def built_in_only(monkeypatch):
    """The roles list with no saved changes: the built-ins of src/domain/roles.js."""
    monkeypatch.setattr(roles, "list_roles", lambda: [roles.from_built_in(key) for key in roles.BUILT_IN_ROLES])
    monkeypatch.setattr(rbac, "needs_two_factor_setup", lambda user: bool(user.get("needs2fa")))


def _signed_in(monkeypatch, user):
    from core import auth

    monkeypatch.setattr(auth, "session_user", lambda request: roles.with_permissions(user) if user else None)
    monkeypatch.setattr(rbac, "session_user", auth.session_user)


def _status(fn):
    try:
        fn()
    except http.HttpError as error:
        return error.status, error.code, error.message
    return 200


def test_built_in_roles_match_src_config():
    assert roles.ADMIN_PERMISSIONS == [
        "drafts.view", "applications.note", "offers.record", "cases.work", "cases.assign", "cases.recommend", "cases.decide",
        "cases.disburse", "offers.issue", "legal.verify", "obligations.verify", "partner.confirm", "pipeline.view", "reports.team", "rules.view",
        "users.view", "rules.manage", "users.manage", "roles.manage", "settings.manage", "audit.view", "privacy.manage", "system.health",
    ]
    assert roles.BUILT_IN_ROLES["sales_manager"]["permissions"] == [
        "applications.assist", "team.lead", "drafts.view", "applications.note", "offers.record", "pipeline.view", "reports.team",
        "users.view", "cases.assign", "cases.work", "cases.recommend", "cases.decide", "cases.disburse", "offers.issue", "rules.view",
    ]
    assert list(roles.BUILT_IN_ROLES) == ["admin", "sales_manager", "loan_officer", "rm", "legal_officer", "partner_staff", "dsa"]
    assert roles.is_staff_role("custom") and not roles.is_staff_role("customer") and not roles.is_staff_role("")


def test_require_user_messages(monkeypatch, built_in_only):
    req = object()
    _signed_in(monkeypatch, None)
    assert _status(lambda: rbac.require_user(req)) == (401, "unauthenticated", "Please sign in to continue.")
    _signed_in(monkeypatch, {"role": "customer"})
    assert _status(lambda: rbac.require_user(req, staff=True)) == (403, "forbidden", "This area is for staff.")
    assert _status(lambda: rbac.require_user(req, roles=["customer"])) == 200
    _signed_in(monkeypatch, {"role": "loan_officer"})
    assert _status(lambda: rbac.require_user(req, permission="audit.view")) == (403, "forbidden", "Your role does not have access to this.")
    assert _status(lambda: rbac.require_user(req, permission="cases.decide")) == 200
    assert _status(lambda: rbac.require_user(req, any_permission=["audit.view", "rules.view"])) == 200
    assert _status(lambda: rbac.require_user(req, roles=["admin"])) == (403, "forbidden", "Your role does not have access to this.")
    _signed_in(monkeypatch, {"role": "admin"})
    assert _status(lambda: rbac.require_user(req, permission="audit.view")) == 200
    assert _status(lambda: rbac.require_user(req, permission="applications.assist"))[0] == 403
    _signed_in(monkeypatch, {"role": "admin", "needs2fa": True})
    assert _status(lambda: rbac.require_user(req)) == (403, "two_factor_setup_required", "Set up two-step sign-in to continue.")
    assert _status(lambda: rbac.require_user(req, allow_two_factor_setup=True)) == 200


def test_staff_with(monkeypatch, built_in_only):
    _signed_in(monkeypatch, {"role": "dsa"})
    assert rbac.staff_with(object(), "drafts.view")["role"] == "dsa"
    assert rbac.staff_with(object(), "audit.view") is None
    _signed_in(monkeypatch, {"role": "customer"})
    assert rbac.staff_with(object(), "drafts.view") is None
    _signed_in(monkeypatch, {"role": "dsa", "needs2fa": True})
    assert rbac.staff_with(object(), "drafts.view") is None


def test_with_permissions_and_role_within(built_in_only):
    officer = roles.with_permissions({"role": "loan_officer"})
    assert officer["scope"] == "all" and officer["roleLabel"] == "Loan officer"
    gone = roles.with_permissions({"role": "deleted_role"})
    assert (gone["permissions"], gone["scope"], gone["roleLabel"]) == ([], "own", "deleted_role")
    assert roles.role_within(officer, roles.get_role("loan_officer"))
    assert not roles.role_within(officer, roles.get_role("rm"))


def test_saved_role_rows_override_built_ins():
    row = {"key": "rm", "label": "", "description": None, "scope": "bogus", "permissions": '["users.view","nope","users.view"]'}
    merged = roles.from_built_in("rm", row)
    assert merged["label"] == "Relationship manager" and merged["scope"] == "team"
    assert merged["permissions"] == ["users.view"] and merged["customized"] is True
    assert roles.from_built_in("admin", row)["permissions"] == roles.ADMIN_PERMISSIONS


# ---------------------------------------------------------------------------
# Audit and background tasks
# ---------------------------------------------------------------------------


def test_audit_actor_label():
    assert audit.actor_label(None) == "System"
    assert audit.actor_label({"name": "Ada Admin", "email": "ada@x.test"}) == "Ada Admin <ada@x.test>"


def test_after_response_runs_eagerly_and_reports_failures(monkeypatch):
    from celery import Celery

    app = Celery("t")
    app.conf.task_always_eager = True
    ran = []

    @app.task(name="t.ok")
    def ok(x):
        ran.append(x)

    @app.task(name="t.bad")
    def bad():
        raise ValueError("nope")

    reported = []
    monkeypatch.setattr(after, "report_error", lambda *a, **k: reported.append((a, k)))
    monkeypatch.setattr(after.transaction, "on_commit", lambda fn: fn())
    with override_settings(CELERY_TASK_ALWAYS_EAGER=True):
        after.after_response(ok, 1)
        after.after_response(bad)
    assert ran == [1]
    assert reported[0][0][:2] == ("background", "nope") and reported[0][1]["route"] == "t.bad"


def test_eager_tasks_queued_by_a_request_run_after_its_response_is_built(monkeypatch):
    """Node's afterResponse work lands after the handler answers: the response that queued
    a task must not already show its effect, yet the effect exists before the next request."""
    from celery import Celery
    from django.http import HttpResponse

    app = Celery("t")
    app.conf.task_always_eager = True
    events = []

    @app.task(name="t.follow_up")
    def follow_up(x):
        events.append(f"task {x}")
        if x == 1:
            after.dispatch(follow_up, (2,))  # work queued by queued work still runs

    @app.task(name="t.fails")
    def fails():
        raise ValueError("nope")

    failures = []

    def view(request):
        after.dispatch(follow_up, (1,))
        after.dispatch(fails, on_failure=lambda label, error: failures.append((label, str(error))))
        events.append("response built")
        return HttpResponse("ok")

    def broken_view(request):
        after.dispatch(follow_up, (3,))
        raise RuntimeError("view failed")

    with override_settings(CELERY_TASK_ALWAYS_EAGER=True):
        response = after.AfterResponseMiddleware(view)(None)
        assert response.content == b"ok"
        assert events == ["response built", "task 1", "task 2"]
        assert failures == [("t.fails", "nope")]
        with pytest.raises(RuntimeError):
            after.AfterResponseMiddleware(broken_view)(None)
        assert events[-1] == "task 3"
        # Outside a request (management commands, tasks) an eager task runs at once.
        after.dispatch(follow_up, (4,))
        assert events[-1] == "task 4"


# ---------------------------------------------------------------------------
# Swagger
# ---------------------------------------------------------------------------


def test_routes_are_documented():
    from drf_spectacular.generators import SchemaGenerator  # noqa: F401
    from core.schema import RouteSchemaGenerator

    schema = RouteSchemaGenerator().get_schema(request=None, public=True)
    assert "/api/v1/items/{id}" in schema["paths"]
    assert set(schema["paths"]["/api/v1/items/{id}"]) == {"get", "delete"}
    assert "/api/otp/request" in schema["paths"]
    assert schema["components"]["schemas"]["Error"]["required"] == ["code", "message"]
    assert schema["components"]["securitySchemes"]["sessionCookie"]["name"] == "los_session"
