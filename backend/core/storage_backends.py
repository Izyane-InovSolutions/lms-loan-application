"""Node-compatible filesystem storage and django-storages S3 configuration."""
from django.conf import settings
from django.core.files.storage import FileSystemStorage, storages


class LocalBlobStorage(FileSystemStorage):
    def __init__(self, **options):
        super().__init__(**{"location": settings.LOCAL_BLOB_DIR, "base_url": "/local-blob/", "allow_overwrite": True, **options})


def blob_storage():
    storage = storages["los_blobs"]
    # Tests and tenant-independent maintenance may override only LOCAL_BLOB_DIR.
    if isinstance(storage, LocalBlobStorage) and str(storage.location) != str(settings.LOCAL_BLOB_DIR.resolve()):
        return storages.create_storage(settings.STORAGES["los_blobs"])
    return storage
