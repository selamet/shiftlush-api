"""Settings shared by every environment.

Environment-specific modules import this with `from .base import *` and then
override. Nothing here reads `os.environ` directly — everything goes through
django-environ so types and defaults live in one place.
"""

from pathlib import Path

import environ
from corsheaders.defaults import default_headers

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

# --------------------------------------------------------------------------
# Core
# --------------------------------------------------------------------------

SECRET_KEY = env("DJANGO_SECRET_KEY", default="insecure-development-key")
DEBUG = False
ALLOWED_HOSTS: list[str] = env.list("DJANGO_ALLOWED_HOSTS", default=[])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third party
    "rest_framework",
    "django_filters",
    "corsheaders",
    "drf_spectacular",
    # Local
    "core",
    "apps.address",
    "apps.companies",
    "apps.users",
    "apps.customers",
    "apps.properties",
    "apps.elevators",
    "apps.contracts",
    "apps.attachments",
    "apps.maintenance",
    "apps.faults",
    "apps.inspections",
    "apps.portal",
    "apps.billing",
    "apps.quotes",
    "apps.reports",
    "apps.ledger",
    "apps.sharing",
    "apps.stock",
    "apps.notifications",
    "apps.messaging",
    "apps.einvoice",
    "apps.onboarding",
    "apps.notes",
    "apps.checkins",
    "apps.assistant",
    "apps.projects",
    # The queue for django.tasks: PostgreSQL, not a broker. See TASKS below.
    "django_tasks_db",
    "apps.audit",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    # Immediately after SecurityMiddleware, which is where it has to be: it
    # serves static files before anything else in the chain gets to run.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.RequestIDMiddleware",
    # Must run after authentication: it reads the company off the user.
    "core.middleware.CompanyContextMiddleware",
    "core.middleware.RateLimitHeaderMiddleware",
    "core.middleware.APIVersionHeaderMiddleware",
]

#: How many proxies of our own stand in front of the application, and therefore
#: how many `X-Forwarded-For` entries were written by something we trust. Zero
#: here: locally and in the test suite nothing is in front, so the header — if
#: one arrives at all — was written by the caller. Production sets one, for
#: Caddy. See core.client_ip for what the number does and which way it fails.
TRUSTED_PROXY_COUNT = env.int("TRUSTED_PROXY_COUNT", default=0)

ROOT_URLCONF = "config.urls"

# Off. APPEND_SLASH exists for a human typing a URL into a browser bar; this is
# an API whose clients are generated from a contract that spells every path
# exactly. What the redirect costs is the failure mode: a browser will not
# follow a redirect on a preflighted request — and every authenticated call is
# preflighted, because it carries an Authorization header — so it reports the
# 301 as a CORS error, with no response body and a cause that is not CORS. A
# plain 404 in the documented envelope says what is actually wrong.
APPEND_SLASH = False
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------

# Local development and tests run on SQLite so nothing has to be installed or
# started first. Production is PostgreSQL, set through DATABASE_URL.
#
# Two things genuinely cannot be exercised on SQLite and have to be verified
# against PostgreSQL before release:
#   - the pg_trgm index behind neighbourhood typeahead has no SQLite equivalent,
#     so that search falls back to a prefix match locally;
#   - JSONB query operators used on audit_log are emulated by SQLite's JSON1 and
#     do not have the same semantics.
# Everything else the schema relies on — partial unique indexes and check
# constraints — is supported by both.
DATABASES = {"default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")}

# --------------------------------------------------------------------------
# Cache and queue
# --------------------------------------------------------------------------

# Both Redis endpoints are shared with other applications on the same server,
# and Redis ACLs are not database-aware — a key pattern matches in all sixteen
# numbered databases — so the credential is confined to keys beginning with
# `shiftlush:` and is refused SELECT. KEY_PREFIX below is what keeps every key
# inside that namespace; without it the connection authenticates and then fails
# on the first write with NOPERM.
REDIS_KEY_PREFIX = "shiftlush"

