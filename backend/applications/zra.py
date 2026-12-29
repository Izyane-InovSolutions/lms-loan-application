"""ZWS client with shared pacing, encrypted database tokens and Redis renewal lock."""
import hashlib
import math
import os
import time
import uuid
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from django.db import connection

from ai.transport import fetch, response_json
from core.kv import kv
from core.security._js import js_string, js_trim, js_truthy, json_stringify, now_ms
from core.security.secrets import decrypt_secret, encrypt_secret
from core.settings_store import get_setting
from staff.views.users import js_to_number


class ZraError(Exception):
    def __init__(self, message, code="zra_failed"):
        super().__init__(message)
        self.code = code


def read_config():
    timeout = js_to_number(os.environ.get("ZRA_REQUEST_TIMEOUT_SECONDS", ""))
    return {"baseUrl": os.environ.get("ZRA_BASE_URL", "").strip(), "apiKey": os.environ.get("ZRA_API_KEY", ""),
            "username": os.environ.get("ZRA_USERNAME", "").strip(), "password": os.environ.get("ZRA_PASSWORD", ""),
            "timeoutSeconds": timeout if js_truthy(timeout) else 10}


def get_config():
    saved = get_setting("zra")
    return {"source": "database", "config": {key: saved[key] for key in ("baseUrl", "apiKey", "username", "password", "timeoutSeconds")}} if saved.get("enabled") else {"source": "environment", "config": read_config()}


def missing_config(config):
    return [name for key, name in (("baseUrl", "ZRA_BASE_URL"), ("apiKey", "ZRA_API_KEY"), ("username", "ZRA_USERNAME"), ("password", "ZRA_PASSWORD")) if not js_truthy(config.get(key))]


def checked_base_url(value):
    try:
        url = urlsplit(value.replace("\\", "/"))
        if not url.scheme or not url.hostname:
            raise ValueError()
        port = url.port
    except (ValueError, AttributeError):
        raise ZraError("ZRA_BASE_URL must be a valid HTTPS origin.", "zra_not_configured") from None
    uat = all(os.environ.get(name) == "true" for name in ("ZRA_ALLOW_HTTP_UAT", "ZRA_UAT_MODE", "ZRA_UAT_SMOKE_ENABLED")) and os.environ.get("NODE_ENV") in ("development", "test") and os.environ.get("VERCEL_ENV") != "production" and not os.environ.get("VERCEL")
    if not (url.scheme == "https" or (url.scheme == "http" and uat)) or url.username or url.password or url.path not in ("", "/") or url.query or url.fragment:
        raise ZraError("ZRA_BASE_URL must be HTTPS; HTTP is allowed only with explicit local UAT enabled.", "zra_not_configured")
    host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname.lower()
    if port and port != {"http": 80, "https": 443}.get(url.scheme):
        host += f":{port}"
    return urlunsplit((url.scheme, host, "", "", ""))


def checked_endpoint(value, base):
    if not isinstance(value, str) or not value.startswith("/"):
        raise ZraError("ZRA request paths must be relative to the configured ZRA origin.", "zra_invalid_endpoint")
    target = urljoin(base + "/", value.replace("\\", "/"))
    url = urlsplit(target)
    if f"{url.scheme}://{url.netloc}" != base or not url.path.startswith("/zws/"):
        raise ZraError("ZRA request paths must target a ZWS resource on the configured origin.", "zra_invalid_endpoint")
    return target


def token_response(body, now):
    body = body if isinstance(body, dict) else {}
    data = body.get("data")
    if body.get("header", {}).get("status") != "SUCCESS" or not isinstance(data, (dict, list)) or not js_truthy(data):
        raise ZraError("ZRA authentication was rejected.", "zra_auth_failed")
    data = data if isinstance(data, dict) else {}
    if js_string(data.get("tokenType") or "").lower() != "bearer":
        raise ZraError("ZRA returned an unsupported token type.", "zra_malformed_response")
    access, refresh = (js_to_number(data.get(key)) for key in ("expiresIn", "refreshExpiresIn"))
    if not all(math.isfinite(value) and value > 0 for value in (access, refresh)):
        raise ZraError("ZRA returned invalid token expiry details.", "zra_malformed_response")
    result = {"accessExpiresAt": now + access * 1000, "refreshExpiresAt": now + refresh * 1000}
    for key, label in (("accessToken", "access token"), ("refreshToken", "refresh token")):
        value = data.get(key)
        if not isinstance(value, str) or not value or "\r" in value or "\n" in value:
            raise ZraError(f"ZRA returned an invalid {label}.", "zra_malformed_response")
        result[key] = value
    return result


