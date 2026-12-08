"""Turns a response into something comparable across two backends and two runs.

Ids, timestamps and secrets differ on every run, so they become placeholders. Ids keep
their identity within a test: the first id seen becomes <id:1>, and the same id is <id:1>
wherever it appears again (as a value, inside text, or as an object key), so "the case
returned is the case created" still holds.

Everything else is kept exactly, error `code`s included: they are part of the contract.
"""

import os
import re
from urllib.parse import parse_qsl, urlencode

from . import config

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
# Random ids that aren't UUIDs: session ids (16 hex), token hashes (64 hex), … The whole
# value must be hex, so colours ("#1b4f72") and ordinary words never match.
HEX_ID = re.compile(r"^[0-9a-f]{16,64}$")
TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# References carry the year they were made in (LOS-2026-000001); without this, every
# snapshot holding one would break on 1 January.
REFERENCE_YEAR = re.compile(r"\b([A-Z]{2,10})-(20\d{2})-(\d{3,})\b")
# Error codes are lower-case words joined by underscores (`invalid_input`, `stale`). Anything
# else under a `code` key in a response (an emailed code, a recovery code) is random, and in a
# request body `code` is always a code the test generated, so it is always hidden there.
ERROR_CODE = re.compile(r"^[a-z]+(_[a-z]+)*$")
# Epoch milliseconds from 2020 to 2040 (e.g. contactVerification.at).
EPOCH_MS = (1_577_836_800_000, 2_208_988_800_000)

# Values that are random by design. Matched on the key's lower-cased name.
SECRET_KEYS = {
    "token", "challenge", "secret", "otpauthurl", "qrcode", "qr", "recoverycodes",
    "referralcode", "drafttoken", "sessiontoken", "seal", "hash", "etag",
    "submissionkey", "consentcode", "verificationticket", "ticket",
}


class Normaliser:
    def __init__(self):
        self.ids = {}
        # Set while normalising a request body (see Recorder.add).
        self.in_request = False

    def _id(self, match) -> str:
        value = match.group(0).lower()
        if value not in self.ids:
            self.ids[value] = f"<id:{len(self.ids) + 1}>"
        return self.ids[value]

    def text(self, value: str) -> str:
        # The configured backend's origin changes with target and slot. Retain the
        # original Node slot-0 spelling used by snapshots; preserve every path, query
        # and external origin. Assertions still inspect the actual unnormalized URL.
        if value == config.BASE_URL or value.startswith(config.BASE_URL + "/"):
            value = "http://127.0.0.1:53001" + value[len(config.BASE_URL):]
        # UAT snapshots were recorded on slot 1. Only the test-generated request's
        # configured stub origin varies by slot; keep paths, queries and all other
        # origins intact. Response URLs remain subject to their existing explicit
        # assertions/scrubbing in the UAT tests.
        if self.in_request and os.environ.get("PARITY_ZRA_UAT") == "1" and (value == config.STUB_URL or value.startswith(config.STUB_URL + "/")):
            value = "http://127.0.0.1:57011" + value[len(config.STUB_URL):]
        if TIMESTAMP.match(value):
            return "<timestamp>"
        if DATE.match(value):
            return "<date>"
        whole = HEX_ID.match(value)
        if whole:
            return self._id(whole)
        value = REFERENCE_YEAR.sub(lambda m: f"{m.group(1)}-<year>-{m.group(3)}", value)
        return UUID.sub(self._id, value)

    def _is_secret(self, key: str, value) -> bool:
        name = key.lower()
        if name in SECRET_KEYS:
            return True
        if name == "code":
            return self.in_request or not (isinstance(value, str) and ERROR_CODE.match(value))
        if name == "version":
            # A random version string (the logo's); numbered versions are kept.
            return isinstance(value, str) and not value.isdigit()
        return False

    def value(self, value, key=None, mask=frozenset()):
        """`mask`: extra key names hidden for this one exchange (Api.request(mask=…))."""
        if key and value not in (None, "", [], {}) and (key in mask or self._is_secret(key, value)):
            return f"<{key}>"
        if isinstance(value, dict):
            return self._object(value, mask)
        if isinstance(value, list):
            return [self.value(v, None, mask) for v in value]
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, int) and not isinstance(value, bool) and EPOCH_MS[0] <= value <= EPOCH_MS[1]:
            return "<epoch-ms>"
        return value

    def _object(self, value: dict, mask) -> dict:
        # Ordinary keys first (sorted), so ids seen in them are numbered before any object
        # keyed by those ids (e.g. `verifications` keyed by document id) is reached.
        plain = sorted((k for k in value if not self._is_id(k)), key=str)
        keyed = sorted((k for k in value if self._is_id(k)), key=lambda k: (k.lower() not in self.ids, k))
        out = {}
        for k in plain:
            out[k] = self.value(value[k], k, mask)
        for k in keyed:
            out[self.text(k)] = self.value(value[k], k, mask)
        return dict(sorted(out.items(), key=lambda item: str(item[0])))

    @staticmethod
    def _is_id(key) -> bool:
        return isinstance(key, str) and bool(UUID.fullmatch(key) or HEX_ID.match(key))

    def query(self, raw: str, mask=frozenset()) -> str:
        """A query string with secret parameters (password-link tokens, …) hidden."""
        pairs = [(k, self.value(v, k, mask)) for k, v in parse_qsl(raw, keep_blank_values=True)]
        return urlencode(pairs, safe="<>:")

    def cookie(self, header: str) -> str:
        """`los_session=<value>; Path=/; …` with the value hidden and attributes sorted."""
        name_value, *attributes = [part.strip() for part in header.split(";")]
        name, _, value = name_value.partition("=")
        return "; ".join([f"{name}={'<cleared>' if not value else '<value>'}", *sorted(attributes, key=str.lower)])