REDIS_URL = env("REDIS_URL", default="")

# Left unset locally, for the same reason the database defaults to SQLite:
# nothing has to be running first. The in-memory cache is per-process, so
# anything that has to be shared between workers — a rate limit, a lock — does
# not behave here the way it will in production and has to be checked against
# Redis before release.
CACHES = {
    "default": (
        {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": REDIS_KEY_PREFIX,
        }
        if REDIS_URL
        else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    )
}

#: The broker for background work. Nothing reads it yet — it is provisioned
#: alongside REDIS_URL so that adding Celery is a code change rather than
#: another pass over the server's environment.
#:
#: It is a second Redis instance, not another database on the first one, because
#: `maxmemory-policy` belongs to the server: the cache endpoint evicts under
#: memory pressure and would drop queued tasks along with cache entries. The
#: queue endpoint never evicts, so a full queue fails loudly instead.
#:
#: Kombu writes unprefixed keys (`celery`, `unacked`, `_kombu.binding.*`) unless
#: told otherwise, and the ACL refuses every one of them, so whatever wires the
#: broker up must pass `{"global_keyprefix": f"{REDIS_KEY_PREFIX}:"}` as a
#: transport option.
REDIS_QUEUE_URL = env("REDIS_QUEUE_URL", default="")

# Background work goes through django.tasks (spec 2.5: not Celery). Django 6.1
# ships no backend that a worker can run, so production uses django-tasks-db,
# which keeps the queue in the application database: a task enqueued in a
# transaction commits or rolls back with the rows it is about. REDIS_QUEUE_URL
# above is provisioned but unread — nothing here needs a broker at this volume.
# Development and tests override this with the immediate backend.
TASKS = {"default": {"BACKEND": "django_tasks_db.DatabaseBackend"}}

# --------------------------------------------------------------------------
# Address data
# --------------------------------------------------------------------------

#: Which provinces this deployment's address tables hold, by licence-plate code
#: — the number that is already `Province.id`, fixed by law and stable across
#: the yearly data refresh in a way names are not.
#:
#: A firm works one province, and an address picker offering the other eighty is
#: a list nobody can scan. The scope belongs here, to the deployment, rather
#: than to whatever rows happen to be in the table: a hand-written DELETE
#: survives restarts (`--if-missing` only asks whether the tables are non-empty)
#: right up until the yearly refresh or a rebuilt environment puts all 81 back,
#: silently. `load_address_data` reads this on every load path, so it cannot.
#:
#: **Empty means the whole country.** That is what keeps every environment that
#: never sets it — development, CI, which builds one from nothing — loading the
#: same 81 provinces it always did. A second deployment, for a firm in another
#: province, is this one variable and no code.
ADDRESS_PROVINCES: list[int] = env.list("ADDRESS_PROVINCES", cast=int, default=[])

# Reverse geocoding
# --------------------------------------------------------------------------

# Behind a settings entry rather than an import, so moving to a commercial
# provider or to a self-hosted Nominatim is a deployment change. The
# specification asks for the abstraction (9.4) and the public instance makes it
# necessary: its usage policy is not something to run a product on for long.
GEOCODING_PROVIDER = env("GEOCODING_PROVIDER", default="apps.address.geocoding.NominatimGeocoder")
GEOCODING_URL = env("GEOCODING_URL", default="https://nominatim.openstreetmap.org/reverse")

#: Nominatim's usage policy requires an identifying User-Agent with a way to
#: reach whoever is sending the traffic, and blocks requests without one. The
#: default names the repository; a deployment that means to keep using the
#: public instance should point this at an address someone reads.
GEOCODING_USER_AGENT = env(
    "GEOCODING_USER_AGENT",
    default="ShiftLush/1.0 (+https://github.com/selamet/shiftlush-api)",
)

