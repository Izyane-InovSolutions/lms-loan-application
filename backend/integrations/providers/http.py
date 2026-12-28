"""The one way out to another system.

An administrator types the address, so the address is not trusted. Every host is looked up here, every address it
gives is checked, and the connection is made to the very address that was checked: a name that answers differently a
moment later changes nothing. Private and local addresses are refused unless the deployment (not the administrator)
lists the host in LOS_INTEGRATION_PRIVATE_HOSTS, which is how a core banking system inside the network is reached.
The addresses cloud machines keep their own credentials on are never reachable.

No redirect is followed, certificates are always checked, an answer has a largest size and a longest time, and what
is logged is a status and a duration, never a header, a query or a body."""
import base64
import contextlib
import http.client
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import ssl
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from redis.exceptions import RedisError

from core.kv import kv
from core.security.secrets import decrypt_secret, encrypt_secret

from ..credentials import reveal
from .base import ProviderError

log = logging.getLogger("los.integrations")
# Instance metadata services, which hand out the machine's own credentials.
NEVER = [ipaddress.ip_network(entry) for entry in ("169.254.0.0/16", "fe80::/10", "fd00:ec2::254/128", "100.100.100.200/32", "168.63.129.16/32", "0.0.0.0/8", "::/128", "224.0.0.0/4", "ff00::/8", "255.255.255.255/32")]
NAT64, LOCAL_NAT64 = ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48")
TOKEN_NAME = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]{1,80}")
OUR_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "authorization", "proxy-authorization", "cookie", "te", "trailer", "upgrade", "expect", "accept-encoding", "x-request-id"}
LIMITS = {  # (usual, least, most)
    "connectTimeoutMs": (5000, 500, 30000), "readTimeoutMs": (30000, 1000, 120000), "maxAttempts": (3, 1, 5), "backoffMs": (500, 100, 10000), "requestsPerMinute": (60, 1, 600),
    "maxResponseKb": (5120, 16, 20480), "maxPages": (200, 1, 1000), "maxRecords": (5000, 1, 20000), "circuitFailures": (5, 2, 20), "circuitOpenSeconds": (300, 10, 3600)}


@dataclass
class Answer:
    status: int
    headers: dict
    body: bytes


# ---------------------------------------------------------------------------
# Where we may connect
# ---------------------------------------------------------------------------


def private_hosts():
    return {entry.strip().lower() for entry in settings.LOS_INTEGRATION_PRIVATE_HOSTS if entry.strip()}


def check_address(url, where="The address"):
    """(scheme, host, port, path) of an address that may be saved, or ValueError. Where it leads is checked each time."""
    if not isinstance(url, str) or len(url) > 300 or re.search(r"[\s\\<>\"^`{|}]", url):
        raise ValueError(f"{where} isn’t a web address.")
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").lower().rstrip("."), parts.port
    except ValueError:
        raise ValueError(f"{where} isn’t a web address.") from None
    if not host or "@" in parts.netloc:
        raise ValueError(f"{where} isn’t a web address. Credentials go in their own fields, not in the address.")
    if parts.query or parts.fragment:
        raise ValueError(f"{where} can’t have a query or a fragment.")
    plain_allowed = host in private_hosts() and not settings.IS_PRODUCTION
    if parts.scheme != "https" and not (parts.scheme == "http" and plain_allowed):
        raise ValueError(f"{where} must start with https://.")
    if ".." in parts.path.split("/") or "//" in parts.path:
        raise ValueError(f"{where} has a path that can’t be used.")
    return parts.scheme, host, port or (443 if parts.scheme == "https" else 80), parts.path.rstrip("/")


def carried(ip):
    """The IPv4 address an IPv6 one stands for, when it is a way of reaching one: mapped, NAT64, 6to4 or Teredo."""
    if ip.version != 6:
        return None
    if ip.ipv4_mapped or ip.sixtofour:
        return ip.ipv4_mapped or ip.sixtofour
    if ip in NAT64:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.teredo[1] if ip.teredo else None


def allowed_address(address, host):
    """Whether we may connect to this address of `host`. An address that carries another is judged by both."""
    ip = ipaddress.ip_address(address.split("%")[0])
    judged = [ip, *filter(None, [carried(ip)])]
    if any(entry in network for entry in judged for network in NEVER if network.version == entry.version):
        return False
    if any(entry in LOCAL_NAT64 for entry in judged):
        return host in private_hosts()  # a translator of the network's own: where it leads isn't written in the address
    return all(entry.is_global for entry in judged) or host in private_hosts()


