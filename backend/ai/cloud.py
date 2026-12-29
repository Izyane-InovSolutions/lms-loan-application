"""Google JWT-bearer tokens and AWS SigV4 (api/_lib/ai/cloud/*)."""
import base64
import datetime as dt
import hashlib
import hmac
import math
import re
from urllib.parse import quote, urlencode

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from core.kv import kv
from core.security._js import iso_string, js_string, js_trim, js_truthy, json_stringify, now_ms
from staff.views.users import js_to_number
from .transport import fetch, parse_json, response_json


def encoded(value):
    return base64.urlsafe_b64encode(value if isinstance(value, bytes) else value.encode("utf-8")).decode().rstrip("=")


def parse_service_account(raw):
    try:
        account = parse_json(raw)
    except (ValueError, TypeError):
        raise ValueError("The service account key is not valid JSON. Paste the whole file Google gave you.") from None
    if not isinstance(account, dict) or account.get("type") != "service_account" or not account.get("client_email") or not account.get("private_key"):
        raise ValueError("That JSON is not a service account key (it needs client_email and private_key).")
    return account


def google_access_token(raw, *, timeout_ms=15000):
    account = parse_service_account(raw)
    key = "los:cache:google-token:" + hashlib.sha256(account["client_email"].encode()).hexdigest()
    try:
        cached = kv.get(key)
    except Exception:
        cached = None
    if isinstance(cached, dict) and cached.get("expiresAt", 0) > now_ms() + 60000:
        return cached["token"]
    now = math.floor(now_ms() / 1000)
    uri = account.get("token_uri") or "https://oauth2.googleapis.com/token"
    unsigned = encoded(json_stringify({"alg": "RS256", "typ": "JWT"})) + "." + encoded(json_stringify({"iss": account["client_email"], "scope": "https://www.googleapis.com/auth/cloud-platform", "aud": uri, "iat": now, "exp": now + 3600}))
    private_key = serialization.load_pem_private_key(account["private_key"].encode(), password=None)
    signature = private_key.sign(unsigned.encode(), padding.PKCS1v15(), hashes.SHA256())
    data = urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": unsigned + "." + encoded(signature)}).encode()
    response = fetch(uri, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"}, data=data, timeout_ms=timeout_ms)
    try:
        body = response_json(response)
    except ValueError:
        body = {}
    if not response.is_success or not body.get("access_token"):
        raise ValueError(f"Google sign-in failed ({response.status_code}): {body.get('error_description') or body.get('error') or 'no token returned'}")
    duration = js_to_number(body["expires_in"] if js_truthy(body.get("expires_in")) else 3600)
    try:
        kv.set(key, {"token": body["access_token"], "expiresAt": now_ms() + duration * 1000}, ex=max(1, math.ceil(duration)))
    except Exception:
        pass
    return body["access_token"]


def sign_aws_request(*, host, region, service, access_key_id, secret_access_key, method="POST", path="/", headers=None, body="", now=None, sign_payload_header=True):
    now = now or dt.datetime.now(dt.timezone.utc)
    date_time = re.sub(r"[:-]|\.[0-9]{3}", "", iso_string(now))
    date = date_time[:8]
    def sha(value):
        return hashlib.sha256(value.encode("utf-8")).hexdigest()
    def digest(key, value):
        return hmac.new(key if isinstance(key, bytes) else key.encode(), value.encode(), hashlib.sha256).digest()
    payload_hash = sha(body)
    request_path = "/".join(quote(segment, safe="-_.~") for segment in path.split("/"))
    canonical_path = "/".join(quote(segment, safe="-_.~") for segment in request_path.split("/"))
    signed = {**(headers or {}), "host": host, "x-amz-date": date_time, **({"x-amz-content-sha256": payload_hash} if sign_payload_header else {})}
    names = sorted(name.lower() for name in signed)
    lookup = {name.lower(): re.sub(r"\s+", " ", js_trim(js_string(value))) for name, value in signed.items()}
    canonical_headers = "".join(name + ":" + lookup[name] + "\n" for name in names)
    signed_headers = ";".join(names)
    canonical = "\n".join((method, canonical_path, "", canonical_headers, signed_headers, payload_hash))
    scope = f"{date}/{region}/{service}/aws4_request"
    to_sign = "\n".join(("AWS4-HMAC-SHA256", date_time, scope, sha(canonical)))
    signing_key = digest(digest(digest(digest("AWS4" + secret_access_key, date), region), service), "aws4_request")
    signature = hmac.new(signing_key, to_sign.encode(), hashlib.sha256).hexdigest()
    send = {key: value for key, value in signed.items() if key != "host"}
    send["Authorization"] = f"AWS4-HMAC-SHA256 Credential={access_key_id}/{scope}, SignedHeaders={signed_headers}, Signature={signature}"
    return {"url": f"https://{host}{request_path}", "headers": send}


def aws_post(*, body, timeout_ms, **kwargs):
    request = sign_aws_request(body=body, **kwargs)
    return fetch(request["url"], method="POST", headers=request["headers"], data=body.encode("utf-8"), timeout_ms=timeout_ms)