#: Short on purpose. This runs inside a request the user is waiting on, with a
#: perfectly good fallback — choosing the address by hand — so a slow provider
#: should give up quickly rather than hold a worker.
GEOCODING_TIMEOUT_SECONDS = env.float("GEOCODING_TIMEOUT_SECONDS", default=5.0)

#: A month. Provincial and district boundaries change about once a year, and
#: the address dataset behind them is refreshed on the same cadence, so a long
#: window costs nothing in accuracy and is the main thing keeping traffic to
#: the provider within a policy that allows one request a second.
GEOCODING_CACHE_TTL_SECONDS = env.int("GEOCODING_CACHE_TTL_SECONDS", default=30 * 24 * 60 * 60)

#: Specification 9.4. Below this the answer is "no match" rather than a low
#: score: a wrong neighbourhood gets saved and never re-read, an empty one is a
#: dropdown the user was going to touch anyway.
GEOCODING_MATCH_THRESHOLD = env.float("GEOCODING_MATCH_THRESHOLD", default=0.4)

# Every model declares a UUIDv7 primary key explicitly. This is set anyway so a
# model that forgets fails loudly at `makemigrations` rather than silently
# getting a sequential integer that would then leak in URLs.
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --------------------------------------------------------------------------
# Authentication
# --------------------------------------------------------------------------

AUTH_USER_MODEL = "users.User"

# Argon2 first: the list order decides what new passwords are hashed with.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

# Read lazily by core.crypto; a missing key raises at first use rather than at
# import, so migrations and `manage.py` still work without it.
FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY", default="")

# F12: the assistant. Without a key it answers ASSISTANT_NOT_SET_UP; with one,
# each firm still has to turn it on. The limit is questions per firm per month.
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", default="")
ASSISTANT_MODEL = env("ASSISTANT_MODEL", default="claude-opus-5-5")
ASSISTANT_MONTHLY_QUESTIONS = env.int("ASSISTANT_MONTHLY_QUESTIONS", default=300)

# --------------------------------------------------------------------------
# Object storage
# --------------------------------------------------------------------------

# Configured per backend rather than once, which is the whole point of
# attachment.storage_backend: a signed URL is produced from the backend the row
# was written to, not from today's default. That is what lets the categories
# holding personal data move to a Turkey-resident provider later without a
# migration and without breaking every file already uploaded.
STORAGE_BACKENDS: dict[str, dict[str, str]] = {
    # MinIO locally. R2 has no local emulator, and writing to the real bucket
    # from a developer machine pollutes production data.
    "local": {
        "endpoint_url": env("S3_ENDPOINT_URL", default="http://localhost:9000"),
        "access_key_id": env("S3_ACCESS_KEY_ID", default="shiftlush"),
        "secret_access_key": env("S3_SECRET_ACCESS_KEY", default="shiftlush123"),
        "bucket": env("S3_BUCKET_NAME", default="shiftlush-dev"),
        # MinIO ignores the region; S3-compatible clients still require one.
        "region": "us-east-1",
    },
    "r2": {
        "endpoint_url": env("R2_ENDPOINT_URL", default=""),
        "access_key_id": env("R2_ACCESS_KEY_ID", default=""),
        "secret_access_key": env("R2_SECRET_ACCESS_KEY", default=""),
        "bucket": env("R2_BUCKET_NAME", default=""),
        # R2 wants the literal string "auto"; the jurisdiction is fixed on the
        # bucket at creation time and cannot be changed afterwards.
        "region": "auto",
    },
    # Reserved. Nothing is written here in phase 1 — the entry exists so the
    # move is a configuration change rather than a code change.
    "tr_provider": {
        "endpoint_url": env("TR_ENDPOINT_URL", default=""),
        "access_key_id": env("TR_ACCESS_KEY_ID", default=""),
        "secret_access_key": env("TR_SECRET_ACCESS_KEY", default=""),
        "bucket": env("TR_BUCKET_NAME", default=""),
        "region": env("TR_REGION", default="auto"),
    },
}

