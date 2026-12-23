"""Text messages to customers (api/_lib/sms.js): the provider from Settings → Notifications."""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from core.settings_store import get_setting

log = logging.getLogger("los.sms")

# Node: AbortSignal.timeout(15000), a limit on the whole call. urlopen's timeout limits each
# socket operation only, so the body is also read against this deadline.
SEND_TIMEOUT_SECONDS = 15


def _read_within(answer, deadline: float) -> bytes:
    chunks = []
    while True:
        if time.monotonic() > deadline:
            raise TimeoutError("The SMS provider did not answer in time.")
        chunk = answer.read1(65536)
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def to_zambian_e164(phone) -> str | None:
    digits = re.sub(r"\D", "", "" if not phone else str(phone))
    if len(digits) == 9:
        return f"+260{digits}"
    if len(digits) == 12 and digits.startswith("260"):
        return f"+{digits}"
    if len(digits) == 10 and digits.startswith("0"):
        return f"+260{digits[1:]}"
    return None


class AfricasTalking:
    name = "africastalking"

    def __init__(self, config: dict):
        self.username = config.get("username")
        self.api_key = config.get("apiKey")
        self.sender_id = config.get("senderId")

    def send(self, to: str, message: str) -> dict:
        host = "https://api.sandbox.africastalking.com" if self.username == "sandbox" else "https://api.africastalking.com"
        form = {"username": self.username, "to": to, "message": message}
        if self.sender_id:
            form["from"] = self.sender_id
        request = urllib.request.Request(
            f"{host}/version1/messaging",
            data=urllib.parse.urlencode(form).encode(),
            headers={"apiKey": self.api_key, "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        deadline = time.monotonic() + SEND_TIMEOUT_SECONDS
        try:
            with urllib.request.urlopen(request, timeout=SEND_TIMEOUT_SECONDS) as answer:
                status, raw = answer.status, _read_within(answer, deadline)
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read()
        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            payload = {}
        ok = 200 <= status < 300
        data = (payload if isinstance(payload, dict) else {}).get("SMSMessageData") or {}
        recipients = data.get("Recipients") or []
        recipient = recipients[0] if recipients else None
        if not ok or not recipient or (recipient.get("statusCode") or 0) >= 400:
            raise RuntimeError((recipient or {}).get("status") or data.get("Message") or f"SMS provider answered {status}")
        return {"id": recipient.get("messageId")}


def get_sms():
    """The configured sender, or None when texts are off or not set up."""
    config = get_setting("sms")
    if config.get("provider") == "africastalking" and config.get("username") and config.get("apiKey"):
        return AfricasTalking(config)
    return None


def text_customer(phone, message):
    from staff.inputs import js_slice
    if not get_setting("notifications").get("customerSms"):
        return False
    sms, to = get_sms(), to_zambian_e164(phone)
    if not sms or not to:
        return False
    try:
        sms.send(to, js_slice(message, 300))
        return True
    except Exception as error:  # noqa: BLE001 - a text never fails the work that sent it
        log.warning("[sms] could not text %s…: %s", to[:7], error)
        return False
