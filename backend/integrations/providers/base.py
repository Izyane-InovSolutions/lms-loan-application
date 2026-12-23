"""What every adapter has to do, and nothing about any one system.

An adapter speaks a protocol. It is told what to ask by a mapping's `request`, and gives back the records it found,
as plain dictionaries, page by page. It reads configuration only: there is no method here that could book, pay or
change anything, and transactions.py says what would have to exist before one could.

A deployment adds an adapter of its own by listing its class in LOS_INTEGRATION_ADAPTERS."""
import functools
import re
from abc import ABC, abstractmethod
from datetime import timezone

from django.conf import settings
from django.utils.module_loading import import_string

from ..mapping import MISSING, checksum, is_empty, parse_path, read_path, text

# An operation that isn't a plain GET is called only when its name says it reads, and nothing in it says it writes.
READS = {"get", "query", "list", "read", "find", "search", "retrieve", "fetch", "inquire", "enquire", "lookup", "view", "select", "export", "browse"}
WRITES = {"create", "update", "delete", "remove", "insert", "save", "write", "set", "post", "put", "add", "new", "modify", "change", "pay", "payment", "transfer", "disburse", "disbursement", "book", "booking", "reverse", "reversal",
    "cancel", "close", "approve", "authorise", "authorize", "submit", "execute", "debit", "credit", "upload", "import"}
DATE_FORMATS = ("iso", "date", "epoch_seconds", "epoch_milliseconds")


class ProviderError(Exception):
    """Why nothing could be retrieved. The message is ours and safe to show: it never repeats an answer, an address's
    query, or a credential. `retryable` means the same question may work later."""

    def __init__(self, code, message, *, retryable=False, retry_after=None):
        super().__init__(message)
        self.code, self.message, self.retryable, self.retry_after = code, message, retryable, retry_after


class Adapter(ABC):
    key = ""
    label = ""

    def __init__(self, connection, *, patient=True):
        """`patient` waits for the connection's rate limit and tries again; a web request does neither."""
        from .http import Http  # it needs ProviderError from here
        self.connection = connection
        self.http = Http(connection, patient=patient)

    @classmethod
    @abstractmethod
    def check_request(cls, value):
        """The `request` of a mapping as it will be stored, or ValueError in words for a person."""

    @abstractmethod
    def pages(self, request, *, since=None, external_id=None):
        """Yields lists of records (dicts). It either gives the whole answer or raises ProviderError: a list cut
        short must never look complete. `since` asks for what changed after a time, `external_id` for one record."""

    @classmethod
    def can(cls, request, kind):
        return {"full": True, "incremental": bool(request.get("since")), "single": bool(request.get("single"))}[kind]

    def test(self):
        """Reaches the system with the connection's own address and credentials. ProviderError when it can't."""
        return f"It answered {self.http.send('GET', self.connection.test_path or '/', accept='*/*').status}."


@functools.lru_cache(maxsize=1)
def adapters():
    found = {}
    for dotted in settings.LOS_INTEGRATION_ADAPTERS:
        adapter = import_string(dotted)
        if not issubclass(adapter, Adapter) or not adapter.key or adapter.key in found:
            raise RuntimeError(f"LOS_INTEGRATION_ADAPTERS: {dotted} isn’t an adapter with a key of its own.")
        found[adapter.key] = adapter
    return found


def adapter_for(connection, **options):
    adapter = adapters().get(connection.adapter)
    if not adapter:
        raise ProviderError("adapter_missing", f"This deployment has no “{connection.adapter}” adapter.")
    return adapter(connection, **options)


# ---------------------------------------------------------------------------
# What the adapters' requests have in common
# ---------------------------------------------------------------------------


def only_reads(name):
    parts = [part.lower() for part in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", name)]
    return bool(parts) and parts[0] in READS and not WRITES & set(parts)


def check_keys(value, allowed, where):
    if not isinstance(value, dict):
        raise ValueError(f"{where} is an object.")
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        raise ValueError(f"{where}.{unknown[0]} isn’t something this adapter knows. It knows: {', '.join(allowed)}.")
    return value


def check_address_path(path, where):
    """A path on the connection's own address: never another host, never up a level, never a hidden query."""
    if not isinstance(path, str) or not re.fullmatch(r"/[A-Za-z0-9._~!$&'()*+,;=:@%/{}-]{0,400}", path) or "//" in path or ".." in path.split("/") or re.search(r"%2[ef]", path, re.I):
        raise ValueError(f"{where} is a path on the connection’s address, starting with /. Put a query in params.")
    return path


def whole_number(value, where, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value) or not low <= value <= high:
        raise ValueError(f"{where} is a whole number from {low} to {high}.")
    return int(value)


def check_name(value, where):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_.$:\[\]-]{0,79}", value):
        raise ValueError(f"{where} is the name of a parameter.")
    return value


def check_path(value, where):
    try:
        parse_path(value)
    except ValueError as error:
        raise ValueError(f"{where}: {error}") from None
    return value