#: Where new uploads go. Existing rows keep their own backend.
DEFAULT_STORAGE_BACKEND = env("STORAGE_BACKEND", default="local")
# Whether the demo data draws signature images into the bucket. Off in tests,
# where asking an absent MinIO whether it is there costs two seconds a seed.
DEMO_SIGNATURE_IMAGES = env.bool("DEMO_SIGNATURE_IMAGES", default=True)

#: Per-category override, for moving one class of file without moving the rest.
#: Empty in phase 1; `{"signed_contract": "tr_provider"}` is the shape.
STORAGE_BACKEND_BY_CATEGORY: dict[str, str] = {}

# Short enough that a leaked URL is worthless within the hour, long enough that
# a 10 MB upload over a poor mobile connection still finishes.
UPLOAD_URL_TTL_SECONDS = 15 * 60
DOWNLOAD_URL_TTL_SECONDS = 5 * 60

#: Days a soft-deleted attachment keeps its bytes before the sweeper removes
#: them. The row itself stays forever — the audit trail refers to it.
ATTACHMENT_PURGE_AFTER_DAYS = 30

#: The floor. Six by product decision, against the specification's ten — see the
#: deviation note. It is low enough that the two validators below and the login
#: lockout carry more of the weight than the length does.
MIN_PASSWORD_LENGTH = 6

# Error reporting. Unset here on purpose: local development and the test suite
# report nothing, because a developer's mistakes are not production incidents
# and a test run that reported its own deliberate failures would bury the real
# ones. See core/observability.py for what is and is not sent.
SENTRY_DSN = env("SENTRY_DSN", default="")
SENTRY_ENVIRONMENT = env("SENTRY_ENVIRONMENT", default="development")
#: Stamped on every event so a regression can be traced to the deploy that
#: introduced it. The deploy script passes the commit.
SENTRY_RELEASE = env("SENTRY_RELEASE", default="")
#: Performance tracing off by default. It samples ordinary requests rather than
#: errors, so it costs quota continuously and answers a question nobody has
#: asked yet.
SENTRY_TRACES_SAMPLE_RATE = env.float("SENTRY_TRACES_SAMPLE_RATE", default=0.0)

AUTH_PASSWORD_VALIDATORS = [
    # Still no composition requirement — an upper/lower/digit/symbol rule pushes
    # people towards Parola1! and buys nothing.
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": MIN_PASSWORD_LENGTH},
    },
    # These two matter more at six characters than they did at ten: the
    # blocklist is what stops the handful of passwords most people would
    # actually choose at this length.
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
]

# --------------------------------------------------------------------------
# E-mail
# --------------------------------------------------------------------------

# Every e-mail this system sends carries a single-use link into the frontend, so
# the frontend's public address is part of the mail configuration rather than a
# CORS detail.
FRONTEND_URL = env("FRONTEND_URL", default="http://localhost:5173").rstrip("/")

# F7: "fake" swaps every firm's SMS provider for an in-memory outbox
# (apps.messaging.providers.outbox). Never set in production.
SMS_PROVIDER_OVERRIDE = env("SMS_PROVIDER_OVERRIDE", default="")
# F9: "fake" swaps every firm's e-invoice integrator for an in-memory one
# (apps.einvoice.providers.FakeIntegrator). Never set in production.
EINVOICE_PROVIDER_OVERRIDE = env("EINVOICE_PROVIDER_OVERRIDE", default="")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="ShiftLush <noreply@shiftlush.local>")

# --------------------------------------------------------------------------
# Internationalisation
# --------------------------------------------------------------------------

# The API never returns Turkish text. The two places that do — the e-mails and
# the QR label sheet — are templates, and in phase 1 they carry their Turkish
# directly rather than through a gettext catalogue. The deviations table says
# why; the short version is that one language does not pay for a compile step
# whose failure mode is a silently English e-mail.
#
# So `locale/` is empty and this path resolves to nothing. Both stay: the
# setting is where the catalogue goes on the day a second language arrives, and
# LANGUAGE_CODE still decides the locale Django itself formats under.
LANGUAGE_CODE = "tr"
LOCALE_PATHS = [BASE_DIR / "locale"]

