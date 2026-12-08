import os
import secrets
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured


BASE_DIR = Path(__file__).resolve().parent.parent


def _environment_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ImproperlyConfigured(f"{name} must be a boolean value.")


def _environment_list(name: str, default: str = "") -> list[str]:
    return [
        value.strip()
        for value in os.environ.get(name, default).split(",")
        if value.strip()
    ]


website_hostname = os.environ.get("WEBSITE_HOSTNAME", "").strip()
vercel_hostnames = [
    os.environ.get(name, "").strip()
    for name in ("VERCEL_URL", "VERCEL_PROJECT_PRODUCTION_URL")
    if os.environ.get(name, "").strip()
]
DEBUG = _environment_bool(
    "DJANGO_DEBUG", not bool(website_hostname or vercel_hostnames)
)
VERCEL_RUNTIME = _environment_bool("VERCEL", False)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "").strip()
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = secrets.token_urlsafe(32)
    else:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY must be configured when DJANGO_DEBUG is disabled."
        )

ALLOWED_HOSTS = _environment_list(
    "DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost" if DEBUG else ""
)
for platform_hostname in [website_hostname, *vercel_hostnames]:
    if platform_hostname and platform_hostname not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(platform_hostname)
if not DEBUG and not ALLOWED_HOSTS:
    raise ImproperlyConfigured(
        "Set DJANGO_ALLOWED_HOSTS or deploy with App Service's WEBSITE_HOSTNAME "
        "or Vercel's VERCEL_URL."
    )

CSRF_TRUSTED_ORIGINS = _environment_list("DJANGO_CSRF_TRUSTED_ORIGINS")
for origin in CSRF_TRUSTED_ORIGINS:
    parsed_origin = urlsplit(origin)
    allowed_schemes = {"https"} if not DEBUG else {"http", "https"}
    if (
        parsed_origin.scheme not in allowed_schemes
        or not parsed_origin.netloc
        or parsed_origin.path not in {"", "/"}
        or parsed_origin.query
        or parsed_origin.fragment
        or parsed_origin.username
        or parsed_origin.password
    ):
        raise ImproperlyConfigured(
            "DJANGO_CSRF_TRUSTED_ORIGINS must contain comma-separated origins "
            "using HTTPS in production."
        )

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "converter_app",
]

MIDDLEWARE = ["django.middleware.security.SecurityMiddleware"]
if not DEBUG:
    MIDDLEWARE.append("whitenoise.middleware.WhiteNoiseMiddleware")
MIDDLEWARE.extend(
    [
        "django.middleware.common.CommonMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.middleware.clickjacking.XFrameOptionsMiddleware",
    ]
)

ROOT_URLCONF = "converter.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "frontend" / "dist"],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": []},
    },
]

WSGI_APPLICATION = "converter.wsgi.application"
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "frontend" / "dist"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True
SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = 31_536_000 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SAMESITE = "Lax"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUDIT_BLOB_URL = os.environ.get("AUDIT_BLOB_URL", "")
AUDIT_LOG_PATH = (
    Path(tempfile.gettempdir()) / "pixshift" / "conversion_log.csv"
    if VERCEL_RUNTIME and not AUDIT_BLOB_URL
    else BASE_DIR / "data" / "conversion_log.csv"
)
AZURE_CLIENT_ID = os.environ.get("AZURE_CLIENT_ID", "").strip() or None
MAX_BATCH_FILES = 50
MAX_IMAGE_SIZE_BYTES = (
    4 * 1024 * 1024 if VERCEL_RUNTIME else 100 * 1024 * 1024
)
MAX_BATCH_SIZE_BYTES = (
    4 * 1024 * 1024 if VERCEL_RUNTIME else 500 * 1024 * 1024
)
MAX_CONVERSIONS_PER_MINUTE = 12
DATA_UPLOAD_MAX_NUMBER_FILES = MAX_BATCH_FILES
DATA_UPLOAD_MAX_MEMORY_SIZE = MAX_BATCH_SIZE_BYTES + (
    256 * 1024 if VERCEL_RUNTIME else 20 * 1024 * 1024
)
