"""Uploads: ``api/_lib/upload.js`` (readSingleUpload) and ``api/_lib/fileChecks.js``.

The file is judged by its first bytes, never the browser's name or type. Limits as formidable
(4.5 MB over all files, at most one file, no empty file) with Node's messages and codes.
Optional ClamAV scan (``CLAMAV_HOST``/``CLAMAV_PORT``; ``CLAMAV_REQUIRED=true`` refuses uploads
while the scanner is unreachable), read from the environment per call as Node reads process.env.

Original filenames are read from the multipart header using formidable's rules, because
Django otherwise strips slash-prefixed paths and HTML-unescapes names differently.
"""

from __future__ import annotations

import logging
import os
import re
import socket
import struct

from core.http import fail

MAX_FILE_SIZE = int(4.5 * 1024 * 1024)
CHUNK = 64 * 1024
HEIC_BRANDS = {"heic", "heix", "hevc", "heim", "heis", "mif1", "msf1"}

log = logging.getLogger(__name__)


def sniff_type(data: bytes) -> str | None:
    """The real type from the file's signature, or None for anything not accepted."""
    if not data or len(data) < 12:
        return None
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:8] == b"ftyp" and data[8:12].decode("latin-1") in HEIC_BRANDS:
        return "image/heic"
    return None


def assert_acceptable_file(data: bytes, allowed=None) -> str:
    detected = sniff_type(data)
    if not detected:
        fail(400, "This file isn’t a PDF or a photo we can accept. Upload a PDF, JPG or PNG.", "unsupported_type")
    if allowed and detected not in allowed:
        only_pdf = len(allowed) == 1 and allowed[0] == "application/pdf"
        fail(400, "Upload this document as a PDF." if only_pdf else "This file type isn’t accepted here.", "unsupported_type")
    return detected


def _clamd_scan(data: bytes, host: str, port: int, timeout: float = 15.0) -> dict:
    with socket.create_connection((host, port), timeout=timeout) as conn:
        conn.settimeout(timeout)
        conn.sendall(b"zINSTREAM\0")
        for offset in range(0, len(data), CHUNK):
            chunk = data[offset : offset + CHUNK]
            conn.sendall(struct.pack(">I", len(chunk)) + chunk)
        conn.sendall(struct.pack(">I", 0))
        reply = b""
        while True:
            part = conn.recv(4096)
            if not part:
                break
            reply += part
    text = reply.decode("utf-8", errors="replace").replace("\0", "").strip()
    if text.endswith("OK"):
        return {"clean": True}
    if text.endswith("FOUND"):
        return {"clean": False, "signature": re.sub(r"\s*FOUND$", "", re.sub(r"^stream:\s*", "", text))}
    raise OSError(f"unexpected scanner reply: {text[:80]}")


def assert_virus_free(data: bytes, scan=None) -> None:
    """Refuses infected files when a scanner is configured; fails open unless CLAMAV_REQUIRED=true."""
    host = (os.environ.get("CLAMAV_HOST") or "").strip()
    if not host:
        return
    try:
        port = int(os.environ.get("CLAMAV_PORT") or 0) or 3310
    except ValueError:
        port = 3310
    try:
        result = (scan or _clamd_scan)(data, host, port)
    except OSError as error:
        log.warning("[scan] could not scan an upload: %s", error)
        if os.environ.get("CLAMAV_REQUIRED") == "true":
            fail(503, "We can’t check uploads right now. Try again in a few minutes.", "scan_unavailable")
        return
    if not result["clean"]:
        log.warning("[scan] rejected an upload: %s", result.get("signature"))
        fail(400, "This file failed our security scan and wasn’t accepted. Upload a different copy.", "infected")


def check_upload(data: bytes, allowed=None) -> str:
    detected = assert_acceptable_file(data, allowed)
    assert_virus_free(data)
    return detected


def _bad_upload():
    fail(400, "Could not read the uploaded file.", "bad_upload")