class TokenStore:
    def get(self, key):
        with connection.cursor() as cursor:
            cursor.execute("select value->>'encrypted' from settings where key=%s", [key])
            row = cursor.fetchone()
        return row[0] if row else None
    def set(self, key, encrypted):
        with connection.cursor() as cursor:
            cursor.execute("insert into settings (key,value,updated_at) values (%s,%s::jsonb,now()) on conflict (key) do update set value=excluded.value,updated_at=excluded.updated_at", [key, json_stringify({"encrypted": encrypted})])


class ZraClient:
    def __init__(self, config=None, *, kv_store=None, token_store=None, now=None, sleep=None, fetch_impl=None, encrypt=None, decrypt=None, request_gate=None):
        self.config = config if config is not None else read_config()
        missing = missing_config(self.config)
        if missing:
            raise ZraError(f"ZRA is not configured (missing {', '.join(missing)}).", "zra_not_configured")
        self.base = checked_base_url(self.config["baseUrl"])
        timeout = js_to_number(self.config.get("timeoutSeconds"))
        self.timeout = timeout * 1000 if math.isfinite(timeout) and timeout > 0 else 15000
        self.kv, self.store = kv_store or kv, token_store or TokenStore()
        self.now, self.sleep = now or now_ms, sleep or (lambda ms: time.sleep(ms / 1000))
        self.fetch, self.encrypt, self.decrypt = fetch_impl or fetch, encrypt or encrypt_secret, decrypt or decrypt_secret
        self.gate = request_gate or self.acquire_slot
        scope = json_stringify([self.base, self.config["apiKey"], self.config["username"]])
        self.key = "los:zra:tokens:" + hashlib.sha256(scope.encode()).hexdigest()[:24]
        self.lock_key, self.tokens = self.key + ":lock", None

    def acquire_slot(self):
        deadline = self.now() + self.timeout
        while self.now() < deadline:
            try:
                if self.kv.set("los:zra:request-gate", str(uuid.uuid4()), nx=True, ex=2) is not None:
                    return
            except Exception:
                raise ZraError("ZRA request pacing is unavailable; the request was not sent.", "zra_rate_gate_failed") from None
            self.sleep(100)
        raise ZraError("ZRA request pacing timed out; retry shortly.", "zra_rate_limited")

    def request_json(self, path, *, body=None, access_token=None, method="POST"):
        url = checked_endpoint(path, self.base)
        self.gate()
        try:
            response = self.fetch(url, method=method, headers={"Accept": "application/json", "Content-Type": "application/json", "X-Api-Key": self.config["apiKey"], **({"Authorization": f"Bearer {access_token}"} if access_token else {})}, data=json_stringify(body).encode() if body is not None else None, timeout_ms=self.timeout, follow_redirects=False)
            if response.is_redirect:
                raise OSError("Redirect refused")
        except (TimeoutError, httpx.TimeoutException):
            raise ZraError("ZRA did not respond before the request timed out.", "zra_timeout") from None
        except Exception:
            raise ZraError("ZRA could not be reached. Check the server network and VPN access.", "zra_unreachable") from None
        status = response.status_code
        if status == 404 and path.endswith("/taxpayer-lookup"):
            return {"notFound": True}
        errors = {401: ("ZRA rejected the access token.", "zra_unauthorized"), 403: ("ZRA rejected the credentials or access token.", "zra_auth_failed"), 429: ("ZRA rate limit reached. Wait before trying again.", "zra_rate_limited")}
        if status in errors:
            raise ZraError(*errors[status])
        if not response.is_success:
            raise ZraError("ZRA returned an unsuccessful response.", "zra_upstream_error")
        try:
            return response_json(response)
        except ValueError:
            raise ZraError("ZRA returned a response that was not valid JSON.", "zra_malformed_response") from None

    def read_tokens(self):
        import json
        try:
            raw = self.store.get(self.key)
        except Exception:
            raise ZraError("The shared ZRA token store is unavailable.", "zra_token_store_failed") from None
        if not raw:
            return None
        try:
            value = json.loads(self.decrypt(raw) or "null")
            if isinstance(value, dict) and all(isinstance(value.get(key), str) for key in ("accessToken", "refreshToken")) and all(isinstance(value.get(key), (int, float)) and not isinstance(value[key], bool) and math.isfinite(value[key]) for key in ("accessExpiresAt", "refreshExpiresAt")):
                return value
        except (ValueError, TypeError):
            pass
        return None

    def renew_tokens(self, force_login=False):
        deadline = self.now() + 30000
        while self.now() < deadline:
            owner = str(uuid.uuid4())
            try:
                acquired = self.kv.set(self.lock_key, owner, nx=True, ex=60)
            except Exception:
                raise ZraError("The shared ZRA token lock is unavailable.", "zra_token_store_failed") from None
            if acquired is not None:
                try:
                    latest = self.read_tokens()
                    if not force_login and latest and latest["accessExpiresAt"] > self.now() + 60000:
                        self.tokens = latest
                        return latest
                    if not force_login and latest and latest["refreshExpiresAt"] > self.now() + 60000:
                        answer = self.request_json("/zws/auth/refresh-token", body={"refreshToken": latest["refreshToken"]})
                    else:
                        answer = self.request_json("/zws/auth/login", body={"username": self.config["username"], "password": self.config["password"]})
                    self.tokens = token_response(answer, self.now())
                    try:
                        encrypted = self.encrypt(json_stringify(self.tokens))
                        if not encrypted:
                            raise ValueError()
                        self.store.set(self.key, encrypted)
                    except Exception:
                        raise ZraError("ZRA tokens could not be stored securely.", "zra_token_store_failed") from None
                    return self.tokens
                finally:
                    try:
                        if self.kv.get(self.lock_key) == owner:
                            self.kv.delete(self.lock_key)
                    except Exception:
                        pass
            self.sleep(100)
        raise ZraError("Another request is refreshing ZRA credentials; retry shortly.", "zra_auth_busy")

    def access_token(self, force_login=False):
        if not os.environ.get("LOS_SECRETS_KEY", "").strip():
            raise ZraError("Set LOS_SECRETS_KEY to encrypt ZRA tokens before running a lookup.", "zra_not_configured")
        if not force_login and self.tokens and self.tokens["accessExpiresAt"] > self.now() + 60000:
            return self.tokens["accessToken"]
        return self.renew_tokens(force_login)["accessToken"]

    def authenticate(self, *, force=False):
        self.access_token(force)
        return {"authenticated": True}

    def authenticated_request(self, path, *, body=None, method="GET"):
        try:
            return self.request_json(path, body=body, method=method, access_token=self.access_token())
        except ZraError as error:
            if error.code != "zra_unauthorized":
                raise
            return self.request_json(path, body=body, method=method, access_token=self.access_token(True))

    def make_request(self, endpoint, *, method="GET", data=None):
        checked_endpoint(endpoint, self.base)
        body = self.authenticated_request(endpoint, method=method, body=data)
        body = body if isinstance(body, dict) else {}
        if body.get("header", {}).get("status") and body["header"]["status"] != "SUCCESS":
            raise ZraError("ZRA returned an unsuccessful response.", "zra_request_failed")
        return body.get("data")

    def lookup(self, lookup_type, lookup_value):
        if lookup_type not in ("TPIN", "NRC", "PASSPORT", "BRN"):
            raise ZraError("Choose TPIN, NRC, PASSPORT, or BRN for the lookup type.", "zra_invalid_lookup")
        if not isinstance(lookup_value, str) or not js_trim(lookup_value) or len(js_trim(lookup_value).encode("utf-16-le")) // 2 > 100:
            raise ZraError("Enter a lookup value of no more than 100 characters.", "zra_invalid_lookup")
        body = self.authenticated_request("/zws/v1/taxpayer-lookup", method="POST", body={"lookupType": lookup_type, "lookupValue": js_trim(lookup_value)})
        body = body if isinstance(body, dict) else {}
        if body.get("notFound") or js_string(body.get("header", {}).get("errorCode") or "") == "5000":
            return {"found": False}
        data = body.get("data")
        if body.get("header", {}).get("status") != "SUCCESS" or not isinstance(data, (dict, list)) or not js_truthy(data):
            raise ZraError("ZRA did not return a successful taxpayer lookup.", "zra_lookup_failed")
        if not isinstance(data, dict) or not all(isinstance(data.get(key), str) and js_trim(data[key]) for key in ("tpin", "name")):
            raise ZraError("ZRA returned an incomplete taxpayer record.", "zra_malformed_response")
        return {"found": True, "taxpayer": {"tpin": js_trim(data["tpin"]), "name": js_trim(data["name"]), **{key: data.get(key) if isinstance(data.get(key), str) else None for key in ("idType", "idNumber", "brn")}}}
