"""Connections: how another system is reached, as whom, and whether it may be used.

Secrets go in and never come out. They are stored encrypted, an answer says only which ones are set, and an audit
entry only which ones changed. A connection whose address changes to another host loses them all, so nobody can have
a credential sent somewhere else by editing the address under it.

Changing where or as whom we connect takes a connection out of service until it has been tested and approved again.
Nothing retrieved before is lost by that: it stays in use until its category's policy says it is too old."""
import datetime as dt
import re

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.audit import record_audit
from core.http import fail
from core.security.secrets import SecretsKeyMissing, encrypt_secret

from .categories import CATEGORIES
from .changes import kind, propose
from .credentials import reveal
from .models import Connection, Source, SyncRun
from .providers import ProviderError, adapter_for, adapters
from .providers.http import Http, TOKEN_NAME, check_address, check_headers, check_limits

NEEDED = {"none": (), "basic": ("password",), "bearer": ("token",), "api_key": ("apiKey",), "oauth2_client_credentials": ("clientSecret",)}
SETTINGS = {"none": (), "basic": ("username",), "bearer": (), "api_key": ("header",), "oauth2_client_credentials": ("tokenUrl", "clientId", "scope", "clientAuth")}
REQUIRED = {"basic": ("username",), "oauth2_client_credentials": ("tokenUrl", "clientId")}
CERTIFICATE = ("clientCertificate", "clientKey", "clientKeyPassword")
SECRET_NAMES = ("password", "token", "apiKey", "clientSecret", *CERTIFICATE, "headers")
LOOKS_SECRET = re.compile(r"auth|key|token|secret|passw|credential|signature|cookie|session", re.I)
COLUMNS = {"name": "name", "systemType": "system_type", "environment": "environment", "baseUrl": "base_url", "apiVersion": "api_version", "testPath": "test_path", "authType": "auth_type", "authSettings": "auth_settings", "headers": "headers",
    "caCertificate": "ca_certificate", "limits": "limits", "capabilities": "capabilities"}
HARMLESS = {"name", "limits", "capabilities"}  # changing one of these changes neither where we connect nor as whom


def locked(id):
    return Connection.objects.select_for_update().get(id=id)


def missing_credentials(connection):
    """What it still needs before it can sign in."""
    kept, needed = connection.secrets or {}, NEEDED[connection.auth_type]
    missing = [name for name in needed if not kept.get(name)]
    return missing + [name for name in ("clientCertificate", "clientKey") if bool(kept.get("clientCertificate")) != bool(kept.get("clientKey")) and not kept.get(name)]


def describe(connection, *, used=None):
    """Everything about a connection but what is secret: of that, only the names."""
    used = used if used is not None else list(Source.objects.filter(connection=connection).values_list("category", flat=True))
    secrets = connection.secrets or {}
    return {"id": connection.id, "key": connection.key, "name": connection.name, "adapter": connection.adapter, "systemType": connection.system_type, "environment": connection.environment, "baseUrl": connection.base_url, "apiVersion": connection.api_version,
        "testPath": connection.test_path, "authType": connection.auth_type, "authSettings": connection.auth_settings, "headers": connection.headers, "hasCaCertificate": bool(connection.ca_certificate), "limits": connection.limits,
        "capabilities": connection.capabilities, "status": connection.status, "version": connection.config_version, "credentialsSet": [name for name in SECRET_NAMES if name != "headers" and secrets.get(name)], "secretHeaders": sorted(secrets.get("headers") or {}),
        "credentialsMissing": missing_credentials(connection), "test": {"ok": connection.test_ok, "at": connection.tested_at, "detail": connection.test_detail, "current": connection.tested_version == connection.config_version} if connection.tested_at else None,
        "sourceFor": sorted(used), "createdByName": connection.created_by_name, "createdAt": connection.created_at, "updatedByName": connection.updated_by_name, "updatedAt": connection.updated_at}


def describe_all():
    used = {}
    for category, connection_id in Source.objects.filter(connection__isnull=False).values_list("category", "connection_id"):
        used.setdefault(connection_id, []).append(category)
    return [describe(connection, used=used.get(connection.id, [])) for connection in Connection.objects.order_by("name", "key")]


def audit(request, actor, connection, action, **detail):
    record_audit(request=request, actor=actor, action=f"integrations.connection_{action}", entity_type="integration_connection", entity_id=connection.id, detail={"connection": connection.key, **detail})


# ---------------------------------------------------------------------------
# Checking what is typed. ValueError in words for a person
# ---------------------------------------------------------------------------


