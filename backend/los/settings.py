"""Settings for the LOS Django backend. Everything comes from the environment, with the same
variable names the Node backend uses (see backend/docs/coverage/platform.md §6), so one
deployment env file serves both during the cut-over."""

from pathlib import Path
from urllib.parse import urlsplit

import environ

from core.openapi_components import APPEND_COMPONENTS as OPENAPI_COMPONENTS
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
env = environ.Env()

ENVIRONMENTS = ("production", "test", "development")


def _environment():
    """DJANGO_ENV, or NODE_ENV so the existing deployment env files keep working unchanged.

    Never guessed: a server whose environment is missing, misspelt or contradictory does not start,
    rather than start with development's demo sign-in, fixed key and open documentation."""
    named = {name: env(name, default="") for name in ("DJANGO_ENV", "NODE_ENV")}
    named = {name: value for name, value in named.items() if value}
    said = " and ".join(f'{name}="{value}"' for name, value in named.items()) or "neither DJANGO_ENV nor NODE_ENV is set"
    if len(set(named.values())) != 1 or not set(named.values()) <= set(ENVIRONMENTS):
        raise ImproperlyConfigured(
            f"Name this server's environment: set NODE_ENV (or DJANGO_ENV; the same if both) to exactly production, test or development. Now: {said}.")
    return next(iter(named.values()))


ENVIRONMENT = _environment()
IS_PRODUCTION = ENVIRONMENT == "production"
DEBUG = env.bool("DJANGO_DEBUG", default=False)
if IS_PRODUCTION and DEBUG:
    raise ImproperlyConfigured("Remove DJANGO_DEBUG in production: its error pages show settings and code.")

APP_URL = env("APP_URL", default="").rstrip("/")
# Keep-or-fix #2: emailed links must never be built from the request's Host header in
# production, so the backend refuses to start without APP_URL there.
if IS_PRODUCTION and not APP_URL:
    raise ImproperlyConfigured("Set APP_URL to this site's address (it is used in emailed links).")
# Development or test on this machine: only there are demo sign-in, the API documentation and the
# admin tools of accounts/auth.py features() on without being asked for. Production has no demo
# sign-in and no open documentation at all, whatever its address or its other variables say.
IS_LOCAL = not IS_PRODUCTION and (not APP_URL or urlsplit(APP_URL).hostname in ("localhost", "127.0.0.1", "::1"))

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
    "integrations",
]

MIDDLEWARE = [
    # Outermost: with eager Celery, runs the tasks a request queued once its response is
    # built, as Node's afterResponse work lands after the handler answers (core/after.py).
    "core.after.AfterResponseMiddleware",
    # Security headers and Cache-Control on every response, errors included.
    "core.middleware.SecurityHeadersMiddleware",
    "core.middleware.ProbeMiddleware",
    "core.middleware.ApiExceptionMiddleware",
    # server.js parses the JSON body before routing (bad JSON is a 400 even on an unknown route).
    "core.middleware.JsonBodyMiddleware",
    "core.middleware.SameOriginMiddleware",
    # Innermost: one reading of the products and collateral rules for each request (integrations/effective.py).
    "integrations.middleware.OneReading",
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
    "reports.overview.ROUTES",
    "applications.public.ROUTES",
    "applications.submission.ROUTES",
    "applications.cases.ROUTES",
    "applications.operations.ROUTES",
    "workflow.action_routes.ROUTES",
    "workflow.case_routes.ROUTES",
    "workflow.customer_routes.ROUTES",
    "workflow.document_routes.ROUTES",
    "workflow.case_work_routes.ROUTES",
    "workflow.stage_document_routes.ROUTES",
    # loan purposes, buyouts and clearance letters (Django only)
    "applications.loan_purposes.ROUTES",
    "applications.loan_policy.ROUTES",
    "applications.activation.ROUTES",
    "applications.own_loans.ROUTES",
    "applications.buyout_estimate.ROUTES",
    "applications.obligation_routes.ROUTES",
    # dashboard, then reports (Node's dashboardRoutes, reportRoutes)
    "reports.dashboard.ROUTES",
    "reports.performance.ROUTES",
    "reports.obligations.ROUTES",
    "staff.views.demo.ROUTES",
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
    "privacy.views.ROUTES",
    "staff.views.data_wipe.ROUTES",
    "configuration.template_routes.ROUTES",
    "staff.views.notifications.ROUTES",
    "staff.views.health.ROUTES",
    "staff.views.roles.ROUTES",
    # branding
    "configuration.routes.BRANDING_ROUTES",
    "workflow.routes.ROUTES",
    "applications.zra_routes.ROUTES",
    "applications.partner_routes.ROUTES",
    # configuration from other systems (Django only, docs/integrations/README.md)
    "integrations.routes.ROUTES",
]
# Called before every /api/v1 request, errors ignored (Node: refreshCrb()).
LOS_V1_BEFORE = []
# Standalone endpoints (server.js's fixed routes): absolute paths, matched exactly.
LOS_STANDALONE_ROUTES = ["accounts.otp.ROUTES", "applications.draft_public.ROUTES", "ai.routes.ROUTES", "staff.cron.ROUTES"]

