import os
from pathlib import Path

from config.deployment import deployment_config

BASE_DIR = Path(__file__).resolve().parent.parent
DEPLOYMENT = deployment_config()
DOCOPS_DEPLOYMENT_MODE = DEPLOYMENT["mode"]
SECRET_KEY = DEPLOYMENT["secret_key"]
DEBUG = DEPLOYMENT["debug"]
ALLOWED_HOSTS = DEPLOYMENT["allowed_hosts"]
CSRF_TRUSTED_ORIGINS = DEPLOYMENT["csrf_trusted_origins"]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "documents.apps.DocumentsConfig",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "documents.middleware.DatabaseUnavailableGuard",
    "documents.middleware.CloudflareAccessGuard",
    "documents.middleware.RemotePinGuard",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "documents.middleware.UploadLimit",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "documents.middleware.UserLanguage",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.contrib.auth.context_processors.auth",
        "django.template.context_processors.i18n",
        "django.template.context_processors.request",
        "documents.context_processors.workspace_badges",
    ]},
}]
_DB_DEFAULT = dict(DEPLOYMENT["database"])
if _DB_DEFAULT.get("ENGINE") == "django.db.backends.postgresql":
    _DB_DEFAULT.setdefault("CONN_MAX_AGE", 60)
    _DB_DEFAULT.setdefault("CONN_HEALTH_CHECKS", True)
DATABASES = {"default": _DB_DEFAULT}
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "docops-preview-cache",
        "OPTIONS": {"MAX_ENTRIES": 512},
    }
}
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "queue"
LOGOUT_REDIRECT_URL = "login"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{validator}"}
    for validator in ("UserAttributeSimilarityValidator", "MinimumLengthValidator",
                      "CommonPasswordValidator", "NumericPasswordValidator")
]
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
DATA_UPLOAD_MAX_MEMORY_SIZE = 256 * 1024
DATA_UPLOAD_MAX_NUMBER_FILES = 50
DATA_UPLOAD_MAX_NUMBER_FIELDS = 400
FILE_UPLOAD_MAX_MEMORY_SIZE = 0
SECURE_CSP = {
    "default-src": ["'self'"],
    "script-src": ["'self'"],
    "object-src": ["'none'"],
    "base-uri": ["'none'"],
    "frame-ancestors": ["'none'"],
    "form-action": ["'self'"],
}

LANGUAGES = [("en", "English"), ("es", "Español")]
USE_I18N = True
LOCALE_PATHS = [BASE_DIR / "locale"]
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_AGE = 28800


# Shared-server defaults are deliberately strict. The reverse proxy must be the
# only network path to Django when trusted forwarded headers are enabled.
_HTTPS_ONLY_FLAG = os.environ.get("DOCOPS_HTTPS_ONLY") == "1"
DOCOPS_HTTPS_ONLY = _HTTPS_ONLY_FLAG or DOCOPS_DEPLOYMENT_MODE == "server"
DOCOPS_DEMO_MODE = os.environ.get("DOCOPS_DEMO_MODE") == "1"
USE_X_FORWARDED_HOST = False
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https") if (DEPLOYMENT["trusted_proxy"] or _HTTPS_ONLY_FLAG) else None
)
SECURE_SSL_REDIRECT = DOCOPS_HTTPS_ONLY
SESSION_COOKIE_SECURE = DOCOPS_HTTPS_ONLY
CSRF_COOKIE_SECURE = DOCOPS_HTTPS_ONLY
SECURE_HSTS_SECONDS = 31_536_000 if _HTTPS_ONLY_FLAG else (15_552_000 if DOCOPS_DEPLOYMENT_MODE == "server" else 0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = DEPLOYMENT["hsts_include_subdomains"] or _HTTPS_ONLY_FLAG
SECURE_HSTS_PRELOAD = _HTTPS_ONLY_FLAG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin" if _HTTPS_ONLY_FLAG else "same-origin"
X_FRAME_OPTIONS = "DENY"
