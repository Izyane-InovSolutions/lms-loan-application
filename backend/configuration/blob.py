"""Node-compatible file references through Django storage, local disk or django-storages S3.

Files live under ``settings.LOCAL_BLOB_DIR`` at the same pathnames Node uses (``putBlob`` sanitises
them the same way), and records keep ``{"url": "/local-blob/<pathname>", "pathname": ...}``, so a
file stored by either backend resolves in the other. (Vercel Blob is dropped: self-hosted only.)
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.core.files.base import ContentFile
from core.storage_backends import LocalBlobStorage, blob_storage

LOCAL_BLOB_URL_PREFIX = "/local-blob/"
MAX_SEGMENT_LENGTH = 120

log = logging.getLogger(__name__)


def _dir() -> Path:
    return Path(settings.LOCAL_BLOB_DIR)


def _path(pathname: str) -> str:
    # node:path.join normalises the segments (`a/../b` -> `b`); os.path.normpath does the same.
    return os.path.normpath(os.path.join(str(_dir()), pathname))


def _sanitize_segment(segment: str, is_filename: bool) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._@-]+", "-", str(segment))
    cleaned = re.sub(r"\.{2,}", ".", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    cleaned = re.sub(r"^[-.]+|[-.]+$", "", cleaned)
    safe = cleaned or "file"
    if len(safe) <= MAX_SEGMENT_LENGTH:
        return safe
    if not is_filename:
        return safe[:MAX_SEGMENT_LENGTH]
    dot = safe.rfind(".")
    extension = safe[dot:] if dot > 0 and len(safe) - dot <= 12 else ""
    return safe[: MAX_SEGMENT_LENGTH - len(extension)] + extension


def blob_folder_name(segment: str) -> str:
    """A folder name as put_blob stores it: ``ada+loans@example.com`` -> ``ada-loans@example.com``."""
    return _sanitize_segment(segment, False)


def sanitize_pathname(pathname: str) -> str:
    segments = [segment for segment in str(pathname).split("/") if segment]
    return "/".join(_sanitize_segment(segment, index == len(segments) - 1) for index, segment in enumerate(segments))


def put_blob(pathname: str, data: bytes, **options: Any) -> dict:
    """Stores the file; returns ``{"url", "pathname"}`` (Node's putLocal)."""
    safe = sanitize_pathname(pathname)
    storage = blob_storage()
    content = ContentFile(data, name=safe.rsplit("/", 1)[-1])
    content.content_type = options.get("contentType")
    stored = storage.save(safe, content)
    # Local URLs deliberately retain Node's literal @ spelling (Storage.url quotes it).
    url = f"{LOCAL_BLOB_URL_PREFIX}{stored}" if isinstance(storage, LocalBlobStorage) else storage.url(stored)
    return {"url": url, "pathname": stored}


def blob_pathname(ref: Any) -> str:
    """The store pathname of a stored file, from its record (older records only kept the URL)."""
    if isinstance(ref, dict) and ref.get("pathname"):
        return ref["pathname"]
    url = str(ref.get("url") or "") if isinstance(ref, dict) else ""
    if url.startswith(LOCAL_BLOB_URL_PREFIX):
        return url[len(LOCAL_BLOB_URL_PREFIX) :]
    parts = urlsplit(url)
    if parts.scheme and parts.netloc:
        return unquote(parts.path[1:])
    return url


def read_blob(ref: Any) -> dict | None:
    """``{"data", "contentType"}``, or None when the file is gone (any other error raises)."""
    try:
        with blob_storage().open(blob_pathname(ref), "rb") as handle:
            data = handle.read()
    except FileNotFoundError:
        return None
    return {"data": data, "contentType": (ref.get("contentType") if isinstance(ref, dict) else None) or None}


def delete_blobs(refs: list) -> None:
    """Removes the files the records point at (by ``url``, as Node does); missing files are fine."""
    storage = blob_storage()
    for ref in refs:
        if not isinstance(ref, dict) or not ref.get("url"):
            continue
        name = str(ref["url"]).replace(LOCAL_BLOB_URL_PREFIX, "", 1) if isinstance(storage, LocalBlobStorage) else blob_pathname(ref)
        # fs.rm(path, { force: true }): a missing file is fine, a folder is an error.
        if isinstance(storage, LocalBlobStorage) and os.path.isdir(storage.path(name)):
            raise IsADirectoryError(name)
        try:
            storage.delete(name)
        except FileNotFoundError:
            pass


def copy_blob(ref, pathname):
    """Copy a document without changing its old reference; the new key is sanitized once."""
    storage = blob_storage()
    safe = sanitize_pathname(pathname)
    with storage.open(blob_pathname(ref), "rb") as content:
        content.content_type = ref.get("contentType")
        stored = storage.save(safe, content)
    url = f"{LOCAL_BLOB_URL_PREFIX}{stored}" if isinstance(storage, LocalBlobStorage) else storage.url(stored)
    return {"url": url, "pathname": stored}


def list_blobs(prefix):
    """Yield existing keys and modification times, including files written before cut-over."""
    storage = blob_storage()
    if isinstance(storage, LocalBlobStorage):
        def walk(directory):
            try:
                directories, filenames = storage.listdir(directory)
            except FileNotFoundError:
                return
            for filename in filenames:
                name = directory.rstrip("/") + "/" + filename if directory else filename
                yield {"pathname": name, "url": LOCAL_BLOB_URL_PREFIX + name, "uploadedAt": storage.get_modified_time(name)}
            for child in directories:
                yield from walk(directory.rstrip("/") + "/" + child if directory else child)
        yield from walk(prefix)
    else:
        # S3's prefix filter supports pagination internally and never changes stored keys.
        for item in storage.bucket.objects.filter(Prefix=prefix):
            yield {"pathname": item.key, "url": storage.url(item.key), "uploadedAt": item.last_modified}


def delete_blobs_for_draft(draft):
    documents = (draft or {}).get("documents") or {}
    delete_blobs(list(documents.values()) if isinstance(documents, dict) else list(documents))
