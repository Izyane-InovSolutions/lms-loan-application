"""A stand-in for the ZRA ZWS API (api/_lib/zra/client.js), for the partners-privacy-zra tests.

What the backend sends (client.js requestJson), every call with `Accept: application/json`,
`Content-Type: application/json` and `X-Api-Key: <apiKey>`:

  POST /zws/auth/login           {username, password}
  POST /zws/auth/refresh-token   {refreshToken}
  POST /zws/v1/taxpayer-lookup   {lookupType, lookupValue}     + Authorization: Bearer <accessToken>

and what it expects back:

  auth:    {header: {status: "SUCCESS"}, data: {accessToken, refreshToken, tokenType: "Bearer",
            expiresIn, refreshExpiresIn}}  (seconds); anything else is zra_auth_failed.
  lookup:  {header: {status: "SUCCESS"}, data: {tpin, name, idType, idNumber, brn}};
           404, or header.errorCode "5000", means not found. 401 → one forced re-login and a retry.

The client calls the ORIGIN of its base URL (it refuses a base URL with a path), so Node calls
these at the stub's root: /zws/…. They are registered under /zra/zws/… as well, the area's
prefix, for a backend that keeps the path of ZRA_BASE_URL.

Tests change the behaviour with configure(...) and must call reset() first (the
test_zra_uat.py fixture does). Tokens are numbered per reset (access-1, refresh-1, …), so
what the backend sends is predictable.
"""

import threading

from harness.stubs import route

API_KEY = "parity-zra-api-key"
USERNAME = "parity-zra-user"
PASSWORD = "parity-zra-password"

# Who ZRA knows. Keyed by (lookupType, lookupValue).
TAXPAYERS = {
    ("NRC", "123456/10/1"): {"tpin": "1001234567", "name": "THANDIWE BANDA", "idType": "NRC", "idNumber": "123456/10/1", "brn": None},
    ("TPIN", "2002345678"): {"tpin": "2002345678", "name": "ACME MINING LIMITED", "idType": "BRN", "idNumber": None, "brn": "120190001234"},
    ("PASSPORT", "ZP123456"): {"tpin": "1009876543", "name": "JOHN SMITH", "idType": "PASSPORT", "idNumber": "ZP123456", "brn": None},
}
# Not found, answered with 200 and errorCode 5000 instead of a 404.
NOT_FOUND_5000 = {("BRN", "000000000000")}

_lock = threading.Lock()
_state: dict = {}


def reset() -> None:
    with _lock:
        _state.clear()
        _state.update({
            "access_seconds": 3600,
            "refresh_seconds": 86400,
            "token_type": "Bearer",
            "counter": 0,
            "access": {},  # live access token -> True
            "refresh": set(),  # live refresh tokens
            "reject": set(),  # access tokens the lookup answers with 401
            "reject_all": False,  # every lookup answers 401
            "fail": {},  # "login" | "refresh" | "lookup" -> (status, body), answered instead
        })


reset()


def configure(**changes) -> None:
    with _lock:
        _state.update(changes)


def reject_current_token() -> None:
    """The newest access token is refused (401) from now on, as if ZRA revoked it."""
    with _lock:
        _state["reject"].add(f"access-{_state['counter']}")


def _issue() -> dict:
    with _lock:
        _state["counter"] += 1
        n = _state["counter"]
        access, refresh = f"access-{n}", f"refresh-{n}"
        _state["access"][access] = True
        _state["refresh"].add(refresh)
        return {"header": {"status": "SUCCESS", "message": "Authenticated"}, "data": {
            "accessToken": access, "refreshToken": refresh, "tokenType": _state["token_type"],
            "expiresIn": _state["access_seconds"], "refreshExpiresIn": _state["refresh_seconds"],
        }}


def _failure(kind: str):
    with _lock:
        return _state["fail"].get(kind)


def _bad_key(request) -> bool:
    return request.headers.get("x-api-key") != API_KEY


def login(request):
    if failure := _failure("login"):
        return failure
    if _bad_key(request):
        return 403, {"header": {"status": "FAILED", "errorCode": "4030", "message": "Invalid API key"}}
    body = request.json() or {}
    if body.get("username") != USERNAME or body.get("password") != PASSWORD:
        return 200, {"header": {"status": "FAILED", "errorCode": "4010", "message": "Invalid credentials"}}
    return 200, _issue()


def refresh_token(request):
    if failure := _failure("refresh"):
        return failure
    if _bad_key(request):
        return 403, {"header": {"status": "FAILED", "errorCode": "4030", "message": "Invalid API key"}}
    token = (request.json() or {}).get("refreshToken")
    with _lock:
        known = token in _state["refresh"]
        if known:
            _state["refresh"].discard(token)
    if not known:
        return 200, {"header": {"status": "FAILED", "errorCode": "4011", "message": "Invalid refresh token"}}
    return 200, _issue()


def taxpayer_lookup(request):
    if _bad_key(request):
        return 403, {"header": {"status": "FAILED", "errorCode": "4030", "message": "Invalid API key"}}
    token = request.headers.get("authorization", "").removeprefix("Bearer ")
    with _lock:
        refused = _state["reject_all"] or token in _state["reject"] or token not in _state["access"]
    if refused:
        return 401, {"header": {"status": "FAILED", "errorCode": "4012", "message": "Invalid or expired token"}}
    if failure := _failure("lookup"):
        return failure
    body = request.json() or {}
    key = (body.get("lookupType"), body.get("lookupValue"))
    if key in NOT_FOUND_5000:
        return 200, {"header": {"status": "FAILED", "errorCode": "5000", "message": "Taxpayer not found"}}
    if key not in TAXPAYERS:
        return 404, {"header": {"status": "FAILED", "errorCode": "5000", "message": "Taxpayer not found"}}
    return 200, {"header": {"status": "SUCCESS"}, "data": dict(TAXPAYERS[key])}


for _prefix in ("/zws", "/zra/zws"):
    route("POST", f"{_prefix}/auth/login")(login)
    route("POST", f"{_prefix}/auth/refresh-token")(refresh_token)
    route("POST", f"{_prefix}/v1/taxpayer-lookup")(taxpayer_lookup)