def certificates(pem, where):
    if not isinstance(pem, str) or len(pem) > 50000:
        raise ValueError(f"{where} is one or more certificates in PEM form.")
    try:
        found = x509.load_pem_x509_certificates(pem.encode())
    except ValueError:
        raise ValueError(f"{where} is one or more certificates in PEM form.") from None
    if any(entry.not_valid_after_utc <= dt.datetime.now(dt.timezone.utc) for entry in found):
        raise ValueError(f"{where} has expired.")
    return found


def check_auth(kind, value):
    value = value or {}
    unknown = sorted(set(value) - set(SETTINGS[kind]))
    if unknown:
        raise ValueError(f"authSettings.{unknown[0]} isn’t used by {kind}. It uses: {', '.join(SETTINGS[kind]) or 'nothing'}.")
    kept = {}
    for name, entry in value.items():
        if entry is None or entry == "":
            continue
        if not isinstance(entry, str) or not 0 < len(entry) <= 300 or re.search(r"[\x00-\x1f\x7f]", entry):
            raise ValueError(f"authSettings.{name} is text of up to 300 characters.")
        kept[name] = entry
    missing = [name for name in REQUIRED.get(kind, ()) if name not in kept]
    if missing:
        raise ValueError(f"authSettings.{missing[0]} is needed for {kind}.")
    if "header" in kept:
        check_headers({kept["header"]: "x"}, "authSettings.header")
    if "tokenUrl" in kept:
        check_address(kept["tokenUrl"], "authSettings.tokenUrl")
    if kept.get("clientAuth", "basic") not in ("basic", "body"):
        raise ValueError("authSettings.clientAuth is basic or body.")
    return kept


def check_plain_headers(value):
    kept = check_headers(value or {})
    secret = next((name for name in kept if LOOKS_SECRET.search(name)), None)
    if secret:
        raise ValueError(f"headers: {secret} looks like a credential. Give it with the credentials, where it is encrypted.")
    return kept


def check_capabilities(value):
    unknown = [entry for entry in value if entry not in CATEGORIES]
    if unknown:
        raise ValueError(f"capabilities: “{str(unknown[0])[:40]}” isn’t a category. GET /integrations/catalogue lists them.")
    return [key for key in CATEGORIES if key in value]


def check_test_path(value):
    from .providers.base import check_address_path
    path, _, query = (value or "").partition("?")
    if not value:
        return None
    check_address_path(path, "testPath")
    if query and not re.fullmatch(r"[A-Za-z0-9._~=&%+,:-]{1,200}", query) or LOOKS_SECRET.search(query):
        raise ValueError("testPath: its query can have ordinary names and values, and no credential.")
    return value


CHECKS = {"baseUrl": lambda value, _: (check_address(value, "baseUrl"), value.rstrip("/"))[1], "headers": lambda value, _: check_plain_headers(value), "limits": lambda value, connection: check_limits(value, connection.limits if connection else None),
    "capabilities": lambda value, _: check_capabilities(value), "testPath": lambda value, _: check_test_path(value), "caCertificate": lambda value, _: (certificates(value, "caCertificate"), value)[1] if value else None}


def checked(values, connection=None):
    """{column: value} for what was sent. The sign-in's settings are checked with its kind, whichever was sent."""
    try:
        kept = {COLUMNS[name]: CHECKS[name](value, connection) if name in CHECKS else value for name, value in values.items() if name in COLUMNS and name not in ("authType", "authSettings")}
        if "authType" in values or "authSettings" in values or not connection:
            kind = values.get("authType", connection.auth_type if connection else "none")
            same = connection and kind == connection.auth_type
            kept["auth_type"], kept["auth_settings"] = kind, check_auth(kind, values.get("authSettings", connection.auth_settings if same else {}))
    except ValueError as error:
        fail(400, str(error), "invalid_input")
    return kept


# ---------------------------------------------------------------------------
# Making and changing one
# ---------------------------------------------------------------------------


def create(request, actor, values):
    if values["adapter"] not in adapters():
        fail(400, f"adapter is one of: {', '.join(adapters())}.", "invalid_input")
    kept = {"limits": check_limits({}), "capabilities": [], "headers": {}, **checked(values)}
    try:
        with transaction.atomic():
            connection = Connection.objects.create(key=values["key"], adapter=values["adapter"], **kept, secrets={}, status="draft", config_version=1, editors=[str(actor["id"])], created_by=actor["id"], created_by_name=actor["name"],
                updated_by=actor["id"], updated_by_name=actor["name"])
            audit(request, actor, connection, "created", after=shown(connection, kept))
    except IntegrityError:
        fail(409, "A connection already has that key.", "already_exists")
    return connection


