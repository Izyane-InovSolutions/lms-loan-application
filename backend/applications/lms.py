"""Frappe LMS read transport (api/_lib/lms/frappe.js request/listByEmail)."""
import json
import logging
import socket
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request

from core.json import dumps
from staff.integrations import get_lms_config, lms_has_credentials
from staff.views.users import js_to_number

log = logging.getLogger(__name__)


class LmsError(Exception):
    def __init__(self, message, *, status=None, uncertain=False):
        super().__init__(message)
        self.status, self.uncertain = status, uncertain


def frappe_message(body):
    body = body if isinstance(body, dict) else {}
    try:
        first = json.loads(body.get("_server_messages") or "[]")[0]
        if first:
            return json.loads(first).get("message")
    except (ValueError, IndexError, TypeError, AttributeError):
        pass
    message = body.get("message")
    if isinstance(message, str):
        return message
    if isinstance(message, dict) and isinstance(message.get("message"), str):
        return message["message"]
    return body.get("exception")


def list_from(body):
    body = body if isinstance(body, dict) else {}
    message = body.get("message")
    value = message.get("data") if isinstance(message, dict) else None
    if value is None:
        value = body.get("data")
    if value is None:
        value = message
    return value if isinstance(value, list) else []


def origin(url):
    parsed = urllib.parse.urlsplit(url)
    return parsed.scheme.lower(), (parsed.hostname or "").lower(), parsed.port or (443 if parsed.scheme.lower() == "https" else 80)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url, *, method="GET", headers=None, data=None, timeout=60):
    """Fetch follows redirects; cross-origin hops discard authentication headers."""
    headers = dict(headers or {})
    opener = urllib.request.build_opener(NoRedirect)
    for _ in range(21):
        request = urllib.request.Request(url, method=method, headers=headers, data=data)
        try:
            answer = opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            answer = error
        try:
            with answer:
                status, response_headers, raw = answer.code, dict(answer.headers), answer.read()
        except (OSError, socket.timeout):
            raise
        target = next((value for key, value in response_headers.items() if key.lower() == "location"), None)
        if status not in (301, 302, 303, 307, 308) or not target:
            try:
                payload = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                payload = {}
            return status, payload, raw, response_headers
        next_url = urllib.parse.urljoin(url, target)
        if origin(url) != origin(next_url):
            headers = {key: value for key, value in headers.items() if key.lower() not in ("authorization", "cookie")}
        if (status in (301, 302) and method == "POST") or (status == 303 and method not in ("GET", "HEAD")):
            method, data = "GET", None
            headers = {key: value for key, value in headers.items() if key.lower() not in ("content-type", "content-length")}
        url = next_url
    raise OSError("fetch failed")


