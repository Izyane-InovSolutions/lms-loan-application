"""core.security and core.kv against values produced by the Node backend itself.

Two kinds of test:

* **vectors**: ``tests/vectors/vectors.json`` was written by ``tests/vectors/make_vectors.mjs``
  from the real ``api/_lib`` code with fixed inputs, fixed randomness and
  ``LOS_SECRETS_KEY=compat-vectors-key``. Python must produce the same bytes or accept the
  same values. Regenerate (repo root, explicit env only)::

      env -i PATH="$PATH" SYSTEMROOT="$SYSTEMROOT" LOS_SECRETS_KEY=compat-vectors-key \\
          node backend/tests/vectors/make_vectors.mjs

* **live round trips**: Python-made values are checked by Node (``tests/vectors/node_check.mjs``,
  run with ``node``), and sessions / KV values are exchanged through a parity stack's Postgres
  and Redis (``bash backend/parity/stack.sh up 3``, then run pytest with
  ``DATABASE_URL=postgres://los:parity@127.0.0.1:55462/los_parity``: the session tests use
  pytest-django's test database, which Node is pointed at too). Redis defaults to slot 3's
  (override with ``LOS_COMPAT_REDIS_URL``). Skipped when node or the stack is unavailable.
  ``test_python_values_accepted_by_node`` also checks Node's recorded verdicts
  (``tests/golden/fixtures/test_security_compat.json``), so it runs without Node too.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import socket
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

from core.http import HttpError
from core.kv import KV, decode
from core.security import _js, otp, passwords, ratelimit, seal, secrets, sessions, tokens, totp
from core.security.client_ip import client_ip
from tests import golden

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
VECTORS = json.loads((HERE / "vectors" / "vectors.json").read_text(encoding="utf-8"))
KEY = VECTORS["key"]

REDIS_URL = os.environ.get("LOS_COMPAT_REDIS_URL", "redis://127.0.0.1:56409")
MODULE = "test_security_compat"


@pytest.fixture(autouse=True)
def _security_settings(settings):
    settings.LOS_SECRETS_KEY = KEY
    settings.IS_PRODUCTION = False
    settings.SESSION_COOKIE_SECURE_SETTING = ""
    settings.CLIENT_IP_HEADER = ""


def feed(monkeypatch, module, chunks):
    """Makes ``module._random.token_bytes`` return the given hex chunks in order."""
    queue = [bytes.fromhex(chunk) for chunk in chunks]

    def token_bytes(n):
        chunk = queue.pop(0)
        assert len(chunk) == n
        return chunk

    monkeypatch.setattr(module._random, "token_bytes", token_bytes)
    return queue


def lone_surrogates_as_replacement(text):
    return "".join("�" if "\ud800" <= ch <= "\udfff" else ch for ch in text)


def fake_request(headers=None, remote=None):
    meta = {}
    for name, value in (headers or {}).items():
        meta["HTTP_" + name.upper().replace("-", "_")] = value
    if remote:
        meta["REMOTE_ADDR"] = remote
    return SimpleNamespace(META=meta)


def node_result(result):
    """``{ok: value}`` → ("ok", value); ``{error, ...}`` → ("error", message)."""
    return ("ok", result["ok"]) if "ok" in result else ("error", result["error"])


# ==============================================================================================
# Passwords
# ==============================================================================================


@pytest.mark.parametrize("vector", VECTORS["passwordHashes"], ids=lambda v: v["password"][:20])
def test_password_hash_is_byte_identical(vector):
    assert passwords.hash_password(vector["password"], _salt=vector["salt"]) == vector["stored"]
    assert passwords.verify_password(vector["password"], vector["stored"]) is True
    assert passwords.verify_password(vector["password"] + "x", vector["stored"]) is False


@pytest.mark.parametrize("vector", VECTORS["passwordValidation"], ids=lambda v: repr(v["input"])[:20])
def test_password_validation(vector):
    if "ok" in vector["result"]:
        passwords.validate_password(vector["input"])
    else:
        with pytest.raises(HttpError) as raised:
            passwords.validate_password(vector["input"])
        assert (raised.value.status, raised.value.message, raised.value.code) == (
            vector["result"]["status"],
            vector["result"]["error"],
            vector["result"]["code"],
        )


@pytest.mark.parametrize("index", range(len(VECTORS["passwordVerify"])))
def test_password_verify_edge_cases(index):
    vector = VECTORS["passwordVerify"][index]
    stored = vector["stored"]
    key = str(stored).split(":")[1] if stored and ":" in str(stored) else ""
    if stored and not passwords._WELL_FORMED_KEY.fullmatch(key):
        # Owner's decision: a malformed stored hash never verifies. Node decodes it leniently, so
        # a truncated or invalid hash (even `salt:zz`) can accept the password, or any password.
        assert passwords.verify_password(vector["password"], stored) is False
    else:
        assert passwords.verify_password(vector["password"], stored) is vector["result"]["ok"]


def test_malformed_hash_never_accepts_any_password():
    for stored in ["0" * 32 + ":zz", "0" * 32 + ":", "0" * 32 + ":" + "a" * 127, "0" * 32 + ":" + "a" * 130]:
        assert passwords.verify_password("anything at all", stored) is False


def test_dummy_verify_always_false():
    assert passwords.verify_against_dummy("not-a-real-password-for-timing") is False
    assert passwords.verify_against_dummy(None) is False
    assert passwords._dummy_hash and len(passwords._dummy_hash) == 32 + 1 + 128


def test_new_password_hash_format():
    stored = passwords.hash_password("a long enough password")
    salt, key = stored.split(":")
    assert len(salt) == 32 and len(key) == 128 and stored == stored.lower()


# ==============================================================================================
# Tokens
# ==============================================================================================


def test_new_token_and_generate_token_bytes(monkeypatch):
    feed(monkeypatch, tokens, [v["bytes"] for v in VECTORS["newTokens"]] + [v["bytes"] for v in VECTORS["generateTokens"]])
    for vector in VECTORS["newTokens"]:
        assert tokens.new_token() == vector["token"]
    for vector in VECTORS["generateTokens"]:
        assert tokens.generate_token() == vector["token"]


def test_token_shapes():
    assert len(tokens.new_token()) == 43 and "=" not in tokens.new_token()
    assert tokens.OPAQUE_TOKEN_PATTERN.match(tokens.generate_token())
    for _ in range(200):
        code = tokens.generate_otp_code()
        assert len(code) == 6 and 100000 <= int(code) <= 999999
    for sample in VECTORS["otpCodeSamples"]:
        assert len(sample) == 6 and sample[0] != "0"
    for sample in VECTORS["referralSamples"] + [tokens.new_referral_code()]:
        assert len(sample) == 8 and set(sample) <= set(tokens.REFERRAL_ALPHABET)


@pytest.mark.parametrize("vector", VECTORS["hashToken"], ids=lambda v: repr(v["input"])[:20])
def test_hash_token(vector):
    assert tokens.hash_token(vector["input"]) == vector["hash"]


@pytest.mark.parametrize("vector", VECTORS["normalizeEmail"], ids=lambda v: repr(v["input"])[:20])
def test_normalize_email(vector):
    assert tokens.normalize_email(vector["input"]) == vector["result"]


# ==============================================================================================
# Secrets
# ==============================================================================================


@pytest.mark.parametrize("vector", VECTORS["encrypt"], ids=lambda v: repr(v["plain"])[:20])
def test_encrypt_is_byte_identical(vector):
    import base64

    iv = base64.b64decode(vector["iv"])
    assert secrets.encrypt_secret(vector["plain"], _iv=iv) == vector["stored"]
    assert secrets.decrypt_secret(vector["stored"]) == _js.js_string(vector["plain"])


def test_encrypt_nothing():
    assert VECTORS["encryptNull"] == [None, None, None]
    assert secrets.encrypt_secret(None) is None and secrets.encrypt_secret("") is None


def test_node_random_encryptions_decrypt():
    for vector in VECTORS["encryptRandom"]:
        assert secrets.decrypt_secret(vector["stored"]) == vector["plain"]


@pytest.mark.parametrize("index", range(len(VECTORS["decrypt"])))
def test_decrypt_edge_cases(index):
    vector = VECTORS["decrypt"][index]
    assert secrets.decrypt_secret(vector["stored"]) == vector["result"]


def test_dev_key_and_wrong_key(settings):
    assert secrets.decrypt_secret(VECTORS["devKey"]["stored"]) == VECTORS["devKey"]["decryptWithConfiguredKey"] is None
    settings.LOS_SECRETS_KEY = ""
    assert secrets.decrypt_secret(VECTORS["devKey"]["stored"]) == "dev secret"


@pytest.mark.parametrize("label", list(VECTORS["sealKeys"]))
def test_seal_keys_and_key_trimming(settings, label):
    vector = VECTORS["sealKeys"][label]
    settings.LOS_SECRETS_KEY = vector["env"]
    assert secrets.seal_key("signature").hex() == vector["signature"]
    assert secrets.seal_key("data-request-subject").hex() == vector["subject"]
    assert secrets.decrypt_secret(vector["encrypted"]) == "k"


def test_deployed_without_key(settings):
    settings.LOS_SECRETS_KEY = ""
    settings.IS_PRODUCTION = True
    vector = VECTORS["deployedWithoutKey"]
    assert secrets.seal_key("signature") is vector["sealKey"] is None
    assert secrets.decrypt_secret(VECTORS["decrypt"][0]["stored"]) is vector["decrypt"] is None
    with pytest.raises(secrets.SecretsKeyMissing, match=vector["encrypt"]["error"]):
        secrets.encrypt_secret("x")
    with pytest.raises(_js.JsTypeError):
        seal.hash_data_request_subject("a@b.co")
    assert seal.seal_of(VECTORS["seal"][0]["row"]) is None


def test_settings_secret_merge_rules():
    stored = {"apiKey": "enc:v1:old"}
    assert secrets.next_secret_value({}, stored, "apiKey") == "enc:v1:old"
    assert secrets.next_secret_value({"apiKey": ""}, stored, "apiKey") == "enc:v1:old"
    assert secrets.next_secret_value({"apiKey": None}, stored, "apiKey") is None
    assert secrets.next_secret_value({}, {}, "apiKey") is None
    fresh = secrets.next_secret_value({"apiKey": "new"}, stored, "apiKey")
    assert secrets.decrypt_secret(fresh) == "new"
    assert secrets.read_secret("plain text") == "" and secrets.read_secret(fresh) == "new"
    assert secrets.is_encrypted(fresh) and not secrets.is_encrypted("plain")


# ==============================================================================================
# Seal
# ==============================================================================================


def python_row(row, *, snake=False, extra_micro=456):
    """The Node row as Django would hold it: a datetime with microseconds (truncated by the seal)."""
    out = dict(row)
    signed = dt.datetime.fromisoformat(row["signedAt"].replace("Z", "+00:00"))
    out["signedAt"] = signed + dt.timedelta(microseconds=extra_micro)
    if snake:
        out = {seal._SNAKE.get(k, k): v for k, v in out.items()}
    return out


@pytest.mark.parametrize("vector", VECTORS["seal"], ids=lambda v: v["row"]["id"][:12])
def test_sealed_fields_and_seal(vector):
    for snake in (False, True):
        row = python_row(vector["row"], snake=snake)
        assert seal.sealed_fields(row) == vector["fields"]
        assert seal.seal_of(row) == vector["seal"]
        assert seal.verify_seal({**row, "seal": vector["seal"]}) is True
    tampered = python_row(vector["row"])
    tampered["signerName"] = tampered["signerName"] + "x"
    assert seal.verify_seal({**tampered, "seal": vector["seal"]}) is vector["verifyTampered"] is False


def test_seal_on_a_model_like_object():
    vector = VECTORS["seal"][1]
    row = python_row(vector["row"], snake=True)
    row["captured_by"] = uuid.UUID(row["captured_by"])
    assert seal.seal_of(SimpleNamespace(**row)) == vector["seal"]


def test_verify_seal_edges():
    edge = VECTORS["verifySealEdge"]
    row = python_row(VECTORS["seal"][0]["row"])
    assert seal.verify_seal({**row, "seal": None}) is edge["unsealed"] is None
    assert seal.verify_seal({**row, "seal": "abc"}) is edge["wrongLength"] is False
    assert seal.verify_seal(None) is edge["noRow"] is None


@pytest.mark.parametrize("vector", VECTORS["subjectHash"], ids=lambda v: v["email"])
def test_data_request_subject_hash(vector):
    assert seal.hash_data_request_subject(vector["email"]) == vector["hash"]


# ==============================================================================================
# JS formatting primitives
# ==============================================================================================


@pytest.mark.parametrize("vector", VECTORS["numbers"], ids=lambda v: v["string"])
def test_number_formatting(vector):
    value = {"NaN": float("nan"), "Infinity": float("inf"), "-Infinity": float("-inf")}.get(vector["value"], vector["value"])
    if vector["string"] == "0" and isinstance(value, (int, float)) and str(value).startswith("-"):
        value = -0.0
    assert _js.json_stringify(value) == vector["json"]
    assert _js.js_string(value) == vector["string"]
    assert _js.json_stringify(float(value)) == vector["json"]


@pytest.mark.parametrize("vector", VECTORS["pgTimestamps"], ids=lambda v: v["text"])
def test_timestamps_truncate_to_ms_like_v8(vector):
    parsed = dt.datetime.fromisoformat(vector["text"])
    assert _js.iso_string(parsed) == vector["iso"]
    assert _js.iso_string(_js.truncate_to_ms(parsed)) == vector["iso"]


@pytest.mark.parametrize("vector", VECTORS["jsonStrings"], ids=lambda v: repr(v["value"])[:12])
def test_string_escaping(vector):
    assert _js.json_stringify(vector["value"]) == vector["json"]


def test_iso_string_extremes():
    assert _js.iso_string(0) == "1970-01-01T00:00:00.000Z"
    assert _js.iso_string(-62198755200000) == "-000001-01-01T00:00:00.000Z"
    assert _js.iso_string(253402300800000) == "+010000-01-01T00:00:00.000Z"
    with pytest.raises(_js.JsTypeError):
        _js.iso_string(8.64e15 + 1)


# ==============================================================================================
# TOTP
# ==============================================================================================


@pytest.mark.parametrize("vector", VECTORS["totp"]["codes"], ids=lambda v: f"{v['secret'][:6]}@{v['time']}")
def test_totp_codes(vector):
    assert totp.totp_code(vector["secret"], vector["time"]) == vector["code"]


@pytest.mark.parametrize("vector", VECTORS["totp"]["match"], ids=lambda v: repr(v["code"]))
def test_totp_match_window(vector):
    assert totp.match_totp(vector["secret"], vector["code"], vector["now"]) == vector["step"]


def test_base32():
    assert totp.base32_encode(b"12345678901234567890") == VECTORS["totp"]["rfcSecret"]
    for vector in VECTORS["totp"]["base32Encode"]:
        assert totp.base32_encode(bytes.fromhex(vector["hex"])) == vector["text"]
    for vector in VECTORS["totp"]["base32Decode"]:
        if "error" in vector:
            with pytest.raises(ValueError, match=vector["error"]):
                totp.base32_decode(vector["text"])
        else:
            assert totp.base32_decode(vector["text"]).hex() == vector["hex"]
    assert len(totp.new_totp_secret()) == 32


def test_otpauth_url():
    for vector in VECTORS["totp"]["otpauth"]:
        assert totp.otpauth_url(**vector["args"]) == vector["url"]


def test_recovery_codes(monkeypatch):
    vector = VECTORS["totp"]["recovery"]
    feed(monkeypatch, totp, vector["bytes"])
    made = totp.new_recovery_codes()
    assert made == {"codes": vector["codes"], "hashes": vector["hashes"]}
    for case in VECTORS["totp"]["useRecovery"]:
        assert totp.use_recovery_code(vector["hashes"], case["code"]) == case["remaining"]
    assert totp.use_recovery_code(None, vector["codes"][0]) is VECTORS["totp"]["useRecoveryNotArray"] is None


class MemoryKV:
    """Just enough of core.kv.KV for unit tests (values round-trip through the real encoding)."""

    def __init__(self):
        self.data, self.ttl = {}, {}

    def get(self, key):
        return decode(self.data.get(key))

    def set(self, key, value, *, ex=None, **_):
        from core.kv import encode

        self.data[key] = encode(value)
        self.ttl[key] = ex
        return "OK"

    def delete(self, *keys):
        return sum(self.data.pop(k, None) is not None for k in keys)

    def incr(self, key):
        self.data[key] = str(int(self.data.get(key, "0")) + 1)
        return int(self.data[key])

    def expire(self, key, seconds):
        self.ttl[key] = seconds
        return 1


def test_totp_replay_guard():
    store = MemoryKV()
    secret = "JBSWY3DPEHPK3PXP"
    now = 1764763200123
    code = totp.totp_code(secret, now)
    step = totp.match_unused_totp("u1", secret, code, now=now, store=store)
    assert step == now // 30000
    totp.remember_totp_step("u1", step, store=store)
    assert store.data["los:totp-used:u1"] == str(step) and store.ttl["los:totp-used:u1"] == 300
    assert totp.match_unused_totp("u1", secret, code, now=now, store=store) is None
    later = totp.totp_code(secret, now + 30000)
    assert totp.match_unused_totp("u1", secret, later, now=now, store=store) == step + 1
    assert totp.match_unused_totp("u1", None, code, now=now, store=store) is None


def test_needs_two_factor_setup():
    assert totp.needs_two_factor_setup({"role": "admin", "totp_enabled_at": None, "is_demo": False}, ["admin"]) is True
    assert totp.needs_two_factor_setup({"role": "admin", "totp_enabled_at": dt.datetime.now(), "is_demo": False}, ["admin"]) is False
    assert totp.needs_two_factor_setup({"role": "admin", "is_demo": True}, ["admin"]) is False
    assert totp.needs_two_factor_setup({"role": "officer"}, ["admin"]) is False


# ==============================================================================================
# Sessions: cookies and the row
# ==============================================================================================


def _apply_cookie_env(settings, vector):
    settings.SESSION_COOKIE_SECURE_SETTING = vector["secure"].strip().lower()
    settings.IS_PRODUCTION = vector["nodeEnv"] == "production"


@pytest.mark.parametrize("vector", VECTORS["sessions"]["create"], ids=lambda v: f"{v['secure']!r}-{v['nodeEnv']}-{v['role']}")
def test_session_cookie_strings(settings, monkeypatch, vector):
    _apply_cookie_env(settings, vector)
    feed(monkeypatch, tokens, [vector["bytes"]])
    token = tokens.new_token()
    max_age = sessions.limits_for(vector["role"])["absolute_ms"] // 1000
    if vector["error"]:
        with pytest.raises(sessions.SessionCookieConfigError) as raised:
            sessions.session_cookie(token, max_age)
        assert str(raised.value) == vector["error"]
        return
    assert sessions.session_cookie(token, max_age) == vector["cookie"]
    row = vector["row"]
    assert tokens.hash_token(token) == row["id"]
    assert row["lifetimeMs"] == sessions.limits_for(vector["role"])["absolute_ms"]
    request = fake_request({"user-agent": "U" * 299 + "😀" + "tail", "x-forwarded-for": "198.51.100.7, 10.0.0.1"}, "127.0.0.1")
    assert client_ip(request) == row["ip"]
    assert sessions._js_slice(request.META["HTTP_USER_AGENT"], 300) == lone_surrogates_as_replacement(row["userAgent"])


@pytest.mark.parametrize("vector", VECTORS["sessions"]["clear"], ids=lambda v: f"{v['secure']!r}-{v['nodeEnv']}")
def test_clear_cookie(settings, vector):
    _apply_cookie_env(settings, vector)
    if vector["error"]:
        with pytest.raises(sessions.SessionCookieConfigError):
            sessions.clear_cookie()
    else:
        assert sessions.clear_cookie() == vector["cookie"]


@pytest.mark.parametrize("vector", VECTORS["parseCookies"], ids=lambda v: v["header"] or "empty")
def test_parse_cookies(vector):
    if "error" in vector:
        with pytest.raises(_js.UriError):
            sessions.parse_cookies(vector["header"])
    else:
        assert sessions.parse_cookies(vector["header"]) == vector["cookies"]


# ==============================================================================================
# Client IP, rate keys
# ==============================================================================================


@pytest.mark.parametrize("index", range(len(VECTORS["clientIp"])))
def test_client_ip(settings, index):
    vector = VECTORS["clientIp"][index]
    settings.CLIENT_IP_HEADER = vector["clientIpHeader"]
    request = fake_request(vector["headers"], vector["remoteAddress"])
    assert client_ip(request) == vector["ip"]
    assert ratelimit.ip_of(request) == vector["ipOf"]


@pytest.mark.parametrize("vector", VECTORS["rateKeys"], ids=lambda v: v["scope"])
def test_rate_keys(vector):
    assert ratelimit.rate_key(vector["scope"], vector["value"]) == vector["key"]


def test_count_attempt_fixed_window():
    store = MemoryKV()
    assert ratelimit.count_attempt("k", 60, store=store) == 1 and store.ttl["k"] == 60
    store.ttl["k"] = "kept"
    assert ratelimit.under_limit("k", 2, 60, store=store) is True
    assert store.ttl["k"] == "kept"  # EXPIRE only on the first hit
    assert ratelimit.under_limit("k", 2, 60, store=store) is False


# ==============================================================================================
# KV encoding
# ==============================================================================================


class RecordingClient:
    def __init__(self):
        self.calls = []

    def execute_command(self, *args):
        self.calls.append(args)
        return b"OK"


@pytest.mark.parametrize("vector", VECTORS["kvSet"], ids=lambda v: v["key"])
def test_kv_set_arguments(vector):
    client = RecordingClient()
    options = vector["options"]
    KV(client).set(
        vector["key"],
        vector["value"],
        ex=options.get("ex"),
        px=options.get("px"),
        nx=bool(options.get("nx")),
        xx=bool(options.get("xx")),
        keep_ttl=bool(options.get("keepTtl")),
    )
    command, *args = client.calls[0]
    assert command == "SET"
    assert [str(a) for a in args] == vector["args"]


@pytest.mark.parametrize("vector", VECTORS["kvGet"], ids=lambda v: repr(v["raw"]))
def test_kv_decode(vector):
    assert decode(vector["raw"]) == vector["value"]
    if vector["raw"] is not None:
        assert decode(vector["raw"].encode()) == vector["value"]


# ==============================================================================================
# OTP (unit)
# ==============================================================================================


def test_otp_flow_and_messages():
    store = MemoryKV()
    request = fake_request({"x-forwarded-for": "203.0.113.5"})
    assert otp.check_otp(email="a@b.co", code="1", purpose="login", request=request, store=store) == otp.EXPIRED
    otp.store_otp("login", "a@b.co", "123456", store=store)
    record = store.get("otp:login:a@b.co")
    assert set(record) == {"id", "code", "createdAt"} and store.ttl["otp:login:a@b.co"] == 600
    assert otp.check_otp(email="a@b.co", code="111111", purpose="login", request=request, store=store) == otp.INCORRECT
    assert store.get(ratelimit.rate_key("otp-fail-email", "a@b.co")) == 1
    assert store.get(ratelimit.rate_key("otp-fail-ip", "203.0.113.5")) == 1
    assert otp.check_otp(email="a@b.co", code=" 123456 ", purpose="login", request=request, store=store) is None
    assert store.get(f"otp-attempts:login:a@b.co:{record['id']}") == 2
    for _ in range(3):
        otp.check_otp(email="a@b.co", code="000000", purpose="login", request=request, store=store)
    assert otp.check_otp(email="a@b.co", code="123456", purpose="login", request=request, store=store) == otp.TOO_MANY_FOR_CODE
    assert store.get("otp:login:a@b.co") is None
    with pytest.raises(ValueError, match="Unknown code purpose: nope"):
        otp.check_otp(email="a@b.co", code="1", purpose="nope", store=store)


def test_otp_lockouts():
    store = MemoryKV()
    otp.store_otp("resume", "a@b.co", "123456", store=store)
    store.set(ratelimit.rate_key("otp-fail-email", "a@b.co"), 20)
    assert otp.check_otp(email="a@b.co", code="123456", purpose="resume", store=store) == otp.TOO_MANY
    store.set(ratelimit.rate_key("otp-fail-email", "a@b.co"), 19)
    store.set(ratelimit.rate_key("otp-fail-ip", "unknown"), 50)
    assert otp.check_otp(email="a@b.co", code="123456", purpose="resume", request=fake_request(), store=store) == otp.TOO_MANY
    assert otp.check_otp(email="a@b.co", code="123456", purpose="resume", store=store) is None


# ==============================================================================================
# Live round trips with Node, Postgres and Redis (parity stack)
# ==============================================================================================


def _reachable(url):
    parsed = urlparse(url)
    try:
        with socket.create_connection((parsed.hostname, parsed.port), timeout=1):
            return True
    except OSError:
        return False


NODE = golden.node_executable()


def _database_reachable():
    from django.conf import settings

    config = settings.DATABASES["default"]
    return _reachable(f"postgres://{config.get('HOST') or '127.0.0.1'}:{config.get('PORT') or 5432}")


_SERVICES = _database_reachable() and _reachable(REDIS_URL)
# Postgres and Redis only: these tests never start Node.
needs_services = pytest.mark.skipif(
    not _SERVICES,
    reason="parity stack not running (bash backend/parity/stack.sh up 3; DATABASE_URL at its Postgres)",
)
# Live interop with a running Node process sharing that Postgres and Redis: no fixture can stand in.
needs_stack = pytest.mark.skipif(
    NODE is None or not _SERVICES,
    reason="Node unavailable (or LOS_GOLDEN_OFFLINE=1), or parity stack not running (bash backend/parity/stack.sh up 3; DATABASE_URL at its Postgres)",
)


def run_node(ops, tmp_path, *, live=False, db_url=None, raw=False):
    ops_file, results_file = tmp_path / "ops.json", tmp_path / "results.json"
    ops_file.write_text(json.dumps(ops), encoding="utf-8")
    env = {"PATH": os.environ.get("PATH", ""), "LOS_SECRETS_KEY": KEY}
    if os.environ.get("SYSTEMROOT"):
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    if db_url:
        env["DATABASE_URL"] = db_url
    if live:
        env["REDIS_URL"] = REDIS_URL
    completed = subprocess.run(
        [NODE, str(HERE / "vectors" / "node_check.mjs"), str(ops_file), str(results_file)],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    results = json.loads(results_file.read_text(encoding="utf-8"))
    return results if raw else [node_result(r) for r in results]


# Fixed salts and IVs make the Python-made values the same on every run, so Node's recorded
# verdicts on them apply. Live Node also checks values made with fresh randomness.
FIXED_SALTS = ["0123456789abcdef0123456789abcdef", "fedcba9876543210fedcba9876543210"]
FIXED_IVS = [bytes(range(12)), bytes(range(12, 24)), bytes(range(24, 36))]


def python_made_values(fixed):
    hashes = [passwords.hash_password(pw, _salt=FIXED_SALTS[index] if fixed else None) for index, pw in enumerate(("python made password", "ünï 😀 password!"))]
    plains = ["py-secret", "ünï 😀", "x" * 300]
    encrypted = [secrets.encrypt_secret(p, _iv=FIXED_IVS[index] if fixed else None) for index, p in enumerate(plains)]
    rows = [python_row(v["row"], extra_micro=789) for v in VECTORS["seal"]]
    sealed = []
    for row in rows:
        row = {**row, "signedAt": _js.truncate_to_ms(row["signedAt"])}
        sealed.append({**row, "signedAt": _js.iso_string(row["signedAt"]), "seal": seal.seal_of(row)})
    now = 1764763200123
    totp_code = totp.totp_code("JBSWY3DPEHPK3PXP", now + 30000)
    ops = (
        [{"op": "verifyPassword", "password": "python made password", "stored": hashes[0]}]
        + [{"op": "verifyPassword", "password": "ünï 😀 password!", "stored": hashes[1]}]
        + [{"op": "verifyPassword", "password": "wrong password!!", "stored": hashes[0]}]
        + [{"op": "decrypt", "stored": value} for value in encrypted]
        + [{"op": "verifySeal", "row": row} for row in sealed]
        + [{"op": "hashSubject", "email": " Py@Example.com "}]
        + [{"op": "matchTotp", "secret": "JBSWY3DPEHPK3PXP", "code": totp_code, "now": now}]
    )
    return ops, plains, sealed, now


def check_node_verdicts(results, plains, sealed, now, source):
    assert results[:3] == [("ok", True), ("ok", True), ("ok", False)], source
    assert results[3:6] == [("ok", p) for p in plains], source
    assert results[6 : 6 + len(sealed)] == [("ok", True)] * len(sealed), source
    assert results[-2] == ("ok", seal.hash_data_request_subject(" Py@Example.com ")), source
    assert results[-1] == ("ok", now // 30000 + 1), source


def test_python_values_accepted_by_node(tmp_path):
    ops, plains, sealed, now = python_made_values(fixed=True)
    for source, _, raw in golden.expectations(MODULE, "python-values", ops, lambda: run_node(ops, tmp_path, raw=True)):
        check_node_verdicts([node_result(result) for result in raw], plains, sealed, now, source)
    if NODE:
        ops, plains, sealed, now = python_made_values(fixed=False)
        check_node_verdicts(run_node(ops, tmp_path), plains, sealed, now, "live node, random salts and IVs")


@pytest.fixture
def live_db(transactional_db):
    """The pytest-django test database (schema from db/migrations, identical to Node's), with
    writes committed so the Node process sees them. ``node_db_url`` points Node at it."""
    from django.db import connection

    config = connection.settings_dict
    node_db_url = f"postgres://{config['USER']}:{config['PASSWORD']}@{config['HOST']}:{config['PORT']}/{config['NAME']}"

    def make_user(role="admin", status="active"):
        with connection.cursor() as cursor:
            email = f"compat-{uuid.uuid4().hex[:12]}@example.com"
            cursor.execute(
                "INSERT INTO users (email, name, role, status) VALUES (%s, %s, %s, %s) RETURNING id",
                [email, "Compat Test", role, status],
            )
            user_id = str(cursor.fetchone()[0])
        return {"id": user_id, "email": email, "role": role, "status": status}

    return SimpleNamespace(alias="default", node_db_url=node_db_url, make_user=make_user, cursor=connection.cursor)


def _cookie_request(set_cookie):
    token = set_cookie.split(";")[0]
    return fake_request({"cookie": f"other=1; {token}", "user-agent": "compat-test", "x-forwarded-for": "198.51.100.9"})


@needs_stack
def test_node_session_accepted_by_python(live_db, tmp_path):
    user = live_db.make_user()
    [(status, cookie)] = run_node([{"op": "createSession", "user": user, "headers": {"user-agent": "node"}}], tmp_path, live=True, db_url=live_db.node_db_url)
    assert status == "ok" and cookie.endswith("Max-Age=43200")
    found = sessions.get_session_user(_cookie_request(cookie), using=live_db.alias)
    assert found is not None and found["id"] == user["id"] and found["email"] == user["email"]
    assert "password_hash" in found and "__session_expires_at" not in found
    # Signing out in Python ends it for Node too.
    assert sessions.destroy_session(_cookie_request(cookie), using=live_db.alias) == sessions.clear_cookie()
    assert run_node([{"op": "getSessionUser", "cookie": cookie.split(";")[0]}], tmp_path, live=True, db_url=live_db.node_db_url) == [("ok", None)]


@needs_stack
def test_python_session_accepted_by_node(live_db, tmp_path):
    user = live_db.make_user(role="customer")
    request = fake_request({"user-agent": "py", "x-forwarded-for": "203.0.113.77, 10.0.0.1"})
    made = sessions.create_session(request, user, using=live_db.alias)
    assert made.cookie == sessions.session_cookie(made.token, 43200) and made.max_age == 43200
    with live_db.cursor() as cursor:
        cursor.execute("SELECT ip, user_agent, expires_at - created_at FROM sessions WHERE id = %s", [tokens.hash_token(made.token)])
        ip, agent, lifetime = cursor.fetchone()
        cursor.execute("SELECT last_login_at FROM users WHERE id = %s", [user["id"]])
        assert cursor.fetchone()[0] is not None
    assert (ip, agent) == ("203.0.113.77", "py")
    assert abs(lifetime.total_seconds() - 43200) < 5
    [(status, seen)] = run_node([{"op": "getSessionUser", "cookie": f"los_session={made.token}"}], tmp_path, live=True, db_url=live_db.node_db_url)
    assert status == "ok" and seen == {"id": user["id"], "email": user["email"], "status": "active"}


@needs_services
def test_session_expiry_idle_touch_and_inactive_users(live_db):
    def start(role="admin", status="active"):
        user = live_db.make_user(role=role, status=status)
        made = sessions.create_session(fake_request(), user, using=live_db.alias)
        return user, made, fake_request({"cookie": f"los_session={made.token}"})

    def set_times(made, **columns):
        with live_db.cursor() as cursor:
            for column, interval in columns.items():
                cursor.execute(f"UPDATE sessions SET {column} = now() - interval '{interval}' WHERE id = %s", [tokens.hash_token(made.token)])

    def row_exists(made):
        with live_db.cursor() as cursor:
            cursor.execute("SELECT last_seen_at FROM sessions WHERE id = %s", [tokens.hash_token(made.token)])
            row = cursor.fetchone()
        return row[0] if row else None

    # Customer: idle limit 1 hour.
    _, made, request = start(role="customer")
    set_times(made, last_seen_at="61 minutes")
    assert sessions.get_session_user(request, using=live_db.alias) is None and row_exists(made) is None
    # Staff: 61 minutes idle is fine, and last_seen_at is refreshed (older than 5 minutes).
    _, made, request = start()
    set_times(made, last_seen_at="61 minutes")
    before = row_exists(made)
    assert sessions.get_session_user(request, using=live_db.alias) is not None
    after = row_exists(made)
    assert after > before and after.microsecond % 1000 == 0
    # Seen 2 minutes ago: no write.
    set_times(made, last_seen_at="2 minutes")
    before = row_exists(made)
    assert sessions.get_session_user(request, using=live_db.alias) is not None
    assert row_exists(made) == before
    # Staff idle limit 4 hours.
    set_times(made, last_seen_at="241 minutes")
    assert sessions.get_session_user(request, using=live_db.alias) is None and row_exists(made) is None
    # Absolute expiry.
    _, made, request = start()
    with live_db.cursor() as cursor:
        cursor.execute("UPDATE sessions SET expires_at = now() - interval '1 second' WHERE id = %s", [tokens.hash_token(made.token)])
    assert sessions.get_session_user(request, using=live_db.alias) is None and row_exists(made) is None
    # A disabled user's session is deleted when presented.
    user, made, request = start()
    with live_db.cursor() as cursor:
        cursor.execute("UPDATE users SET status = 'disabled' WHERE id = %s", [user["id"]])
    assert sessions.get_session_user(request, using=live_db.alias) is None and row_exists(made) is None
    # Unknown token, no cookie, empty cookie.
    assert sessions.get_session_user(fake_request({"cookie": "los_session=nope"}), using=live_db.alias) is None
    assert sessions.get_session_user(fake_request(), using=live_db.alias) is None
    assert sessions.get_session_user(fake_request({"cookie": "los_session="}), using=live_db.alias) is None
    # Everywhere sign-out.
    user, made, _ = start()
    sessions.create_session(fake_request(), user, using=live_db.alias)
    assert sessions.destroy_user_sessions(user["id"], using=live_db.alias) == 2


@needs_stack
def test_kv_values_cross_backends(tmp_path):
    import redis

    client = redis.Redis.from_url(REDIS_URL)
    store = KV(client)
    values = [
        "jane@example.com",
        "123",
        1,
        1.5,
        True,
        None,
        ["a", 1, None],
        {"id": "x", "code": "123456", "createdAt": 1764763200123, "name": "Ñoño 日本 😀", "ctl": "\u0000\n"},
    ]
    try:
        ops = [{"op": "kvSet", "key": f"compat-test:node:{i}", "value": v, "options": {"ex": 60}} for i, v in enumerate(values)]
        ops += [{"op": "kvGet", "key": f"compat-test:py:{i}"} for i in range(len(values))]
        for i, value in enumerate(values):
            assert store.set(f"compat-test:py:{i}", value, ex=60) == "OK"
        results = run_node(ops, tmp_path, live=True)
        assert results[: len(values)] == [("ok", "OK")] * len(values)
        assert results[len(values) :] == [("ok", v) for v in values]
        for i, value in enumerate(values):
            assert store.get(f"compat-test:node:{i}") == value
            assert client.get(f"compat-test:node:{i}") == client.get(f"compat-test:py:{i}")
            assert 0 < client.ttl(f"compat-test:py:{i}") <= 60
        # NX semantics and counters shared with Node.
        assert store.set("compat-test:lock", "me", ex=60, nx=True) == "OK"
        assert store.set("compat-test:lock", "you", ex=60, nx=True) is None
        assert run_node([{"op": "countAttempt", "key": "compat-test:count", "window": 90}], tmp_path, live=True) == [("ok", 1)]
        assert ratelimit.count_attempt("compat-test:count", 90, store=store) == 2
        assert 0 < client.ttl("compat-test:count") <= 90
        assert store.exists("compat-test:count", "compat-test:missing") == 1
        assert store.expire("compat-test:missing", 5) == 0
        assert store.incr("compat-test:count") == 3
    finally:
        keys = list(client.scan_iter("compat-test:*"))
        if keys:
            client.delete(*keys)


@needs_stack
def test_otp_codes_cross_backends(tmp_path):
    import redis

    client = redis.Redis.from_url(REDIS_URL)
    store = KV(client)
    email = f"compat-{uuid.uuid4().hex[:8]}@example.com"
    headers = {"x-forwarded-for": "192.0.2.44"}
    try:
        otp.store_otp("login", email, "654321", store=store)
        # Node sees Python's code: a wrong guess is counted, then the right one passes.
        results = run_node(
            [
                {"op": "checkOtp", "email": email, "code": "111111", "purpose": "login", "headers": headers},
                {"op": "checkOtp", "email": email, "code": "654321", "purpose": "resume", "headers": headers},
            ],
            tmp_path,
            live=True,
        )
        assert results == [("ok", otp.INCORRECT), ("ok", otp.EXPIRED)]
        record = store.get(otp.otp_key("login", email))
        assert store.get(otp.attempts_key("login", email, record)) == 1
        assert store.get(ratelimit.rate_key("otp-fail-email", email)) == 1
        assert store.get(ratelimit.rate_key("otp-fail-ip", "192.0.2.44")) == 1
        assert otp.check_otp(email=email, code="654321", purpose="login", request=fake_request(headers), store=store) is None
        assert store.get(otp.attempts_key("login", email, record)) == 2
    finally:
        keys = list(client.scan_iter(f"*{email}*")) + [
            ratelimit.rate_key("otp-fail-email", email),
            ratelimit.rate_key("otp-fail-ip", "192.0.2.44"),
        ]
        client.delete(*keys)


@needs_stack
def test_node_session_through_drf_authentication(live_db, tmp_path):
    """End to end: Node signs in, Django's DRF authentication class accepts the cookie."""
    from django.test import RequestFactory
    from rest_framework.request import Request

    from core.auth import SessionCookieAuthentication

    user = live_db.make_user()
    [(status, cookie)] = run_node([{"op": "createSession", "user": user, "headers": {}}], tmp_path, live=True, db_url=live_db.node_db_url)
    assert status == "ok"
    raw = RequestFactory().get("/api/v1/auth/me", HTTP_COOKIE=cookie.split(";")[0], HTTP_X_FORWARDED_FOR="198.51.100.1")
    authenticated = SessionCookieAuthentication().authenticate(Request(raw))
    assert authenticated is not None
    signed_in, _ = authenticated
    assert signed_in["id"] == user["id"] and signed_in["role"] == "admin"
    assert "permissions" in signed_in and "roleLabel" in signed_in
    anonymous = RequestFactory().get("/api/v1/auth/me", HTTP_COOKIE="los_session=not-a-session")
    assert SessionCookieAuthentication().authenticate(Request(anonymous)) is None


@needs_services
def test_two_factor_policy_is_cached_in_redis_and_cleared(live_db):
    import redis

    from core.security import two_factor

    store = KV(redis.Redis.from_url(REDIS_URL))
    two_factor.clear_two_factor_cache(store=store)
    user = {"role": "admin", "totp_enabled_at": None, "is_demo": False}
    try:
        assert two_factor.needs_two_factor_setup(user, store=store) is False  # no setting row: []
        assert store.get(two_factor.CACHE_KEY) == {"roles": []}
        with live_db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO settings (key, value) VALUES ('security', %s::jsonb) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                [json.dumps({"requireTwoFactorRoles": ["admin"]})],
            )
        assert two_factor.needs_two_factor_setup(user, store=store) is False  # cached for 30 s
        two_factor.clear_two_factor_cache(store=store)
        assert two_factor.needs_two_factor_setup(user, store=store) is True
        assert two_factor.needs_two_factor_setup({**user, "is_demo": True}, store=store) is False
        assert two_factor.needs_two_factor_setup({**user, "totp_enabled_at": dt.datetime.now(dt.timezone.utc)}, store=store) is False
        assert two_factor.needs_two_factor_setup({**user, "role": "loan_officer"}, store=store) is False
        assert 0 < store.client.ttl(two_factor.CACHE_KEY) <= 30
    finally:
        two_factor.clear_two_factor_cache(store=store)