def shown(connection, columns):
    """The values an audit entry keeps. The certificate of an authority is public, but long."""
    return {column: bool(getattr(connection, column)) if column == "ca_certificate" else getattr(connection, column) for column in columns}


def origin(url):
    return check_address(url)[:3] if url else None


def touch(connection, actor, *, decisive):
    """Who changed it, and, when that matters, out of service until it is tested and approved again."""
    connection.updated_by, connection.updated_by_name, connection.updated_at = actor["id"], actor["name"], timezone.now()
    connection.editors = sorted({*connection.editors, str(actor["id"])})
    stopped = decisive and connection.status == "active"
    if decisive:
        connection.config_version += 1
        Http(connection).reset()
    if stopped:
        connection.status = "inactive"
    return stopped


def update(request, actor, id, values):
    with transaction.atomic():
        connection = locked(id)
        kept = {column: value for column, value in checked(values, connection).items() if value != getattr(connection, column)}
        if not kept:
            fail(400, "Nothing differs from what is saved.", "unchanged")
        gone = set(connection.capabilities) - set(kept.get("capabilities", connection.capabilities))
        in_use = Source.objects.filter(connection=connection, category__in=gone).first()
        if in_use:
            fail(409, f"{CATEGORIES[in_use.category].label} come from this connection. Move them to another source first.", "in_use")
        before, dropped = shown(connection, kept), dropped_credentials(connection, kept)
        for column, value in kept.items():
            setattr(connection, column, value)
        connection.secrets = {name: value for name, value in connection.secrets.items() if name not in dropped}
        stopped = touch(connection, actor, decisive=bool({name for name, column in COLUMNS.items() if column in kept} - HARMLESS))
        connection.save()
        audit(request, actor, connection, "changed", before=before, after=shown(connection, kept), **({"credentialsCleared": sorted(dropped)} if dropped else {}), **({"takenOutOfService": True} if stopped else {}))
    return connection


def dropped_credentials(connection, kept):
    """The secrets that don't survive a change: all of them when the address moves to another host, and those the new
    way of signing in doesn't use."""
    stored = set(connection.secrets)
    if "base_url" in kept and origin(kept["base_url"]) != origin(connection.base_url):
        return stored
    if "auth_settings" in kept and origin(kept["auth_settings"].get("tokenUrl")) != origin(connection.auth_settings.get("tokenUrl")):
        return stored & {"clientSecret", *CERTIFICATE}
    if "auth_type" in kept:
        return stored & (set(NEEDED[connection.auth_type]) - set(NEEDED[kept["auth_type"]]))
    return set()


def check_secret(name, value):
    if not isinstance(value, str) or not 0 < len(value) <= 8192 or re.search(r"[\x00-\x1f\x7f]", value):
        raise ValueError(f"{name} is text of up to 8192 characters on one line.")
    return value


