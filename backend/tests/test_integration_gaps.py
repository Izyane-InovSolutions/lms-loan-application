"""Integration branches that the black-box Node environment cannot exercise."""
import json
import struct
from urllib.parse import parse_qs

import pytest

from configuration import upload
from core.http import HttpError


@pytest.mark.parametrize("reply, expected", [(b"stream: OK\0", {"clean": True}), (b"stream: Eicar-Test-Signature FOUND\0", {"clean": False, "signature": "Eicar-Test-Signature"})])
def test_clamav_stream_framing_and_results(monkeypatch, reply, expected):
    class Scanner:
        def __init__(self):
            self.sent = []
            self.parts = iter([reply[:5], reply[5:], b""])
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def settimeout(self, timeout):
            assert timeout == 15
        def sendall(self, data):
            self.sent.append(data)
        def recv(self, size):
            return next(self.parts)

    scanner = Scanner()
    monkeypatch.setattr(upload.socket, "create_connection", lambda address, timeout: scanner)
    data = b"x" * (upload.CHUNK + 3)
    assert upload._clamd_scan(data, "scanner.test", 3310) == expected
    assert scanner.sent == [b"zINSTREAM\0", struct.pack(">I", upload.CHUNK) + data[:upload.CHUNK], struct.pack(">I", 3) + b"xxx", b"\0\0\0\0"]


def test_upload_scan_rejects_infection_and_required_unavailable_scanner(monkeypatch):
    monkeypatch.setenv("CLAMAV_HOST", "scanner.test")
    with pytest.raises(HttpError) as caught:
        upload.assert_virus_free(b"file", scan=lambda *args: {"clean": False, "signature": "test-virus"})
    assert (caught.value.status, caught.value.code) == (400, "infected")

    def unavailable(*args):
        raise OSError("scanner unavailable")

    monkeypatch.setenv("CLAMAV_REQUIRED", "true")
    with pytest.raises(HttpError) as caught:
        upload.assert_virus_free(b"file", scan=unavailable)
    assert (caught.value.status, caught.value.code) == (503, "scan_unavailable")
    monkeypatch.setenv("CLAMAV_REQUIRED", "false")
    upload.assert_virus_free(b"file", scan=unavailable)


@pytest.mark.parametrize("status, recipient, expected", [
    (201, {"statusCode": 101, "messageId": "sent-1"}, "sent-1"),
    (200, {"statusCode": 401, "status": "InvalidPhoneNumber"}, None),
    (503, None, None),
])
def test_sms_transport_and_delivery_refusal(monkeypatch, status, recipient, expected):
    from accounts.sms import AfricasTalking
    from accounts import sms

    class Answer:
        def __init__(self):
            self.status = status
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def read(self):
            return json.dumps({"SMSMessageData": {"Recipients": [recipient] if recipient else []}}).encode()

        def read1(self, _size=-1):  # http.client.HTTPResponse: the body once, then b""
            body, self.read1 = self.read(), lambda _size=-1: b""
            return body

    def send(request, timeout):
        assert request.full_url == "https://api.sandbox.africastalking.com/version1/messaging"
        assert timeout == 15 and request.method == "POST"
        assert request.get_header("Apikey") == "test-only-key"
        assert parse_qs(request.data.decode()) == {"username": ["sandbox"], "to": ["+260977000111"], "message": ["Code 123456"], "from": ["LENDER"]}
        return Answer()

    monkeypatch.setattr(sms.urllib.request, "urlopen", send)
    provider = AfricasTalking({"username": "sandbox", "apiKey": "test-only-key", "senderId": "LENDER"})
    if expected:
        assert provider.send("+260977000111", "Code 123456") == {"id": expected}
    else:
        with pytest.raises(RuntimeError, match="InvalidPhoneNumber" if recipient else "SMS provider answered 503"):
            provider.send("+260977000111", "Code 123456")
