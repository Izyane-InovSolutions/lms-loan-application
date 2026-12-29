"""ClamAV upload scanning (configuration/upload.py) against a real clamd and local fake scanners.

Live tests need a disposable clamd and are skipped unless LOS_IT_CLAMAV=host:port is set:

    docker run -d --name los-it-clamav -p 127.0.0.1:53310:3310 clamav/clamav:stable
    LOS_IT_CLAMAV=127.0.0.1:53310 pytest tests/test_integration_clamav.py

The only "malware" used is the EICAR test string, assembled at run time so this source file
itself never carries the signature (a desktop antivirus would quarantine it otherwise).

Storage is checked through the real applicant upload route (POST /api/draft/documents, which
scans before put_blob) with LOCAL_BLOB_DIR pointed at a temporary folder, and through
read_single_upload, the shared reader of every staff upload route.
"""
import functools
import os
import secrets
import time
import uuid

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory

from configuration import upload
from core.http import HttpError
from core.kv import kv

from ._integration_servers import TcpStub, closed_port

LIVE = os.environ.get("LOS_IT_CLAMAV", "").strip()
live = pytest.mark.skipif(not LIVE, reason="set LOS_IT_CLAMAV=host:port (a disposable clamd) to run the live ClamAV tests")
FIELD = "personal.documents.payslips"


def eicar() -> bytes:
    """The 68-byte EICAR anti-virus test string (harmless by definition)."""
    return ("X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-" + "ANTIVIRUS-" + "TEST-FILE!$H+H*").encode()


def pdf_with(stream: bytes, padding: int = 0) -> bytes:
    """A minimal PDF whose one stream object holds `stream`; `padding` bytes of comment first."""
    head = b"%PDF-1.4\n" + (b"%" + b"p" * (padding - 2) + b"\n" if padding else b"")
    return head + b"1 0 obj\n<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


CLEAN_PDF = pdf_with(b"BT /F1 12 Tf 30 60 Td (Integration test payslip) Tj ET")


# --- fixtures ------------------------------------------------------------------------------------


@pytest.fixture
def scanner(monkeypatch):
    """Points the upload scan at host:port; required=None leaves CLAMAV_REQUIRED unset."""
    for name in ("CLAMAV_HOST", "CLAMAV_PORT", "CLAMAV_REQUIRED"):
        monkeypatch.delenv(name, raising=False)

    def configure(host, port, required=None):
        monkeypatch.setenv("CLAMAV_HOST", host)
        monkeypatch.setenv("CLAMAV_PORT", str(port))
        if required is not None:
            monkeypatch.setenv("CLAMAV_REQUIRED", required)

    return configure


@pytest.fixture
def short_scan_timeout(monkeypatch):
    """The scan timeout is a hard-coded 15 s default; shrink it so hang tests stay fast."""
    monkeypatch.setattr(upload, "_clamd_scan", functools.partial(upload._clamd_scan, timeout=0.5))


@pytest.fixture
def blob_dir(tmp_path, settings):
    settings.LOCAL_BLOB_DIR = tmp_path / "blob"
    return settings.LOCAL_BLOB_DIR


@pytest.fixture
def draft():
    token, email = secrets.token_hex(24), f"it-clamav-{uuid.uuid4().hex[:10]}@integration.test"
    kv.set(f"draftToken:{token}", email, ex=600)
    kv.set(f"draft:{email}", {"loanType": "personal"}, ex=600)
    yield {"token": token, "email": email}
    kv.delete(f"draftToken:{token}")
    kv.delete(f"draft:{email}")


def post_upload(draft, data, name="payslips.pdf"):
    return Client().post("/api/draft/documents", {"fieldKey": FIELD, "file": SimpleUploadedFile(name, data, content_type="application/pdf")}, HTTP_AUTHORIZATION=f"Bearer {draft['token']}")


def stored(blob_dir):
    return sorted(path for path in blob_dir.rglob("*") if path.is_file()) if blob_dir.exists() else []


def assert_nothing_released(draft, blob_dir):
    assert stored(blob_dir) == []
    assert FIELD not in (kv.get(f"draft:{draft['email']}").get("documents") or {})


def assert_released(draft, blob_dir, data):
    files = stored(blob_dir)
    assert len(files) == 1 and files[0].read_bytes() == data
    assert kv.get(f"draft:{draft['email']}")["documents"][FIELD]["size"] == len(data)