def check_client_certificate(secrets):
    """The certificate and its key belong together, and the password opens the key."""
    given = {name: reveal(secrets[name]) if secrets.get(name) else None for name in CERTIFICATE}
    if not given["clientCertificate"] or not given["clientKey"]:
        return
    certificate = certificates(given["clientCertificate"], "clientCertificate")[0]
    password = given["clientKeyPassword"]
    try:
        key = serialization.load_pem_private_key(given["clientKey"].encode(), password.encode() if password else None)
    except (TypeError, ValueError):
        raise ValueError("clientKey isn’t a private key in PEM form that clientKeyPassword opens.") from None
    form = (serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    if key.public_key().public_bytes(*form) != certificate.public_key().public_bytes(*form):
        raise ValueError("clientKey isn’t the key of clientCertificate.")


def save_credentials(request, actor, id, values):
    """Each one sent replaces what is stored, null clears it, and one left out stays."""
    with transaction.atomic():
        connection = locked(id)
        allowed = {*NEEDED[connection.auth_type], *CERTIFICATE, "headers"}
        refused = sorted(set(values) - allowed)
        if refused:
            fail(400, f"{refused[0]} isn’t used by this connection’s way of signing in ({connection.auth_type}).", "invalid_input")
        secrets = dict(connection.secrets)
        try:
            for name, value in values.items():
                if name == "headers":
                    secrets["headers"] = seal_headers(connection, secrets.get("headers") or {}, value)
                elif value is None:
                    secrets.pop(name, None)
                else:
                    secrets[name] = encrypt_secret(value if name in CERTIFICATE[:2] and len(value) <= 50000 else check_secret(name, value))
            check_client_certificate(secrets)
        except ValueError as error:
            fail(400, str(error), "invalid_input")
        except SecretsKeyMissing:
            fail(500, "Credentials can’t be kept until this deployment has LOS_SECRETS_KEY. Nothing was saved.", "secrets_key_missing")
        connection.secrets = {name: value for name, value in secrets.items() if value}
        stopped = touch(connection, actor, decisive=True)
        connection.save()
        audit(request, actor, connection, "credentials_changed", set=sorted(name for name, value in values.items() if value is not None), cleared=sorted(name for name, value in values.items() if value is None), **({"takenOutOfService": True} if stopped else {}))
    return connection


def seal_headers(connection, stored, sent):
    if sent is None:
        return {}
    given = check_headers({name: value for name, value in sent.items() if value is not None}, "headers")
    if any(not TOKEN_NAME.fullmatch(str(name)) for name in sent):
        raise ValueError("headers: that isn’t the name of a header.")
    taken = {name.lower() for name in connection.headers}
    if any(name.lower() in taken for name in given):
        raise ValueError("headers: one of these is already among the connection’s ordinary headers.")
    kept = {name: value for name, value in stored.items() if name.lower() not in {name.lower() for name in sent}}
    kept.update({name: encrypt_secret(value) for name, value in given.items()})
    if len(kept) > 20:
        raise ValueError("headers is up to 20 names, each with a value.")
    return kept


# ---------------------------------------------------------------------------
# Testing it, and putting it into service
# ---------------------------------------------------------------------------


def test(request, actor, connection):
    """One request with its own address and credentials. The answer says what happened, never what was sent back."""
    missing = missing_credentials(connection)
    if missing:
        fail(409, f"Give its credentials first: {', '.join(missing)}.", "credentials_missing")
    version, ok, code = connection.config_version, True, None
    try:
        adapter = adapter_for(connection, patient=False)
        adapter.http.reset()  # somebody asks on purpose, so a connection being left alone is tried
        detail = adapter.test()
    except ProviderError as error:
        ok, code, detail = False, error.code, error.message
    with transaction.atomic():
        saved = Connection.objects.filter(id=connection.id, config_version=version).update(tested_version=version, tested_at=timezone.now(), test_ok=ok, test_detail=detail)
        audit(request, actor, connection, "tested", ok=ok, code=code, version=version)
    if not saved:
        fail(409, "The connection was changed while it was being tested. Test it again.", "stale")
    connection.refresh_from_db()
    return {"ok": ok, "code": code, "detail": detail, "connection": describe(connection)}


def propose_activation(request, actor, connection, reason):
    if connection.status == "active":
        fail(409, "It is in service already.", "unchanged")
    if not connection.tested:
        fail(409, "Test it first: the last test failed, or was before its last change.", "not_tested")
    return propose(request, actor, "connection.activate", connection.id, title=f"Put {connection.name} into service", reason=reason, payload={"version": connection.config_version}, authors=connection.editors,
        before={"status": connection.status}, after={"status": "active", "baseUrl": connection.base_url, "environment": connection.environment, "authType": connection.auth_type, "version": connection.config_version})


@kind("connection.activate", "Putting a connection into service", "connections")
def activate(change, actor):
    connection = Connection.objects.select_for_update().get(id=change.subject)
    if connection.config_version != change.payload["version"] or not connection.tested or connection.status == "active":
        fail(409, "The connection has changed since this was proposed. Reject it, test it and propose it again.", "stale")
    connection.status, connection.editors = "active", []
    connection.save(update_fields=["status", "editors"])


def deactivate(request, actor, id, reason):
    """At once, for anybody who manages integrations. What it gave stays in use until it is too old."""
    with transaction.atomic():
        connection = locked(id)
        if connection.status != "active":
            fail(409, "It isn’t in service.", "unchanged")
        connection.status = "inactive"
        connection.save(update_fields=["status"])
        stopped = SyncRun.objects.filter(connection=connection, status__in=SyncRun.OPEN).update(status="cancelled", lease=None, next_attempt_at=None, finished_at=timezone.now(), error_code="cancelled", error_message="The connection was taken out of service.")
        audit(request, actor, connection, "deactivated", reason=reason, synchronisationsStopped=stopped)
    return connection
