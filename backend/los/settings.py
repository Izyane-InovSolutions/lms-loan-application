"""Settings for the LOS Django backend. Everything comes from the environment, with the same
variable names the Node backend uses (see backend/docs/coverage/platform.md §6), so one
deployment env file serves both during the cut-over."""

from pathlib import Path

import environ

from core.openapi_components import APPEND_COMPONENTS as OPENAPI_COMPONENTS
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
env = environ.Env()

# NODE_ENV is read too, so the existing deployment env files keep working unchanged.
ENVIRONMENT = env("DJANGO_ENV", default=env("NODE_ENV", default="development"))
IS_PRODUCTION = ENVIRONMENT == "production"
DEBUG = env.bool("DJANGO_DEBUG", default=False)

APP_URL = env("APP_URL", default="").rstrip("/")
# Keep-or-fix #2: emailed links must never be built from the request's Host header in
# production, so the backend refuses to start without APP_URL there.
if IS_PRODUCTION and not APP_URL:
    raise ImproperlyConfigured("Set APP_URL to this site's address (it is used in emailed links).")

# Django's own signing key (unused for sessions, which are random tokens; see core.security).
SECRET_KEY = env("DJANGO_SECRET_KEY", default="") or env("LOS_SECRETS_KEY", default="") or "dev-only-not-secret"
if IS_PRODUCTION and SECRET_KEY == "dev-only-not-secret":
    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY (or LOS_SECRETS_KEY) in production.")

ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["*"])

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "rest_framework",
    "drf_spectacular",
    "core",
    "db",
    "accounts",
    "configuration",
    "applications",
]

MIDDLEWARE = [
    # Outermost: with eager Celery, runs the tasks a request queued once its response is
    # built, as Node's afterResponse work lands after the handler answers (core/after.py).
    "core.after.AfterResponseMiddleware",
    # Security headers and Cache-Control on every response, errors included.
    "core.middleware.SecurityHeadersMiddleware",
    "core.middleware.ApiExceptionMiddleware",
    # server.js parses the JSON body before routing (bad JSON is a 400 even on an unknown route).
    "core.middleware.JsonBodyMiddleware",
    "core.middleware.SameOriginMiddleware",
]

# Node-style route tables (core/routing.py), concatenated in Node's order. Node's order
# (api/v1/[...path].js): auth, verification, kyc, users, audit, overview, applications,
# workflow, stageDocuments, dashboard, reports, demo, settings, privacy, dataWipe,
# notifications, health, roles, templates, branding, workflowConfig, zra, partners, and
# drafts last (/drafts/:id must not shadow GET /drafts/file). Add "<module>.routes.ROUTES"
# at its place in that order.
LOS_V1_ROUTES = [
    "accounts.auth.ROUTES",
    "accounts.verification.ROUTES",
    "accounts.kyc.ROUTES",
    "staff.views.users.ROUTES",
    "staff.views.audit.ROUTES",
    "applications.public.ROUTES",
    "applications.submission.ROUTES",
    "applications.cases.ROUTES",
    "applications.operations.ROUTES",
    "workflow.action_routes.ROUTES",
    "workflow.case_routes.ROUTES",
    "workflow.customer_routes.ROUTES",
    "workflow.document_routes.ROUTES",
    "applications.matching.ROUTES",
    "applications.customer.ROUTES",
    "applications.files.ROUTES",
    "applications.prefill.ROUTES",
    "applications.draft_staff.ROUTES",
    "applications.rule_routes.ROUTES",
    # settings (the legal endpoints are part of Node's settingsRoutes)
    "configuration.settings_views.ROUTES",
    "configuration.connection_routes.ROUTES",
    "configuration.routes.LEGAL_ROUTES",
    "configuration.template_routes.ROUTES",
    "staff.views.notifications.ROUTES",
    "staff.views.health.ROUTES",
    "staff.views.roles.ROUTES",
    # branding
    "configuration.routes.BRANDING_ROUTES",
    "workflow.routes.ROUTES",
]
# Called before every /api/v1 request, errors ignored (Node: refreshCrb()).
LOS_V1_BEFORE = []
# Standalone endpoints (server.js's fixed routes): absolute paths, matched exactly.
LOS_STANDALONE_ROUTES = ["accounts.otp.ROUTES", "applications.draft_public.ROUTES", "ai.routes.ROUTES"]

