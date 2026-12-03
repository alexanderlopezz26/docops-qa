from config.deployment import is_loopback_host

from django.conf import settings
from django.core.checks import Error, Tags, register


@register(Tags.security, deploy=True)
def shared_server_security_check(app_configs, **kwargs):
    if getattr(settings, "DOCOPS_DEPLOYMENT_MODE", "local") != "server":
        return []

    errors = []
    if settings.DEBUG:
        errors.append(Error("DEBUG must be False in shared-server mode.", id="docops.E001"))
    if len(settings.SECRET_KEY) < 50:
        errors.append(Error("Server mode requires a unique secret key of at least 50 characters.", id="docops.E002"))
    if "*" in settings.ALLOWED_HOSTS:
        errors.append(Error("Wildcard ALLOWED_HOSTS is not permitted.", id="docops.E003"))
    if not settings.CSRF_TRUSTED_ORIGINS or any(not origin.startswith("https://") for origin in settings.CSRF_TRUSTED_ORIGINS):
        errors.append(Error("Shared-server CSRF origins must be explicit HTTPS origins.", id="docops.E004"))
    if not settings.SESSION_COOKIE_SECURE or not settings.CSRF_COOKIE_SECURE:
        errors.append(Error("Session and CSRF cookies must be Secure in shared-server mode.", id="docops.E005"))
    if not settings.SESSION_COOKIE_HTTPONLY or not settings.CSRF_COOKIE_HTTPONLY:
        errors.append(Error("Session and CSRF cookies must be HttpOnly in shared-server mode.", id="docops.E011"))
    if settings.SESSION_COOKIE_SAMESITE not in {"Lax", "Strict"} or settings.CSRF_COOKIE_SAMESITE not in {"Lax", "Strict"}:
        errors.append(Error("Session and CSRF cookies must use a restrictive SameSite policy.", id="docops.E012"))
    if not settings.SECURE_CONTENT_TYPE_NOSNIFF or settings.X_FRAME_OPTIONS != "DENY":
        errors.append(Error("Content-type sniffing and framing must be disabled.", id="docops.E013"))
    if settings.SECURE_REFERRER_POLICY not in {"same-origin", "strict-origin", "no-referrer"}:
        errors.append(Error("A restrictive referrer policy is required.", id="docops.E014"))
    if not settings.SECURE_SSL_REDIRECT or settings.SECURE_HSTS_SECONDS < 15_552_000:
        errors.append(Error("HTTPS redirect and at least six months of HSTS are required.", id="docops.E006"))
    if settings.SECURE_PROXY_SSL_HEADER != ("HTTP_X_FORWARDED_PROTO", "https"):
        errors.append(Error("Only the explicitly configured HTTPS reverse proxy may set the trusted forwarded-protocol header.", id="docops.E007"))
    if settings.USE_X_FORWARDED_HOST:
        errors.append(Error("USE_X_FORWARDED_HOST must remain disabled.", id="docops.E008"))
    if settings.DATABASES["default"]["USER"].lower() in {
        "postgres", "docops_local_admin", "docops_migrator", "docops_owner", "docops_admin",
    }:
        errors.append(Error("Django must use a restricted runtime PostgreSQL role.", id="docops.E009"))
    db_options = settings.DATABASES["default"].get("OPTIONS", {})
    db_host = settings.DATABASES["default"].get("HOST", "") or ""
    if not is_loopback_host(db_host) and (
        db_options.get("sslmode") != "verify-full" or not db_options.get("sslrootcert")
    ):
        errors.append(Error("Remote PostgreSQL connections must validate the server certificate.", id="docops.E010"))
    return errors
