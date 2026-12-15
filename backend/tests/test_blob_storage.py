"""Filesystem compatibility with Node and S3 object-key stability, with no service credentials."""
from unittest.mock import Mock

from django.test import override_settings

from configuration import blob
from tests import golden

MODULE = "test_blob_storage"


def test_local_storage_matches_node_and_overwrites_the_same_pathname(tmp_path):
    names = ["drafts/ada+loans@example.test/../My File.pdf", "logos/" + "x" * 150 + ".png", "drafts/中文/photo.png", "legal/current.pdf"]
    found = golden.expectations(MODULE, "local-storage", names, None)
    actual = []
    with override_settings(LOCAL_BLOB_DIR=tmp_path / "django"):
        for name in names:
            ref = blob.put_blob(name, b"first")
            replaced = blob.put_blob(name, b"second")
            read = blob.read_blob(ref)
            blob.delete_blobs([ref])
            actual.append({"ref": ref, "replaced": replaced, "data": read["data"].decode(), "contentType": read["contentType"], "missing": blob.read_blob(ref)})
    for source, _, expected in found:
        assert actual == expected, source


def test_s3_storage_keeps_existing_pathnames_and_content_type(monkeypatch):
    from storages.backends.s3 import S3Storage
    storage = S3Storage(bucket_name="offline-test-only", access_key="offline-key", secret_key="offline-secret", region_name="us-east-1", file_overwrite=True, location="")
    bucket = Mock()
    storage._bucket = bucket
    storage.url = Mock(return_value="https://storage.example.test/existing/file.pdf")
    monkeypatch.setattr(blob, "blob_storage", lambda: storage)
    ref = blob.put_blob("existing/file.pdf", b"%PDF-test", contentType="application/pdf")
    assert ref == {"pathname": "existing/file.pdf", "url": "https://storage.example.test/existing/file.pdf"}
    bucket.Object.assert_called_once_with("existing/file.pdf")
    upload = bucket.Object.return_value.upload_fileobj
    assert upload.call_args.args[0].read() == b"%PDF-test"
    assert upload.call_args.kwargs["ExtraArgs"]["ContentType"] == "application/pdf"
    # Existing Vercel URLs still resolve to their stored key after files are copied over.
    assert blob.blob_pathname({"url": "https://old.public.blob.vercel-storage.com/existing/file.pdf"}) == "existing/file.pdf"