def formidable_accepts(raw: bytes, boundary: str) -> bool:
    """Whether formidable's MultipartParser (formidable 3.5, src/parsers/Multipart.js) reads
    `raw` to a clean end. Django's parser is more forgiving (an unterminated body simply
    has no parts), but Node answers bad_upload for anything formidable refuses.

    Header bytes follow the state machine exactly. Part data is searched for the
    "\\r\\n--boundary" delimiter with bytes.find: the delimiter can only restart at its
    leading CR, so this finds what formidable's byte-at-a-time matcher finds.
    """
    if not raw:
        return True  # bytesExpected 0: formidable's DummyParser, no parts and no error
    delimiter = b"\r\n--" + boundary.encode("latin-1")
    size, i = len(raw), 0
    # START / START_BOUNDARY: "--boundary" at the very start, or "\r\n--boundary" later.
    index, last = 0, False
    while True:
        if i >= size:
            return False
        c = raw[i]
        if index == len(delimiter) - 2:
            if c == 0x2D:
                last = True
            elif c != 0x0D:
                return False
            index += 1
        elif index - 1 == len(delimiter) - 2:
            if last and c == 0x2D:
                return True  # END: anything after it is ignored
            if not last and c == 0x0A:
                i += 1
                break
            return False
        else:
            if c != delimiter[index + 2]:
                index = -2
            if c == delimiter[index + 2]:
                index += 1
        i += 1
    while True:
        # HEADER_FIELD_START right after a boundary line: the stream may end cleanly here.
        if i >= size:
            return True
        while True:  # header lines, until the blank line
            if i >= size:
                return False
            if raw[i] == 0x0D:  # HEADERS_ALMOST_DONE
                if i + 1 >= size or raw[i + 1] != 0x0A:
                    return False
                i += 2
                break
            length = 0
            while True:  # HEADER_FIELD
                if i >= size:
                    return False
                c = raw[i]
                if c == 0x0D:
                    length = -1  # a CR inside a field name ends the headers, as in formidable
                    break
                length += 1
                i += 1
                if c == 0x2D:
                    continue
                if c == 0x3A:
                    if length == 1:
                        return False  # empty field name
                    break
                if not 0x61 <= (c | 0x20) <= 0x7A:
                    return False
            if length == -1:
                continue
            while i < size and raw[i] == 0x20:  # HEADER_VALUE_START
                i += 1
            end = raw.find(b"\r", i)  # HEADER_VALUE
            if end < 0 or end + 1 >= size or raw[end + 1] != 0x0A:  # HEADER_VALUE_ALMOST_DONE
                return False
            i = end + 2
        # formidable's PART_BOUNDARY flag: set by "\r\n--boundary\r" and cleared only by the
        # LF that follows; a stale one makes a later "\r\n--boundary--" ordinary data.
        part_flag = False
        while True:  # PART_DATA
            found = raw.find(delimiter, i)
            if found < 0:
                return False  # ended inside the data or part-way through a delimiter
            after = found + len(delimiter)
            if after == size:
                return True  # ended right after "\r\n--boundary"
            c = raw[after]
            if c not in (0x0D, 0x2D):
                i = after
                continue
            if after + 1 >= size:
                return False
            part_flag = part_flag or c == 0x0D
            following = raw[after + 1]
            if part_flag:
                if following == 0x0A:
                    i = after + 2
                    break  # the next part's headers
            elif following == 0x2D:
                return True  # END
            i = after + 1


def formidable_reads(request) -> bool:
    """Whether formidable would parse this multipart request without an error: it takes the
    boundary with /boundary=(?:"([^"]+)"|([^;]+))/i and must read the body to its end."""
    boundary = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', request.META.get("CONTENT_TYPE", ""), re.I)
    return bool(boundary) and formidable_accepts(request.body, boundary[1] or boundary[2])


def original_filename(raw: bytes, content_type: str) -> str | None:
    """formidable Formidable._getFileName, before Django sanitizes the display name."""
    from django.http.multipartparser import parse_header_parameters
    _kind, params = parse_header_parameters(content_type)
    boundary = params.get("boundary")
    if not boundary:
        return None
    for part in raw.split(b"--" + boundary.encode("ascii")):
        headers, separator, _data = part.partition(b"\r\n\r\n")
        if not separator:
            continue
        match = re.search(rb"(?im)^content-disposition:[ \t]*(.*?)[\r]?$", headers)
        if not match:
            continue
        disposition = match[1].decode("utf-8", errors="replace")
        if parse_header_parameters(disposition)[1].get("name") != "file":
            continue
        name = re.search(r'\bfilename=("(.*?)"|([^()<>{}\[\]@,;:"?=\s/\t]+))($|;\s)', disposition, re.I)
        if name:
            value = (name[2] or name[3] or "").rsplit("\\", 1)[-1]
            return re.sub(r"&#([\d]{4});", lambda match: chr(int(match[1])), value.replace("%22", '"'))
    return None


def read_single_upload(request) -> dict:
    """``{"fields", "file": {"data", "filename", "contentType", "size"}}`` (Node's readSingleUpload)."""
    content_type = request.META.get("CONTENT_TYPE", "")
    if "multipart/form-data" not in content_type.lower():
        _bad_upload()
    if not formidable_reads(request):
        _bad_upload()
    try:
        filename = original_filename(request.body, content_type)
        files = request.FILES
        posted = request.POST
    except Exception:  # noqa: BLE001 - formidable: any parse error is bad_upload
        _bad_upload()
    every = [upload for name in files for upload in files.getlist(name)]
    if sum(upload.size for upload in every) > MAX_FILE_SIZE:
        fail(413, "That file is too large. Upload a file of 4 MB or less.", "file_too_large")
    if len(every) > 1 or any(upload.size == 0 for upload in every):
        _bad_upload()
    upload = files.get("file")
    if upload is None:
        fail(400, "Choose a file to upload.", "invalid_input")
    data = upload.read()
    detected = check_upload(data)
    fields = {key: posted.getlist(key)[0] for key in posted}
    return {"fields": fields, "file": {"data": data, "filename": filename or "document", "contentType": detected, "size": upload.size}}