def check_pagination(value, where="request.pagination"):
    """How a long list is asked for in parts. `total` is where the answer says how many there are altogether: with
    it, a list that came back short is an error."""
    value = check_keys(value or {"style": "none"}, ("style", "parameter", "sizeParameter", "size", "first", "next", "total"), where)
    style = value.get("style", "none")
    if style not in ("none", "page", "offset", "cursor"):
        raise ValueError(f"{where}.style is one of: none, page, offset, cursor.")
    kept = {"style": style}
    if value.get("total"):
        kept["total"] = check_path(value["total"], f"{where}.total")
    if style == "none":
        return kept
    kept["parameter"] = check_name(value.get("parameter"), f"{where}.parameter")
    if value.get("sizeParameter"):
        kept["sizeParameter"] = check_name(value["sizeParameter"], f"{where}.sizeParameter")
    if style == "cursor":
        if not value.get("next"):
            raise ValueError(f"{where}.next says where the answer has the next cursor.")
        kept["next"] = check_path(value["next"], f"{where}.next")
        if "size" in value:
            kept["size"] = whole_number(value["size"], f"{where}.size", 1, 1000)
    else:
        kept["size"] = whole_number(value.get("size"), f"{where}.size", 1, 1000)
        kept["first"] = whole_number(value.get("first", 1 if style == "page" else 0), f"{where}.first", 0, 1)
    if "sizeParameter" in kept and "size" not in kept:
        raise ValueError(f"{where}.size goes with sizeParameter.")
    return kept


def check_since(value, where="request.since"):
    value = check_keys(value, ("parameter", "format"), where)
    style = value.get("format", "iso")
    if style not in DATE_FORMATS:
        raise ValueError(f"{where}.format is one of: {', '.join(DATE_FORMATS)}.")
    return {"parameter": check_name(value.get("parameter"), f"{where}.parameter"), "format": style}


def written_since(moment, style):
    moment = moment.astimezone(timezone.utc)
    return {"iso": moment.strftime("%Y-%m-%dT%H:%M:%SZ"), "date": moment.date().isoformat(), "epoch_seconds": str(int(moment.timestamp())), "epoch_milliseconds": str(int(moment.timestamp() * 1000))}[style]


# ---------------------------------------------------------------------------
# Reading a list to its end
# ---------------------------------------------------------------------------


def records_in(answer, path):
    """The list of records in an answer, or ProviderError. One object on its own is a list of one."""
    found = read_path(answer, path) if path else answer
    if found is MISSING or found is None:
        raise ProviderError("unexpected_answer", "The answer has no records where the mapping says they are.")
    if found == "":
        return []  # an empty XML element
    found = [found] if isinstance(found, dict) else found
    if not isinstance(found, list) or not all(isinstance(entry, dict) for entry in found):
        raise ProviderError("unexpected_answer", "What the mapping calls the records isn’t a list of them.")
    return found


def comparable(value):
    """With decimals as text, so one page can be told from another."""
    if isinstance(value, dict):
        return {key: comparable(entry) for key, entry in value.items()}
    if isinstance(value, list):
        return [comparable(entry) for entry in value]
    return value if value is None or isinstance(value, (bool, int, str)) else str(value)


def total_in(answer, path):
    total = read_path(answer, path)
    if not isinstance(total, (int, str)) or isinstance(total, bool) or not re.fullmatch(r"[0-9]{1,9}", str(total).strip()):
        raise ProviderError("unexpected_answer", "The answer doesn’t say how many records there are where the mapping says it does.")
    return int(str(total))


def paged(connection, request, ask):
    """Every page of a list, by `ask(parameters)` → the answer. It stops only where the list ends: a limit reached, a
    page that comes back again or a total that doesn't add up is an error, as the list would be incomplete."""
    paging, limits = request["pagination"], connection.limits
    style, size = paging["style"], paging.get("size")
    position, found, seen, expected = paging.get("first"), 0, set(), None
    for _ in range(limits["maxPages"]):
        parameters = {paging["sizeParameter"]: size} if paging.get("sizeParameter") else {}
        if position is not None:
            parameters[paging["parameter"]] = position
        answer = ask(parameters)
        records = records_in(answer, request.get("records"))
        found += len(records)
        if found > limits["maxRecords"]:
            raise ProviderError("too_many_records", f"It sent more than {limits['maxRecords']} records, the most this connection takes.")
        if paging.get("total") and expected is None:
            expected = total_in(answer, paging["total"])
        if records and style != "none":
            mark = checksum(comparable(records))
            if mark in seen:
                raise ProviderError("repeating_pages", "It sent the same page twice, so the list can’t be read to its end. Check the pagination.")
            seen.add(mark)
        yield records
        if style == "none" or style in ("page", "offset") and len(records) < size:
            break
        if style == "cursor":
            following = read_path(answer, paging["next"])
            if is_empty(following) or following is False:
                break
            position = text(following)
        else:
            position += 1 if style == "page" else size
    else:
        raise ProviderError("too_many_pages", f"The list goes on after {limits['maxPages']} pages, the most this connection takes.")
    if expected is not None and found != expected:
        raise ProviderError("incomplete_answer", f"It says there are {expected} records but sent {found}.", retryable=True)
