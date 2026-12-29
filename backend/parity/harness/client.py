"""An HTTP client for one person, which records every exchange for the snapshot."""

import json
import os
import time

import httpx

from . import branding_fix, config, contract, demo_fix, report_dates
from .normalise import Normaliser

# Headers that are part of the contract. Everything else (Date, Content-Length, …) is noise.
RECORDED_HEADERS = ("content-type", "cache-control", "content-disposition", "allow", "location", "etag")


def _json_or_text(raw: bytes):
    """A JSON body as data; one that doesn't parse (a test sending bad JSON) as text."""
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode("utf-8", "replace")


class Recorder:
    """Every exchange in one test, normalised, in order."""

    def __init__(self):
        self.exchanges = []
        self.normaliser = Normaliser()

    def add(self, actor: str, response: httpx.Response, mask=()) -> None:
        n = self.normaliser
        mask = set(mask)
        request = response.request
        sent_type = request.headers.get("content-type", "")
        sent = None
        if request.content:
            if "json" in sent_type:
                n.in_request = True
                try:
                    sent = n.value(_json_or_text(request.content), mask=mask)
                finally:
                    n.in_request = False
            elif sent_type.startswith("multipart/"):
                sent = f"<multipart {len(request.content)} bytes>"
        content_type = response.headers.get("content-type", "")
        headers = {h: response.headers[h] for h in RECORDED_HEADERS if h in response.headers}
        if "json" in content_type:
            raw = report_dates.checked(_json_or_text(response.content), response)
            if config.TARGET == "django":
                raw = branding_fix.checked(request.method, request.url.path, response.status_code, raw, headers)
                raw = demo_fix.checked(request.method, request.url.path, response.status_code, raw)
            body = n.value(raw, mask=mask)
        elif content_type.startswith("text/"):
            body = n.text(response.text)
        else:
            body = f"<{len(response.content)} bytes>"
        query = request.url.query.decode()
        target = n.text(request.url.path) + (f"?{n.query(query, mask)}" if query else "")
        self.exchanges.append({
            "actor": actor,
            "request": {"method": request.method, "path": target, **({"body": sent} if sent is not None else {})},
            "status": response.status_code,
            "headers": headers,
            "cookies": [n.cookie(value) for value in response.headers.get_list("set-cookie")],
            "body": body,
        })


class Api:
    def __init__(self, recorder: Recorder, actor: str = "anonymous"):
        self.http = httpx.Client(base_url=config.BASE_URL, timeout=30, follow_redirects=False)
        self.recorder = recorder
        self.actor = actor

    def request(self, method, path, *, json=None, files=None, data=None, content=None, params=None,
                headers=None, origin=True, record=True, check_contract=True, expect=None, mask=()) -> httpx.Response:
        """`origin`: send Origin as a browser would on a write. `expect`: the status to assert
        (left out, the snapshot alone decides). `check_contract`: validate against the spec.
        `mask`: extra keys whose values are random by nature, hidden in this exchange's
        snapshot (response body, request body and query string). `content`: a raw body."""
        method = method.upper()
        sent_headers = dict(headers or {})
        if origin and method not in ("GET", "HEAD"):
            sent_headers.setdefault("Origin", config.BASE_URL)
        request = self.http.build_request(method, path, json=json, files=files, data=data, content=content,
                                          params=params, headers=sent_headers)
        # Multipart bodies are streamed; read them now so the contract check and the
        # recorder can see what was sent.
        request.read()
        started = time.monotonic()
        try:
            response = self.http.send(request)
        except httpx.HTTPError as error:
            # A transport failure (timeout, refused or reset connection) names the request, not
            # only the exception: which call, for whom, how long it waited, in which test.
            error.add_note(f"parity request {method} {path} as {self.actor} to {self.http.base_url}: {type(error).__name__} after "
                           f"{time.monotonic() - started:.2f}s (timeout {self.http.timeout.read}s); test: "
                           f"{os.environ.get('PYTEST_CURRENT_TEST', '?')}")
            raise
        if expect is not None:
            assert response.status_code == expect, f"{method} {path} → {response.status_code}: {response.text[:500]}"
        if check_contract:
            contract.validate(response)
        if record:
            self.recorder.add(self.actor, response, mask=mask)
        return response

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def put(self, path, **kwargs):
        return self.request("PUT", path, **kwargs)

    def patch(self, path, **kwargs):
        return self.request("PATCH", path, **kwargs)

    def delete(self, path, **kwargs):
        return self.request("DELETE", path, **kwargs)

    def login(self, email: str, password: str = config.PASSWORD) -> dict:
        """Staff password sign-in, not recorded (tests about sign-in itself record it)."""
        response = self.post("/api/v1/auth/login", json={"email": email, "password": password}, record=False, expect=200)
        return response.json()["user"]

    def login_customer(self, email: str) -> dict:
        """Customer sign-in: request a `login` code, read it from the email, exchange it.
        Not recorded; the codes and the email are random per run."""
        from . import mail

        self.post("/api/otp/request", json={"email": email, "purpose": "login"}, record=False, check_contract=False, expect=200)
        code = mail.latest_code(email)
        response = self.post("/api/v1/auth/customer", json={"email": email, "code": code}, record=False, expect=200)
        return response.json()["user"]