def live_address():
    host, _, port = LIVE.rpartition(":")
    return host, int(port)


# --- live clamd ----------------------------------------------------------------------------------


@live
def test_live_clean_file_is_clean():
    assert upload._clamd_scan(CLEAN_PDF, *live_address()) == {"clean": True}


@live
def test_live_eicar_string_is_detected():
    result = upload._clamd_scan(eicar(), *live_address())
    assert result["clean"] is False and "Eicar" in result["signature"]


@live
def test_live_eicar_split_across_instream_chunks_is_detected():
    """EICAR starts 20 bytes before the first 64 KiB chunk boundary: clamd must reassemble."""
    data = pdf_with(eicar(), padding=upload.CHUNK - 20 - len(b"%PDF-1.4\n1 0 obj\n<< /Length 68 >>\nstream\n"))
    start = data.index(b"X5O!")
    assert start < upload.CHUNK < start + 68
    result = upload._clamd_scan(data, *live_address())
    assert result["clean"] is False and "Eicar" in result["signature"]


@live
def test_live_large_clean_file_streams_in_many_chunks():
    data = pdf_with(b"0" * (4 * 1024 * 1024))
    assert len(data) // upload.CHUNK >= 64
    assert upload._clamd_scan(data, *live_address()) == {"clean": True}


@live
@pytest.mark.django_db
def test_live_clean_upload_is_scanned_and_stored(scanner, draft, blob_dir):
    scanner(*live_address(), required="true")
    response = post_upload(draft, CLEAN_PDF)
    assert response.status_code == 200, response.content
    assert response.json()["contentType"] == "application/pdf"
    assert_released(draft, blob_dir, CLEAN_PDF)


@live
@pytest.mark.django_db
@pytest.mark.parametrize("required", ["true", None])
def test_live_eicar_upload_is_rejected_and_never_stored(scanner, draft, blob_dir, required):
    scanner(*live_address(), required=required)
    response = post_upload(draft, pdf_with(eicar()))
    assert response.status_code == 400
    assert response.json() == {"code": "infected", "message": "This file failed our security scan and wasn’t accepted. Upload a different copy."}
    assert_nothing_released(draft, blob_dir)


# --- fake scanners (always run) ------------------------------------------------------------------


def test_fake_scanner_receives_the_whole_file_in_framed_chunks():
    data = pdf_with(b"x" * (upload.CHUNK * 2 + 5))
    with TcpStub("clamd", b"stream: OK\0") as fake:
        assert upload._clamd_scan(data, "127.0.0.1", fake.port) == {"clean": True}
    assert fake.sessions[0]["command"] == b"zINSTREAM\0"
    assert fake.sessions[0]["data"] == data and fake.sessions[0]["chunks"] == 3


def test_unavailable_scanner_raises_oserror():
    started = time.monotonic()
    with pytest.raises(OSError):
        upload._clamd_scan(CLEAN_PDF, "127.0.0.1", closed_port(), timeout=3)
    assert time.monotonic() - started < 5


def test_hanging_scanner_times_out():
    with TcpStub("silent") as fake:
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            upload._clamd_scan(CLEAN_PDF, "127.0.0.1", fake.port, timeout=0.5)
        assert time.monotonic() - started < 3


def test_scanner_that_answers_ok_but_never_closes_is_a_timeout_not_a_pass():
    """The reply is read until EOF, so an "OK" on a connection left open is never trusted."""
    with TcpStub("clamd", b"stream: OK\0", close_after_reply=False) as fake:
        with pytest.raises(TimeoutError):
            upload._clamd_scan(CLEAN_PDF, "127.0.0.1", fake.port, timeout=0.5)


@pytest.mark.parametrize("reply", [b"", b"stream: UNKNOWN\0", b"INSTREAM size limit exceeded. ERROR\0", b"UNKNOWN COMMAND\0", b"\xff\xfe\x00garbage"])
def test_invalid_scanner_reply_raises_oserror(reply):
    with TcpStub("clamd", reply) as fake:
        with pytest.raises(OSError, match="unexpected scanner reply"):
            upload._clamd_scan(CLEAN_PDF, "127.0.0.1", fake.port)