# Timestamps are stored and served in UTC without exception. Localisation to
# Europe/Istanbul happens in the browser; the backend never produces local time.
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# --------------------------------------------------------------------------
# Static files
# --------------------------------------------------------------------------

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Hashed filenames and a manifest, so a stale browser cache cannot serve last
# release's stylesheet against this release's markup.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# --------------------------------------------------------------------------
# REST framework
# --------------------------------------------------------------------------

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        # simplejwt's class, plus a join onto the company — see core.authentication
        # for why several endpoints would otherwise run an extra query each.
        "core.authentication.CompanyAwareJWTAuthentication",
    ),
    # A view that forgets to declare permissions is closed, not open.
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_VERSIONING_CLASS": "rest_framework.versioning.URLPathVersioning",
    "DEFAULT_VERSION": "v1",
    # A version outside this list 404s rather than quietly falling back to v1.
    "ALLOWED_VERSIONS": ["v1"],
    "DEFAULT_FILTER_BACKENDS": (
        "core.filters.TenantFilterBackend",
        "core.filters.StableOrderingFilter",
    ),
    "DEFAULT_SCHEMA_CLASS": "core.spectacular.ReadShapeAutoSchema",
    # Money crosses the wire as a string so JavaScript's float arithmetic never
    # touches it.
    "COERCE_DECIMAL_TO_STRING": True,
    "EXCEPTION_HANDLER": "core.exceptions.exception_handler",
    # One throttle for the whole API, picking its scope from whether the caller
    # is authenticated — see core.throttling for why that is one class rather
    # than DRF's usual two. A view that declares its own `throttle_classes`
    # replaces this rather than adding to it, which is what keeps the geocoding
    # endpoint on its provider's budget and not on ours as well.
    "DEFAULT_THROTTLE_CLASSES": ("core.throttling.DefaultRateThrottle",),
    "DEFAULT_THROTTLE_RATES": {
        # Specification 8.13. The anonymous limit is per address and applies to
        # the endpoints that admit anonymous callers — login, refresh,
        # registration, password reset. It is deliberately low: those are where
        # credential stuffing goes, and no honest client needs a twenty-first
        # login attempt in the same minute. An office behind one NAT address
        # shares it, which is the trade the specification asks for; the
        # authenticated limit, fifteen times larger and counted per user rather
        # than per address, is what the same office actually spends its day on.
        "anon": env("ANON_RATE_LIMIT", default="20/min"),
        "user": env("USER_RATE_LIMIT", default="300/min"),
        # Scopes are for the endpoints that spend something we do not own —
        # today that is the one calling a third-party geocoder, whose usage
        # policy allows one request a second across the whole deployment.
        "geocode": env("GEOCODING_RATE_LIMIT", default="60/min"),
        # Keyed on the user, since the endpoint is authenticated. Changing a
        # password takes one request and a mistyped current password takes two
        # or three; ten an hour is generous for that and useless for a wordlist.
        # The login lockout does not reach here — it counts failures against a
        # sign-in, and this caller is already signed in.
        "password_change": env("PASSWORD_CHANGE_RATE_LIMIT", default="10/hour"),
        # The public fault report from the QR sticker (M4), the only write that
        # takes no token: per sticker and per address, both at once. See
        # apps.faults.throttling.
        "public_fault_token": env("PUBLIC_FAULT_TOKEN_RATE_LIMIT", default="5/hour"),
        "public_fault_address": env("PUBLIC_FAULT_ADDRESS_RATE_LIMIT", default="20/hour"),
        # F3: opening a shared document. Per address; a token is 32 random
        # characters, so this is about load, not guessing.
        "public_document": env("PUBLIC_DOCUMENT_RATE_LIMIT", default="60/hour"),
        # The customer portal (M6), per portal account. Lower than the staff
        # limit: a building manager reads a handful of screens, and an account
        # whose password leaked should not be able to page through the whole
        # customer's history at staff speed.
        "portal": env("PORTAL_RATE_LIMIT", default="120/min"),
    },
    "DEFAULT_PAGINATION_CLASS": "core.pagination.StandardPagination",
    "PAGE_SIZE": 25,
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "ShiftLush API",
    "VERSION": "v1",
    "SERVE_INCLUDE_SCHEMA": False,
    "SCHEMA_PATH_PREFIX": "/api/v[0-9]",
    # The contract is generated in English even though the application runs in
    # Turkish — see core.spectacular for why that is not a contradiction.
    "PREPROCESSING_HOOKS": ["core.spectacular.use_english"],
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
        # The error vocabulary cannot be inferred from the views, so it is
        # added here from the enum rather than maintained by hand.
        "core.spectacular.add_error_codes",
        "core.spectacular.optional_by_role",
        "core.spectacular.restore_language",
    ],
    "COMPONENT_SPLIT_REQUEST": True,
    # Two models can both call a field "role" or "type" and mean different
    # things. Left alone, the generator invents names like RoleE29Enum — which
    # then appear verbatim in the frontend's types and change whenever the hash
    # does. Naming them here keeps the generated client stable and readable.
    "ENUM_NAME_OVERRIDES": {
        "UserRole": "apps.users.models.Role.choices",
        "PartUnit": "apps.stock.models.PartUnit.choices",
        "DriveTypeEnum": "apps.elevators.models.DriveType.choices",
        "QuoteStatus": "apps.quotes.models.QuoteStatus.choices",
        "ImportKind": "apps.onboarding.importer.KINDS",
        "QuoteDecisionChannel": "apps.quotes.models.QuoteDecisionChannel.choices",
        "PaymentMethod": "apps.ledger.models.PaymentMethod.choices",
        "ContactRole": "apps.customers.models.ContactRole.choices",
        "CustomerType": "apps.customers.models.CustomerType.choices",
        "BuildingType": "apps.properties.models.BuildingType.choices",
        "NeighborhoodType": "apps.address.models.NeighborhoodType.choices",
        "ElevatorStatus": "apps.elevators.models.ElevatorStatus.choices",
        "ElevatorCategory": "apps.elevators.models.Category.choices",
        "ContractStatus": "apps.contracts.models.ContractStatus.choices",
        "AttachmentObjectType": "apps.attachments.models.ObjectType.choices",
        "AttachmentCategory": "apps.attachments.models.AttachmentCategory.choices",
        "ContractScope": "apps.contracts.models.Scope.choices",
        "MaintenanceVisitStatus": "apps.maintenance.models.VisitStatus.choices",
        "MaintenanceChecklistItem": "apps.maintenance.models.ChecklistItem.choices",
        "MaintenanceChecklistResult": "apps.maintenance.models.ChecklistResult.choices",
        "PlannedVisitStatus": "apps.maintenance.models.PlannedVisitStatus.choices",
        "FaultChannel": "apps.faults.models.FaultChannel.choices",
        "FaultPriority": "apps.faults.models.FaultPriority.choices",
        "FaultStatus": "apps.faults.models.FaultStatus.choices",
        "InspectionResultLabel": "apps.inspections.models.Label.choices",
        "InspectionKind": "apps.inspections.models.InspectionKind.choices",
        "NonConformityStatus": "apps.inspections.models.NonConformityStatus.choices",
        "InspectionDueType": "apps.inspections.api.v1.serializers.DueType.choices",
        "PortalAccountStatus": "apps.portal.models.PortalAccountStatus.choices",
        "EInvoiceKind": "apps.einvoice.models.EInvoiceKind.choices",
        "EInvoiceStatus": "apps.einvoice.models.EInvoiceStatus.choices",
        "SmsEvent": "apps.messaging.models.SmsEvent.choices",
        "AutomaticSmsEvent": "apps.messaging.api.v1.serializers.AUTOMATIC",
        "NoteKind": "apps.notes.models.NoteKind.choices",
        "NoteStatus": "apps.notes.models.NoteStatus.choices",
        "NoteSide": "apps.notes.models.NoteSide.choices",
        "ProjectKind": "apps.projects.models.ProjectKind.choices",
        "ProjectStage": "apps.projects.models.ProjectStage.choices",
        "ProjectStatus": "apps.projects.models.ProjectStatus.choices",
        "InvoiceStatus": "apps.billing.models.InvoiceStatus.choices",
        "InvoiceLineKind": "apps.billing.models.InvoiceLineKind.choices",
        "NotificationKind": "apps.notifications.models.NotificationKind.choices",
        "LedgerAccountKind": "apps.ledger.models.AccountKind.choices",
        "CashAccountKind": "apps.ledger.models.CashKind.choices",
        "CashAccountRole": "apps.ledger.models.CashAccountRole.choices",
        "TransferKind": "apps.ledger.models.TransferKind.choices",
        "DocumentKind": "apps.sharing.models.DocumentKind.choices",
        "LedgerDirection": "apps.ledger.models.Direction.choices",
        "CashDirection": "apps.ledger.models.CashDirection.choices",
        "MovementSource": "apps.ledger.models.MovementSource.choices",
    },
}