# Only the API documentation pages are templates (core/api_docs.py; drf_spectacular's and core's own).
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True}]

ROOT_URLCONF = "los.urls"
WSGI_APPLICATION = "los.wsgi.application"
# Node matches routes with or without a trailing slash and never redirects.
APPEND_SLASH = False

DATABASES = {"default": env.db("DATABASE_URL", default="postgres://los:los@127.0.0.1:5432/los")}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)

REDIS_URL = env("REDIS_URL", default="redis://127.0.0.1:6379/0")
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}

LOS_SECRETS_KEY = env("LOS_SECRETS_KEY", default="")
# Keys LOS_SECRETS_KEY had before, while integration credentials are written again under the new one
# (manage.py reencrypt_integration_secrets, docs/integrations/SECURITY.md). Read only, and only for
# connections' credentials: Settings' secrets are read by Node too, which knows one key.
LOS_SECRETS_PREVIOUS_KEYS = env.list("LOS_SECRETS_PREVIOUS_KEYS", default=[])
CRON_SECRET = env("CRON_SECRET", default="")
# Local hour (TZ) after which Celery beat runs the daily maintenance (Node's LOS_MAINTENANCE_HOUR).
# Node: Number(process.env.LOS_MAINTENANCE_HOUR ?? 3), so a set-but-empty value (parity/stack.env) is 0
# rather than a startup crash.
def _js_hour(raw):
    # Number(): "" is 0; a non-number is NaN, and `hours < NaN` is false, so it runs at any hour (0).
    try:
        value = float(raw.strip() or 0)
    except ValueError:
        return 0.0
    return value if value == value else 0.0


LOS_MAINTENANCE_HOUR = _js_hour(env("LOS_MAINTENANCE_HOUR", default="3"))
CLIENT_IP_HEADER = env("CLIENT_IP_HEADER", default="").strip().lower()
# ZRA (applications/zra_routes.py). The local UAT gate reads the same variables as Node's
# api/_handlers/zra.js, compared as the exact string "true"; NODE_ENV (not DJANGO_ENV) as Node does.
ZRA_UAT_MODE = env("ZRA_UAT_MODE", default="") == "true"
ZRA_UAT_SMOKE_ENABLED = env("ZRA_UAT_SMOKE_ENABLED", default="") == "true"
ZRA_APPLICATION_LOOKUP_ENABLED = env("ZRA_APPLICATION_LOOKUP_ENABLED", default="") == "true"
ZRA_NODE_ENV = env("NODE_ENV", default="")
ZRA_VERCEL_ENV = env("VERCEL_ENV", default="")
ZRA_VERCEL = env("VERCEL", default="")
# The UAT Swagger UI's files, from the frontend's swagger-ui-dist package (Node read the same).
ZRA_SWAGGER_UI_DIR = Path(env("ZRA_SWAGGER_UI_DIR", default=str(BASE_DIR.parent / "frontend" / "node_modules" / "swagger-ui-dist")))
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

# /api/docs, /api/redoc, /api/schema and their files (core/api_docs.py). Off (404) unless IS_LOCAL or
# LOS_API_DOCS_ENABLED=true; production then shows them to signed-in administrators only.
LOS_API_DOCS_ENABLED = env.bool("LOS_API_DOCS_ENABLED", default=IS_LOCAL)

SPECTACULAR_SETTINGS = {
    "TITLE": "Loan Origination System API",
    "DESCRIPTION": "REST API of the Loan Origination System. Paths and responses match the contract in backend/contract.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "DEFAULT_GENERATOR_CLASS": "core.schema.RouteSchemaGenerator",
    "SCHEMA_PATH_PREFIX": r"/api(/v1)?",
    # core/api_docs.py serves these from the pinned drf-spectacular-sidecar (requirements.txt). Change
    # the versions here with it; tests/test_api_docs.py fails if they differ.
    "SWAGGER_UI_DIST": "/api/docs/assets/swagger-ui-5.33.1",
    "SWAGGER_UI_FAVICON_HREF": "/api/docs/assets/swagger-ui-5.33.1/favicon-32x32.png",
    "REDOC_DIST": "/api/docs/assets/redoc-2.5.4",
    # No validator badge: Swagger UI would send the schema's address to validator.swagger.io.
    "SWAGGER_UI_SETTINGS": {"deepLinking": True, "validatorUrl": None},
    # The shared Error/Ok schemas, error responses and security schemes of contract/openapi.base.yaml.
    "APPEND_COMPONENTS": OPENAPI_COMPONENTS,
    # Every operation is the contract's own (core.contract.documented), so drf-spectacular's enum
    # hoisting would only rename the contract's inline enums (Ok.ok -> OkEnum); keep them as written.
    "POSTPROCESSING_HOOKS": [
        "core.contract.add_contract_components",
    ],
}

