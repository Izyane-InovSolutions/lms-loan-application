"""Text messages to customers (api/_lib/sms.js): the provider from Settings → Notifications."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from core.settings_store import get_setting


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
        try:
            with urllib.request.urlopen(request, timeout=15) as answer:
                status, raw = answer.status, answer.read()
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
    except Exception:
        return False