# --------------------------------------------------------------------------
# CORS
# --------------------------------------------------------------------------

CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
# The refresh token travels in an httpOnly cookie, so credentials must be
# allowed; the origin list is therefore never a wildcard.
CORS_ALLOW_CREDENTIALS = True

# `Idempotency-Key` is a custom header, so the browser asks permission for it in
# the preflight and refuses to send the request without it in this list. The
# default list does not include it, so every create from a browser failed as a
# CORS error — while the same call from a server-side client, which enforces no
# CORS at all, worked. Anything the client sends that is not a CORS-safelisted
# header has to be named here.
#
# `x-request-id` is deliberately NOT here, and that is a decision rather than an
# omission. RequestIDMiddleware honours an incoming id, so adding it would let
# the frontend name its own trace and carry one id across the browser and the
# API. The reason not to is what the id is for: it is the support handle, the
# thing a user reads off their screen so one lookup finds their request. A value
# the browser chooses can be the same on every request, which makes that lookup
# return everything, or it can be an id the sender saw somewhere else, which
# makes it return somebody else's. The hop that may set it is Caddy — trusted,
# named in DEPLOYMENT.md, and the same hop TRUSTED_PROXY_COUNT already trusts
# for the client address. If a client ever genuinely needs to originate a trace,
# this is a one-line change; the validation in RequestIDMiddleware is what makes
# it a safe one, and it is already in place.
CORS_ALLOW_HEADERS = (*default_headers, "idempotency-key")

# A browser hides every response header that is not CORS-safelisted unless the
# server names it here, so without this list the quota headers reach the network
# tab and not the application: `fetch` sees them as absent and a client cannot
# tell "no limit reported" from "no requests left". Retry-After is included for
# the same reason — a client that backs off for the interval the server named is
# the whole point of sending it.
#
# X-Request-ID is the same failure with a worse ending. RequestIDMiddleware puts
# it on every response and core.observability tags every Sentry event with it,
# but the frontend and the API are different origins, so the browser was hiding
# it and the only id the frontend could show a user came out of an error body.
# That covers the failures and leaves every successful response untagged —
# precisely the reports that are hardest to find afterwards, because "the list
# came back empty" leaves no exception to search for.
CORS_EXPOSE_HEADERS = [
    "RateLimit-Limit",
    "RateLimit-Remaining",
    "RateLimit-Reset",
    "Retry-After",
    "X-Request-ID",
]