class Frappe:
    def __init__(self, config):
        self.config = config
        self.sid = None
        timeout = js_to_number(config.get("timeoutSeconds"))
        self.timeout = max(5, timeout if timeout and timeout == timeout else 60)

    def url(self, path):
        url = urllib.parse.urljoin(self.config["baseUrl"], path)
        if origin(url) != origin(self.config["baseUrl"]):
            raise LmsError("The LMS method path must stay on the LMS address.")
        return url

    def login(self):
        status, payload, _raw, _headers = fetch(self.url(self.config["methods"]["login"]), method="POST", headers={"Content-Type": "application/json"}, data=dumps({"usr": self.config.get("username"), "pwd": self.config.get("password")}).encode(), timeout=self.timeout)
        message = payload.get("message") if isinstance(payload, dict) else None
        nested = message.get("data") if isinstance(message, dict) else None
        sid = (nested.get("sid") if isinstance(nested, dict) else None) or (message.get("sid") if isinstance(message, dict) else None)
        if not 200 <= status < 300 or not sid:
            raise LmsError(frappe_message(payload) or f"LMS sign-in failed ({status}).", status=status)
        self.sid = sid
        return sid

    def request(self, path, *, method="GET", params=None, body=None, timeout=None, retry=True, raw=False, content_type=None):
        attempts, last_error = (3 if retry else 1), None
        for attempt in range(1, attempts + 1):
            url = self.url(path)
            parsed = urllib.parse.urlsplit(url)
            pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
            for key, value in (params or {}).items():
                pairs = [(name, val) for name, val in pairs if name != key] + [(key, str(value))]
            url = urllib.parse.urlunsplit(parsed._replace(query=urllib.parse.urlencode(pairs)))
            headers = {"Content-Type": "application/json"} if isinstance(body, str) else {}
            if content_type:
                headers["Content-Type"] = content_type
            if self.config.get("authMethod") == "token":
                headers["Authorization"] = f"token {self.config.get('apiKey')}:{self.config.get('apiSecret')}"
            else:
                headers["Cookie"] = "sid=" + (self.sid or self.login())
            try:
                status, payload, content, response_headers = fetch(url, method=method, headers=headers, data=body.encode() if isinstance(body, str) else body, timeout=timeout or self.timeout)
            except (OSError, urllib.error.URLError) as error:
                timed_out = isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError)
                last_error = LmsError(f"The LMS did not respond ({'timed out' if timed_out else 'fetch failed'}).", uncertain=True)
                if attempt < attempts:
                    time.sleep(0.6 * 2 ** (attempt - 1))
                continue
            if status in (401, 403) and self.config.get("authMethod") != "token" and attempt == 1:
                self.sid = None
                continue
            if 200 <= status < 300:
                return {"data": content, "headers": response_headers} if raw else payload
            last_error = LmsError(frappe_message(payload) or f"The LMS answered {status}.", status=status)
            if status not in (502, 503, 504) or attempt == attempts:
                break
            time.sleep(0.6 * 2 ** (attempt - 1))
        raise last_error or RuntimeError("LMS request failed")

    def list_by_email(self, email):
        try:
            return list_from(self.request(self.config["methods"]["byEmail"], params={"email": email}))
        except LmsError as error:
            if error.status == 404:
                return []
            raise

    def test_connection(self):
        start = time.monotonic()
        if self.config.get("authMethod") != "token":
            self.login()
        self.list_by_email("connection-test@example.invalid")
        return {"ok": True, "milliseconds": int((time.monotonic() - start) * 1000)}

    def upload_file(self, *, data, filename, content_type=None):
        boundary = "----los-" + uuid.uuid4().hex
        # FormData escapes CR/LF and quotes in a multipart filename.
        name = filename.replace("\r", "%0D").replace("\n", "%0A").replace('"', "%22")
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: {content_type or "application/octet-stream"}\r\n\r\n'.encode() + data +
                f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="is_private"\r\n\r\n1\r\n--{boundary}--\r\n'.encode())
        answer = self.request(self.config["methods"]["upload"], method="POST", body=body, content_type=f"multipart/form-data; boundary={boundary}", timeout=120)
        url = answer.get("message", {}).get("file_url")
        if not url:
            raise LmsError("The LMS accepted the upload but returned no file URL.")
        return url

    def create_application(self, payload):
        answer = self.request(self.config["methods"]["create"], method="POST", body=dumps(payload), timeout=180, retry=False)
        message = answer.get("message")
        value = message if isinstance(message, dict) else {}
        return {"reference": value.get("name") or (value.get("data") or {}).get("name") or (value.get("application") or {}).get("name") or None, "response": message}

    def find_by_reference(self, email, reference):
        field = self.config.get("referenceField")
        return next((row for row in self.list_by_email(email) if row.get(field) == reference), None) if field else None

    def status_of(self, email, lms_reference, our_reference):
        field = self.config.get("referenceField")
        row = next((row for row in self.list_by_email(email) if row.get("name") == lms_reference or field and row.get(field) == our_reference), None)
        if row is None:
            return None
        status = row.get(self.config.get("statusField"))
        if status is None:
            status = row.get("status")
        from core.security._js import js_string
        return {"status": status, "disbursed": any(js_string(value).lower() == js_string(status).lower() for value in self.config.get("disbursedStatuses") or [])}

    def fetch_file(self, file_url):
        answer = self.request(file_url if file_url.startswith("/") else "/" + file_url, raw=True)
        return {"data": answer["data"], "contentType": next((value for key, value in answer["headers"].items() if key.lower() == "content-type"), None)}


def get_lms():
    config = get_lms_config()
    if not config or not lms_has_credentials(config):
        return None
    if config.get("provider") != "frappe":
        raise RuntimeError(f'Unknown LMS provider "{config.get("provider")}".')
    return Frappe(config)