def resolve(host, port):
    """Every address of a host, each of them allowed. One that isn't refuses them all."""
    try:
        found = list(dict.fromkeys(entry[4][0] for entry in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    except (OSError, UnicodeError):
        raise ProviderError("host_not_found", "The address’s host name can’t be found.", retryable=True) from None
    if not found or not all(allowed_address(address, host) for address in found):
        raise ProviderError("address_not_allowed", "The address leads to a private or local network. Only the people who run this server can allow that (LOS_INTEGRATION_PRIVATE_HOSTS).")
    return found


class Pinned(http.client.HTTPConnection):
    """Connects to an address already checked, while asking for, and checking the certificate of, the host's name."""

    def __init__(self, host, port, addresses, *, connect_timeout, read_timeout, context):
        super().__init__(host, port, timeout=read_timeout)
        self.addresses, self.connect_timeout, self.read_timeout, self.context, self.held = addresses, connect_timeout, read_timeout, context, None

    def connect(self):
        problem = None
        for address in self.addresses:
            try:
                self.sock = socket.create_connection((address, self.port), self.connect_timeout)
                break
            except OSError as error:
                problem = error
        else:
            raise problem
        if self.context:
            self.sock = self.context.wrap_socket(self.sock, server_hostname=self.host)
        self.sock.settimeout(self.read_timeout)
        self.held = self.sock  # http.client lets go of it when an answer that closes the connection begins; the clock mustn't


# ---------------------------------------------------------------------------
# One connection's client
# ---------------------------------------------------------------------------


class Http:
    def __init__(self, connection, *, patient=True):
        self.connection, self.limits, self.patient = connection, connection.limits, patient
        self._context = None

    def secret(self, name):
        stored = (self.connection.secrets or {}).get(name)
        if not stored:
            raise ProviderError("credentials_missing", "This connection’s credentials haven’t been given.")
        value = reveal(stored)
        if value is None:
            raise ProviderError("credentials_unreadable", "This connection’s credentials can’t be read with this server’s key. Enter them again.")
        return value

    # -- TLS

    def context(self):
        if self._context is None:
            connection = self.connection
            try:
                self._context = ssl.create_default_context(cadata=connection.ca_certificate or None)
                self._context.minimum_version = ssl.TLSVersion.TLSv1_2
                if connection.secrets.get("clientCertificate"):
                    self._present_certificate(self._context)
            except ssl.SSLError:
                raise ProviderError("certificate_unusable", "The connection’s certificate or private key can’t be used.") from None
        return self._context

    def _present_certificate(self, context):
        """Python reads a client certificate only from files. They exist for as long as it takes to read them."""
        folder = tempfile.mkdtemp(prefix="los-mtls-")
        try:
            paths = []
            for name in ("clientCertificate", "clientKey"):
                path = os.path.join(folder, name)
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
                    handle.write(self.secret(name))
                paths.append(path)
            password = self.secret("clientKeyPassword") if self.connection.secrets.get("clientKeyPassword") else None
            context.load_cert_chain(*paths, password=password or "")
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    # -- who we are

    def headers(self):
        connection = self.connection
        found = {"User-Agent": "LOS-Integration", "Accept-Encoding": "identity", **{name: str(value) for name, value in (connection.headers or {}).items()}}
        for name, stored in (connection.secrets.get("headers") or {}).items():
            value = reveal(stored)
            if value is None:
                raise ProviderError("credentials_unreadable", "This connection’s credentials can’t be read with this server’s key. Enter them again.")
            found[name] = value
        kind, about = connection.auth_type, connection.auth_settings or {}
        if kind == "basic":
            found["Authorization"] = "Basic " + base64.b64encode(f"{about.get('username', '')}:{self.secret('password')}".encode()).decode()
        elif kind == "bearer":
            found["Authorization"] = f"Bearer {self.secret('token')}"
        elif kind == "api_key":
            found[about.get("header") or "X-API-Key"] = self.secret("apiKey")
        elif kind == "oauth2_client_credentials":
            found["Authorization"] = f"Bearer {self.access_token()}"
        return found

    def token_key(self):
        return f"los:integrations:access:{self.connection.id}:{self.connection.config_version}"

    def access_token(self):
        with shared():
            kept = kv.get(self.token_key())
        token = decrypt_secret(kept) if kept else None
        if token:
            return token
        about = self.connection.auth_settings or {}
        form = {"grant_type": "client_credentials", **({"scope": about["scope"]} if about.get("scope") else {})}
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json", "User-Agent": "LOS-Integration", "Accept-Encoding": "identity"}
        if about.get("clientAuth") == "body":
            form.update(client_id=about["clientId"], client_secret=self.secret("clientSecret"))
        else:
            headers["Authorization"] = "Basic " + base64.b64encode(f"{about['clientId']}:{self.secret('clientSecret')}".encode()).decode()
        answer = self._attempts("POST", about["tokenUrl"], urlencode(form).encode(), headers)
        try:
            value = json.loads(answer.body)
            token, lasts = value["access_token"], value.get("expires_in") or 300
            if not isinstance(token, str) or not 0 < len(token) <= 8192 or re.search(r"[\r\n]", token):
                raise ValueError
            lasts = min(max(int(lasts) - 60, 0), 3600)
        except (KeyError, TypeError, ValueError):
            raise ProviderError("sign_in_failed", "The sign-in address didn’t give an access token.") from None
        if lasts:
            with shared():
                kv.set(self.token_key(), encrypt_secret(token), ex=lasts)
        return token

    # -- not too often, and not while it is down

    def _keys(self):
        return f"los:integrations:failures:{self.connection.id}", f"los:integrations:open:{self.connection.id}"

    def _wait_turn(self):
        for _ in range(3):
            minute = int(time.time() // 60)
            key = f"los:integrations:rate:{self.connection.id}:{minute}"
            with shared():
                used = kv.incr(key)
                if used == 1:
                    kv.expire(key, 120)
            if used <= self.limits["requestsPerMinute"]:
                return
            wait = 60 - time.time() % 60
            if not self.patient:
                break
            time.sleep(wait + 0.05)
        raise ProviderError("rate_limited", "This connection has used up its requests for now.", retryable=True, retry_after=60)

    def _failed(self):
        failures, opened = self._keys()
        with shared():
            count = kv.incr(failures)
            kv.expire(failures, 24 * 60 * 60)
            if count >= self.limits["circuitFailures"]:
                kv.set(opened, int(time.time()) + self.limits["circuitOpenSeconds"], ex=self.limits["circuitOpenSeconds"])

    def reset(self):
        with shared():
            kv.delete(*self._keys())

    # -- asking

    def send(self, method, path, *, params=None, body=None, headers=None, accept="application/json"):
        """One question on the connection's own address, tried again when that could help. The answer is a 2xx."""
        query = urlencode(params or {}, doseq=True)
        url = self.connection.base_url.rstrip("/") + path + (("&" if "?" in path else "?") + query if query else "")
        return self._attempts(method, url, body, {**self.headers(), "Accept": accept, **(headers or {})})

    def _attempts(self, method, url, body, headers):
        for attempt in range(1, self.limits["maxAttempts"] + 1):
            with shared():
                opened = kv.get(self._keys()[1])
            if opened:
                raise ProviderError("circuit_open", "It failed several times in a row, so it isn’t being asked for a few minutes.", retryable=True, retry_after=self.limits["circuitOpenSeconds"])
            self._wait_turn()
            try:
                answer = self._once(method, url, body, headers)
            except ProviderError as error:
                if error.retryable:
                    self._failed()
                if not error.retryable or attempt == self.limits["maxAttempts"] or not self.patient:
                    raise
                pause = min(self.limits["backoffMs"] * 2 ** (attempt - 1) / 1000, 30)
                time.sleep(min(max(error.retry_after or 0, pause), 30))
                continue
            self.reset()
            return answer

    def _once(self, method, url, body, headers):
        started, request_id = time.monotonic(), uuid.uuid4().hex
        parts = urlsplit(url)
        host, port = parts.hostname.lower(), parts.port or (443 if parts.scheme == "https" else 80)
        check_address(f"{parts.scheme}://{parts.netloc}")  # what may be used can have changed since it was saved
        outcome = "failed"
        link = Pinned(host, port, resolve(host, port), connect_timeout=self.limits["connectTimeoutMs"] / 1000, read_timeout=self.limits["readTimeoutMs"] / 1000, context=self.context() if parts.scheme == "https" else None)
        late = threading.Event()

        def give_up():
            late.set()
            try:
                link.held and link.held.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        longest = (self.limits["connectTimeoutMs"] + 2 * self.limits["readTimeoutMs"]) / 1000
        timer = threading.Timer(longest, give_up)
        timer.daemon = True
        timer.start()
        try:
            link.request(method, (parts.path or "/") + (f"?{parts.query}" if parts.query else ""), body=body, headers={**headers, "X-Request-ID": request_id, "Connection": "close"})
            reply = link.getresponse()
            outcome = str(reply.status)
            self._accept(reply)
            return Answer(reply.status, {name.lower(): value for name, value in reply.getheaders()}, self._read(reply, late))
        except ProviderError as error:
            outcome = error.code if outcome == "failed" else f"{outcome} {error.code}"
            raise
        except ssl.SSLCertVerificationError:
            outcome = "certificate_not_trusted"
            raise ProviderError("certificate_not_trusted", "Its certificate isn’t one this server trusts, or is for another name.") from None
        except (TimeoutError, OSError, http.client.HTTPException, ValueError) as error:
            timed_out = late.is_set() or isinstance(error, TimeoutError)
            outcome = "timeout" if timed_out else "unreachable"
            raise ProviderError(outcome, "It took too long to answer." if timed_out else "It couldn’t be reached, or broke off its answer.", retryable=True) from None
        finally:
            timer.cancel()
            link.close()
            log.info('{"event":"integration_request","connection":"%s","method":"%s","outcome":"%s","ms":%d,"requestId":"%s"}', self.connection.key, method, outcome, (time.monotonic() - started) * 1000, request_id)

    def _accept(self, reply):
        status = reply.status
        if 200 <= status < 300:
            return
        if 300 <= status < 400:
            raise ProviderError("redirected", "It sends us to another address. Give the connection the address it ends at.")
        if status in (401, 403):
            with shared():
                kv.delete(self.token_key())
            raise ProviderError("not_authorised", f"It refused our credentials ({status}).")
        if status == 404:
            raise ProviderError("not_found", "It has nothing at that path (404).")
        if status == 429 or status >= 500:
            waits = reply.getheader("Retry-After") or ""
            raise ProviderError("provider_busy" if status == 429 else "provider_error", f"It answered with an error of its own ({status}).", retryable=True, retry_after=min(int(waits), 3600) if re.fullmatch(r"[0-9]{1,6}", waits) else None)
        raise ProviderError("request_refused", f"It didn’t accept the request ({status}).")

    def _read(self, reply, late):
        most = self.limits["maxResponseKb"] * 1024
        too_large = ProviderError("answer_too_large", f"Its answer is larger than {self.limits['maxResponseKb']} KB, the most this connection takes.")
        if (reply.getheader("Content-Encoding") or "identity").strip().lower() != "identity":
            raise ProviderError("unexpected_answer", "It sent a compressed answer, which we didn’t ask for.")
        if re.fullmatch(r"[0-9]+", reply.getheader("Content-Length") or "") and int(reply.getheader("Content-Length")) > most:
            raise too_large
        parts, size = [], 0
        while not late.is_set() and (chunk := reply.read1(65536)):
            size += len(chunk)
            if size > most:
                raise too_large
            parts.append(chunk)
        if late.is_set():
            raise TimeoutError
        if reply.length:  # it promised more than it sent
            raise http.client.IncompleteRead(b"")
        return b"".join(parts)


def circuit(connection):
    """Whether a connection is being left alone for now, for the health report. While Redis can't be read nothing is
    asked of it, which is what an open circuit means, and its failures can't be counted: ``known`` is False then, and
    the report says why (DECISIONS.md D-28)."""
    failures, opened = Http(connection)._keys()
    try:
        return {"state": "open" if kv.get(opened) else "closed", "failures": kv.get(failures) or 0, "known": True}
    except RedisError:
        return {"state": "open", "failures": 0, "known": False}


@contextlib.contextmanager
def shared():
    """Redis keeps each connection's count of requests and its circuit, for every worker at once. Without it neither
    can be kept, so nothing is asked: a synchronisation stops here, having written nothing, and is tried again
    (RECOVERY.md §3)."""
    try:
        yield
    except RedisError:
        raise ProviderError("store_unavailable", STORE_UNAVAILABLE, retryable=True) from None


STORE_UNAVAILABLE = "This server’s shared store (Redis) can’t be reached, so the connection’s limits can’t be kept. Nothing was asked."



# ---------------------------------------------------------------------------
# Checking what an administrator types
# ---------------------------------------------------------------------------


def check_limits(value, current=None):
    if not isinstance(value, dict):
        raise ValueError("limits is an object.")
    unknown = sorted(set(value) - set(LIMITS))
    if unknown:
        raise ValueError(f"limits.{unknown[0]} isn’t a limit. They are: {', '.join(LIMITS)}.")
    kept = {}
    for key, (usual, least, most) in LIMITS.items():
        number = value.get(key, (current or {}).get(key, usual))
        if isinstance(number, bool) or not isinstance(number, (int, float)) or number != int(number) or not least <= number <= most:
            raise ValueError(f"limits.{key} is a whole number from {least} to {most}.")
        kept[key] = int(number)
    return kept


def check_headers(value, where="headers"):
    if not isinstance(value, dict) or len(value) > 20:
        raise ValueError(f"{where} is up to 20 names, each with a value.")
    kept = {}
    for name, entry in value.items():
        if not TOKEN_NAME.fullmatch(str(name)) or str(name).lower() in OUR_HEADERS:
            raise ValueError(f"{where}: “{str(name)[:40]}” isn’t a header you can set here.")
        if not isinstance(entry, str) or not 0 < len(entry) <= 1000 or not re.fullmatch(r"[\x20-\x7e]+", entry):
            raise ValueError(f"{where}: the value of {name} is up to 1000 ordinary characters.")
        kept[name] = entry
    if len({name.lower() for name in kept}) < len(kept):
        raise ValueError(f"{where}: a header is given twice.")
    return kept
