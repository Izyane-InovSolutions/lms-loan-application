# Django file storage

The application uses the `los_blobs` Django `STORAGES` alias. `configuration/blob.py`
retains Node's pathname sanitization, reference shape and local URL spelling. Existing
rows and keys are read as stored; uploads overwrite the same pathname instead of
silently adding a new suffix. Email and PDF letterheads use this same storage reader.

Local disk is the default (`LOS_BLOB_BACKEND=local`). `LOS_LOCAL_BLOB_DIR` must point
at the shared Node/Django file volume during cut-over. URLs stay `/local-blob/<pathname>`.

For an S3-compatible private bucket, install `backend/requirements.txt` and configure
the service environment (the application does not load env files):

| Variable | Meaning |
|---|---|
| `LOS_BLOB_BACKEND=s3` | Use `storages.backends.s3.S3Storage`. |
| `LOS_S3_BUCKET` | Required bucket name. |
| `LOS_S3_ENDPOINT_URL` | Optional S3-compatible endpoint; omit for AWS. |
| `LOS_S3_REGION` | Optional region. |
| `AWS_S3_ACCESS_KEY_ID` / `AWS_S3_SECRET_ACCESS_KEY` | Optional dedicated storage credentials; IAM credentials also work. |

The S3 backend has no pathname prefix and uses private objects, signed URLs and
overwrite semantics. Copy existing stored files to the same object keys before
switching storage. An old Vercel URL is resolved by its stored `pathname`, or by
decoding its URL path when the older record has no pathname. No production files
have been copied or changed during development.

Configuration follows the [django-storages S3 backend](https://django-storages.readthedocs.io/en/latest/backends/amazon-S3.html)
and [Django 5.2 file storage API](https://docs.djangoproject.com/en/5.2/ref/files/storage/).
Local golden tests compare actual write/read/overwrite/delete results with Node;
the S3 key/content-type check uses the actual backend with a mocked bucket and
explicit disposable credentials, without making a network call.