ROOT_URLCONF = "los.urls"
WSGI_APPLICATION = "los.wsgi.application"
# Node matches routes with or without a trailing slash and never redirects.
APPEND_SLASH = False

DATABASES = {"default": env.db("DATABASE_URL", default="postgres://los:los@127.0.0.1:5432/los")}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)

REDIS_URL = env("REDIS_URL", default="redis://127.0.0.1:6379/0")
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}

LOS_SECRETS_KEY = env("LOS_SECRETS_KEY", default="")
CRON_SECRET = env("CRON_SECRET", default="")
CLIENT_IP_HEADER = env("CLIENT_IP_HEADER", default="").strip().lower()
SESSION_COOKIE_SECURE_SETTING = env("SESSION_COOKIE_SECURE", default="").strip().lower()
LOCAL_BLOB_DIR = Path(env("LOS_LOCAL_BLOB_DIR", default=str(BASE_DIR.parent / ".local-blob")))
LOS_BLOB_BACKEND = env("LOS_BLOB_BACKEND", default="local").strip().lower()
if LOS_BLOB_BACKEND not in ("local", "s3"):
    raise ImproperlyConfigured("LOS_BLOB_BACKEND must be local or s3.")
STORAGES = {
    "default": {"BACKEND": "core.storage_backends.LocalBlobStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    "los_blobs": {"BACKEND": "core.storage_backends.LocalBlobStorage"},
}
if LOS_BLOB_BACKEND == "s3":
    bucket = env("LOS_S3_BUCKET", default="").strip()
    if not bucket:
        raise ImproperlyConfigured("LOS_S3_BUCKET is required for S3 blob storage.")
    STORAGES["los_blobs"] = {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": {
        "bucket_name": bucket, "location": "", "file_overwrite": True,
        "default_acl": None, "querystring_auth": True,
        "endpoint_url": env("LOS_S3_ENDPOINT_URL", default="").strip() or None,
        "region_name": env("LOS_S3_REGION", default="").strip() or None,
    }}

TIME_ZONE = env("TZ", default="Africa/Lusaka")
USE_TZ = True
LANGUAGE_CODE = "en-us"
USE_I18N = False

# Node caps JSON bodies at 6 MB (server.js) and uploads at 4 MB in their handlers.
DATA_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024

REST_FRAMEWORK = {
    "EXCEPTION_HANDLER": "core.http.exception_handler",
    "DEFAULT_AUTHENTICATION_CLASSES": ["core.auth.SessionCookieAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
    # Node's JSON bytes (core/json.py): camelCase is the views' job, numbers/dates are this.
    "DEFAULT_RENDERER_CLASSES": ["core.json.NodeJSONRenderer"],
    # JSON bodies are parsed by core.middleware.JsonBodyMiddleware (read them with core.http.body);
    # DRF only parses uploads.
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.MultiPartParser",
        "rest_framework.parsers.FormParser",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Loan Origination System API",
    "DESCRIPTION": "REST API of the Loan Origination System. Paths and responses match the contract in backend/contract.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "DEFAULT_GENERATOR_CLASS": "core.schema.RouteSchemaGenerator",
    "SCHEMA_PATH_PREFIX": r"/api(/v1)?",
    # The shared Error/Ok schemas, error responses and security schemes of contract/openapi.base.yaml.
    "APPEND_COMPONENTS": OPENAPI_COMPONENTS,
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
        "core.contract.add_contract_components",
    ],
}

CELERY_BROKER_URL = env("CELERY_BROKER_URL", default=REDIS_URL)
CELERY_RESULT_BACKEND = None
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)
CELERY_TIMEZONE = TIME_ZONE

# Preserve the existing SMTP deployment variables (Node/nodemailer).
EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_SSL = env("EMAIL_USE_SSL", default="").lower() == "true"
EMAIL_USE_TLS = not EMAIL_USE_SSL and env("EMAIL_USE_TLS", default="").lower() == "true"
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="") or EMAIL_HOST_USER
EMAIL_TIMEOUT = 30

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
}