# Celery: Node's afterResponse jobs (applications/tasks.py) and the daily maintenance check
# (staff/tasks.py). Task arguments are ids and non-secret context (core/task_payload.py).
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default=REDIS_URL)
CELERY_RESULT_BACKEND = None
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)
CELERY_TIMEZONE = TIME_ZONE
CELERY_ENABLE_UTC = True
CELERY_TASK_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# Publishing waits briefly for Redis, then core.after.dispatch runs the job in-process.
CELERY_TASK_PUBLISH_RETRY = True
CELERY_TASK_PUBLISH_RETRY_POLICY = {"max_retries": 3, "interval_start": 0, "interval_step": 0.5, "interval_max": 2}
CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": 3 * 60 * 60, "socket_connect_timeout": 5}
# One task at a time per worker process: slow LMS/email jobs don't hold others hostage.
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_WORKER_CANCEL_LONG_RUNNING_TASKS_ON_CONNECTION_LOSS = True
CELERY_TASK_DEFAULT_QUEUE = "los"
# Task modules outside INSTALLED_APPS (autodiscovery covers applications/tasks.py).
CELERY_IMPORTS = ["applications.tasks", "staff.tasks", "integrations.tasks"]
CELERY_TASK_ROUTES = {"los.maintenance.*": {"queue": "los-maintenance"}}
# After-response jobs: generous limits (document generation, LMS calls with their own timeouts).
CELERY_TASK_SOFT_TIME_LIMIT = 10 * 60
CELERY_TASK_TIME_LIMIT = 12 * 60
CELERY_TASK_ANNOTATIONS = {
    # Shorter than the maintenance mutex (2 h, staff/scheduler.py), so a run never outlives it.
    "los.maintenance.daily_check": {"soft_time_limit": 100 * 60, "time_limit": 110 * 60},
}
# How often beat checks whether the day's maintenance is due (Node: every 10 minutes). Only the
# Celery rehearsal shortens it; production keeps the default.
LOS_MAINTENANCE_CHECK_SECONDS = max(env.int("LOS_MAINTENANCE_CHECK_SECONDS", default=600), 5)
LOS_OBLIGATIONS_SECONDS = max(env.int("LOS_OBLIGATIONS_SECONDS", default=1800), 5)
LOS_INTEGRATIONS_SECONDS = max(env.int("LOS_INTEGRATIONS_SECONDS", default=60), 5)
CELERY_BEAT_SCHEDULE = {
    "los-daily-maintenance-check": {"task": "los.maintenance.daily_check", "schedule": float(LOS_MAINTENANCE_CHECK_SECONDS),
        "options": {"expires": LOS_MAINTENANCE_CHECK_SECONDS * 0.9}},
    # Reminders and checks for loan buyouts (applications/obligation_schedule.py). It does nothing while no case has any.
    "los-obligations": {"task": "los.maintenance.obligations", "schedule": float(LOS_OBLIGATIONS_SECONDS), "options": {"expires": LOS_OBLIGATIONS_SECONDS * 0.9}},
    # Retrieving configuration from other systems, when that is due (integrations/sync.py). It does nothing while the LOS is its own source.
    "los-integrations": {"task": "los.integrations.tick", "schedule": float(LOS_INTEGRATIONS_SECONDS), "options": {"expires": LOS_INTEGRATIONS_SECONDS * 0.9}},
}

# Preserve the existing SMTP deployment variables (Node/nodemailer).
EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_SSL = env("EMAIL_USE_SSL", default="").lower() == "true"
EMAIL_USE_TLS = not EMAIL_USE_SSL and env("EMAIL_USE_TLS", default="").lower() == "true"
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="") or EMAIL_HOST_USER
EMAIL_TIMEOUT = 30

# Configuration from other systems (integrations/). The currency this LOS lends in: a product in any other is never offered.
LOS_CURRENCY = env("LOS_CURRENCY", default="ZMW")
# Hosts on a private network that a connection may use, separated by commas. An administrator can't allow one: whoever runs the server does.
LOS_INTEGRATION_PRIVATE_HOSTS = env.list("LOS_INTEGRATION_PRIVATE_HOSTS", default=[])
# The protocols a connection can speak. A deployment adds the class of its own adapter here (integrations/providers/base.py).
LOS_INTEGRATION_ADAPTERS = ["integrations.providers.rest_json.RestJson", "integrations.providers.soap_xml.SoapXml"] + env.list("LOS_INTEGRATION_EXTRA_ADAPTERS", default=[])

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
}