@pytest.mark.django_db
@pytest.mark.parametrize("failure", ["refused", "timeout", "invalid_reply"])
def test_required_scanner_failure_refuses_and_stores_nothing(scanner, short_scan_timeout, draft, blob_dir, failure):
    fake = TcpStub("silent" if failure == "timeout" else "clamd", b"garbage\0").start()
    try:
        scanner("127.0.0.1", closed_port() if failure == "refused" else fake.port, required="true")
        response = post_upload(draft, CLEAN_PDF)
    finally:
        fake.stop()
    assert response.status_code == 503
    assert response.json() == {"code": "scan_unavailable", "message": "We can’t check uploads right now. Try again in a few minutes."}
    assert_nothing_released(draft, blob_dir)


@pytest.mark.django_db
@pytest.mark.parametrize("failure", ["refused", "timeout", "invalid_reply"])
def test_optional_scanner_failure_fails_open_and_stores_the_unscanned_file(scanner, short_scan_timeout, draft, blob_dir, failure):
    """Documented behaviour (and Node's): without CLAMAV_REQUIRED=true an unscanned file is kept."""
    fake = TcpStub("silent" if failure == "timeout" else "clamd", b"garbage\0").start()
    try:
        scanner("127.0.0.1", closed_port() if failure == "refused" else fake.port)
        response = post_upload(draft, CLEAN_PDF)
    finally:
        fake.stop()
    assert response.status_code == 200
    assert_released(draft, blob_dir, CLEAN_PDF)


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["TRUE", "True", "1", "yes", " true"])
def test_only_the_exact_string_true_makes_the_scanner_required(scanner, short_scan_timeout, draft, blob_dir, value):
    scanner("127.0.0.1", closed_port(), required=value)
    response = post_upload(draft, CLEAN_PDF)
    assert response.status_code == 200
    assert_released(draft, blob_dir, CLEAN_PDF)


@pytest.mark.django_db
def test_required_without_a_host_does_no_scan_at_all(monkeypatch, draft, blob_dir):
    """CLAMAV_REQUIRED=true has no effect while CLAMAV_HOST is unset: uploads are stored unscanned."""
    monkeypatch.delenv("CLAMAV_HOST", raising=False)
    monkeypatch.setenv("CLAMAV_REQUIRED", "true")
    response = post_upload(draft, CLEAN_PDF)
    assert response.status_code == 200
    assert_released(draft, blob_dir, CLEAN_PDF)


@pytest.mark.django_db
def test_fake_found_reply_rejects_and_stores_nothing(scanner, draft, blob_dir):
    with TcpStub("clamd", b"stream: Eicar-Test-Signature FOUND\0") as fake:
        scanner("127.0.0.1", fake.port)
        response = post_upload(draft, CLEAN_PDF)
    assert response.status_code == 400 and response.json()["code"] == "infected"
    assert fake.sessions[0]["data"] == CLEAN_PDF
    assert_nothing_released(draft, blob_dir)


@pytest.mark.django_db
def test_unsupported_type_is_refused_before_the_scanner_is_contacted(scanner, draft, blob_dir):
    with TcpStub("clamd", b"stream: OK\0") as fake:
        scanner("127.0.0.1", fake.port, required="true")
        response = post_upload(draft, eicar(), name="eicar.pdf")
    assert response.status_code == 400 and response.json()["code"] == "unsupported_type"
    assert fake.sessions == []
    assert_nothing_released(draft, blob_dir)


@pytest.mark.parametrize("reply, required, expected", [
    (b"stream: Eicar-Test-Signature FOUND\0", None, (400, "infected")),
    (None, "true", (503, "scan_unavailable")),
])
def test_shared_staff_upload_reader_raises_before_returning_the_file(scanner, short_scan_timeout, reply, required, expected):
    """read_single_upload (every staff upload route) only hands bytes back after a clean scan."""
    fake = TcpStub("clamd" if reply else "silent", reply or b"").start()
    try:
        scanner("127.0.0.1", fake.port, required=required)
        request = RequestFactory().post("/upload", {"file": SimpleUploadedFile("doc.pdf", CLEAN_PDF, content_type="application/pdf")})
        with pytest.raises(HttpError) as caught:
            upload.read_single_upload(request)
    finally:
        fake.stop()
    assert (caught.value.status, caught.value.code) == expected
