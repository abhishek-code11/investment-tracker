"""Django settings for the investment tracker.

Everything environment-specific comes from a .env file / real environment
variables. Nothing secret is ever committed - see .env.example.
"""

import os
import sys
from pathlib import Path

import dj_database_url
from django.db.backends.signals import connection_created
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise ImproperlyConfigured("Missing required environment variable: %s" % name)
    return value


def env_bool(name, default=False):
    return str(os.environ.get(name, default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


DEBUG = env_bool("DJANGO_DEBUG", False)

# A generated fallback is only tolerable while DEBUG is on; production must supply one.
SECRET_KEY = env("DJANGO_SECRET_KEY", required=not DEBUG)
if not SECRET_KEY:
    from django.core.management.utils import get_random_secret_key

    SECRET_KEY = get_random_secret_key()

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
# Render injects the service's own public hostname; the Netlify proxy forwards to it.
if env("RENDER_EXTERNAL_HOSTNAME"):
    ALLOWED_HOSTS.append(env("RENDER_EXTERNAL_HOSTNAME"))

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "corsheaders",
    "accounts",
    "investments",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

WSGI_APPLICATION = "config.wsgi.application"

# PostgreSQL in every real environment. DATABASE_URL keeps credentials out of
# the codebase; sqlite is only a convenience so the suite runs on a laptop
# without a local server.
DATABASES = {
    "default": dj_database_url.parse(
        env("DATABASE_URL", "postgres://postgres:postgres@localhost:5432/investment_tracker"),
        conn_max_age=600,
        conn_health_checks=True,
    )
}

# A relative sqlite path in DATABASE_URL is resolved by dj_database_url against the *current
# working directory*, so `dev.cmd` (which runs manage.py from the repo root) opened a different,
# empty file than `manage.py` run from backend/ - and every account silently vanished. Anchor it.
_db_name = DATABASES["default"].get("NAME") or ""
if "sqlite" in DATABASES["default"]["ENGINE"] and _db_name not in {"", ":memory:"}:
    DATABASES["default"]["NAME"] = str(BASE_DIR / _db_name)


_ANNOUNCED = set()


def _log_db_connection(sender, connection, **kwargs):
    if connection.alias in _ANNOUNCED:
        return
    _ANNOUNCED.add(connection.alias)
    settings_dict = connection.settings_dict
    target = settings_dict.get("NAME")
    host = settings_dict.get("HOST")
    if host:
        target = "%s@%s:%s/%s" % (
            settings_dict.get("USER") or "-",
            host,
            settings_dict.get("PORT") or "-",
            target,
        )
    print("Connection established successfully: %s (%s)" % (target, connection.vendor), flush=True)


connection_created.connect(_log_db_connection)

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-in"
TIME_ZONE = env("DJANGO_TIME_ZONE", "Asia/Kolkata")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["config.renderers.ApiJSONRenderer"],
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.ScopedRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {
        "login": env("THROTTLE_LOGIN", "10/min"),
        "write": env("THROTTLE_WRITE", "120/min"),
        # Live price lookups leave our network; keep the call rate polite.
        "prices": env("THROTTLE_PRICES", "20/min"),
    },
    "EXCEPTION_HANDLER": "config.exceptions.api_exception_handler",
    "COERCE_DECIMAL_TO_STRING": True,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

# Generated from the code at /api/schema/, browsable at /api/docs/ (sign in first:
# the docs are behind the same session auth as the API they describe).
SPECTACULAR_SETTINGS = {
    "TITLE": "Investment Tracker API",
    "DESCRIPTION": (
        "Session-cookie auth with CSRF (`X-CSRFToken`). Money is a decimal string. "
        'Errors share one envelope: `{"detail": str, "errors": {field: [msg]}}`.'
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": ["rest_framework.permissions.IsAuthenticated"],
}

# A test run is not a network. The suite makes hundreds of writes in a few
# seconds through one shared bucket, so whichever test ran after a thorough one
# would fail on a 429 that says nothing about the code under test.
if "test" in sys.argv:
    REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {
        scope: None for scope in REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    }

# The Refresh button refreshes the NSE/BSE security master in the background
# when it is more than a day old (investments.securities). Off for tests, which
# must never reach the exchanges.
SECURITIES_AUTO_REFRESH = env_bool("SECURITIES_AUTO_REFRESH", True) and "test" not in sys.argv

# --- Price feeds ---
# Python 3.13 verifies certificates against RFC 5280 strictly, and a corporate
# proxy that re-signs TLS usually omits the Authority Key Identifier it wants -
# so every quote fails with a verification error on an otherwise fine network.
# Turning this on drops that conformance check and nothing else: the chain, the
# hostname and the expiry are still verified. Leave it off unless price fetches
# actually fail that way; the error message says so when they do.
PRICE_TLS_RELAXED = env_bool("PRICE_TLS_RELAXED", False)


# --- Cross origin: the React dev server must be able to send the session cookie ---
CORS_ALLOWED_ORIGINS = env_list(
    "CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
)
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = env_list(
    "CSRF_TRUSTED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
)

# --- Security ---
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = int(env("SESSION_COOKIE_AGE", 60 * 60 * 12))
SESSION_EXPIRE_AT_BROWSER_CLOSE = env_bool("SESSION_EXPIRE_AT_BROWSER_CLOSE", False)
CSRF_COOKIE_HTTPONLY = False  # the SPA must read it to echo it back in X-CSRFToken
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
    SECURE_HSTS_SECONDS = int(env("SECURE_HSTS_SECONDS", 60 * 60 * 24 * 365))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# --- Commodity reference price (gold, silver: per gram) -------------------
# International spot is the world price of the metal; it is not what it costs
# in India. Importing it attracts customs duty and selling it attracts GST, so
# the local price sits roughly 9% above spot before any jeweller's making
# charge. These are the 2024-25 statutory rates, which happen to be the same
# for gold and silver - they move with each Finance Act, which is why they are
# knobs and not constants. Set them in .env.
COMMODITY_IMPORT_DUTY_PCT = env("COMMODITY_IMPORT_DUTY_PCT", "6")  # 5% BCD + 1% AIDC
COMMODITY_GST_PCT = env("COMMODITY_GST_PCT", "3")
# Headroom for the premium the domestic market actually trades at over landed
# cost. Left at zero: turn it up if the figures read low against IBJA.
COMMODITY_LOCAL_PREMIUM_PCT = env("COMMODITY_LOCAL_PREMIUM_PCT", "0")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("DJANGO_LOG_LEVEL", "INFO")},
}
