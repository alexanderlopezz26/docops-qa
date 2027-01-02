import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
from collections import deque
from threading import Lock
from time import monotonic, time as unix_time

from django.conf import settings
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _

from config.runtime_paths import get_data_dir

from .domain import PDF_LIMIT


def _read_local_ui_preferences() -> tuple[str, str, bool]:
    """Read local language/theme preferences shared with the Windows tray launcher without touching PostgreSQL."""
    try:
        path = get_data_dir() / "config" / "ui-preferences.json"
        if not path.is_file():
            return "en", "system", False
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return "en", "system", False
        lang = str(data.get("language") or "en").strip().lower()
        theme = str(data.get("theme") or "system").strip().lower()
        return (lang if lang in {"en", "es"} else "en"), (theme if theme in {"system", "light", "dark"} else "system"), True
    except (OSError, ValueError, TypeError):
        return "en", "system", False

logger = logging.getLogger(__name__)

_REMOTE_PIN_LOCK = Lock()
_REMOTE_PIN_STATE = {
    "host": "",
    "pin": "",
    "secret": "",
    "attempts": {},
}
_PIN_COOKIE_NAME = "docops_remote_pin"
_PIN_MAX_ATTEMPTS = 5
_PIN_WINDOW_SECONDS = 300


def configure_remote_pin(*, enabled: bool, host: str = "", pin: str = "") -> None:
    """Dynamically activate or revoke the per-session Quick Tunnel PIN without restarting Waitress."""
    with _REMOTE_PIN_LOCK:
        if not enabled or not host:
            _REMOTE_PIN_STATE["host"] = ""
            _REMOTE_PIN_STATE["pin"] = ""
            _REMOTE_PIN_STATE["secret"] = ""
            _REMOTE_PIN_STATE["attempts"] = {}
            return
        _REMOTE_PIN_STATE["host"] = host.strip().lower()
        _REMOTE_PIN_STATE["pin"] = pin.strip()
        _REMOTE_PIN_STATE["secret"] = secrets.token_hex(32)
        _REMOTE_PIN_STATE["attempts"] = {}


def _expected_pin_cookie(host: str, secret: str) -> str:
    return hmac.new(secret.encode("ascii"), host.encode("utf-8"), hashlib.sha256).hexdigest()


class RemotePinGuard:
    """Protect Cloudflare Quick Tunnel remote requests with a per-session random 6-digit PIN."""

    LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "testserver"}
    EXEMPT_PREFIXES = ("/healthz", "/static/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with _REMOTE_PIN_LOCK:
            active_host = _REMOTE_PIN_STATE["host"]
            active_pin = _REMOTE_PIN_STATE["pin"]
            active_secret = _REMOTE_PIN_STATE["secret"]

        if not active_host or not active_pin or not active_secret:
            return self.get_response(request)

        raw_host = request.get_host().split(":")[0].lower()
        if raw_host in self.LOCAL_HOSTS or raw_host != active_host:
            return self.get_response(request)

        if request.path.startswith(self.EXEMPT_PREFIXES):
            return self.get_response(request)

        forwarded_proto = (request.META.get("HTTP_X_FORWARDED_PROTO") or "").strip().lower()
        if not (request.is_secure() or forwarded_proto == "https"):
            logger.warning("Blocked non-HTTPS remote request on Quick Tunnel host.")
            return HttpResponse(_("HTTPS is required for remote access."), status=403)

        expected = _expected_pin_cookie(active_host, active_secret)
        provided_cookie = (request.COOKIES.get(_PIN_COOKIE_NAME) or "").strip()
        if provided_cookie and hmac.compare_digest(provided_cookie, expected):
            return self.get_response(request)

        client_key = (
            request.META.get("HTTP_CF_CONNECTING_IP")
            or request.META.get("REMOTE_ADDR")
            or "remote"
        ).strip()

        if request.method == "POST":
            origin = (request.META.get("HTTP_ORIGIN") or "").strip().lower()
            referer = (request.META.get("HTTP_REFERER") or "").strip().lower()
            expected_origin = f"https://{active_host}"
            if (origin and origin != expected_origin) or (not origin and referer and not referer.startswith(expected_origin + "/")):
                return HttpResponse(_("Invalid request origin."), status=403)
            now = monotonic()
            with _REMOTE_PIN_LOCK:
                attempts_map = _REMOTE_PIN_STATE["attempts"]
                if len(attempts_map) >= 1024:
                    stale = [k for k, v in attempts_map.items() if not v or now - v[-1] > _PIN_WINDOW_SECONDS]
                    for k in stale:
                        attempts_map.pop(k, None)
                    while len(attempts_map) >= 1024:
                        attempts_map.pop(next(iter(attempts_map)))
                bucket = attempts_map.setdefault(client_key, deque())
                while bucket and now - bucket[0] > _PIN_WINDOW_SECONDS:
                    bucket.popleft()
                if len(bucket) >= _PIN_MAX_ATTEMPTS:
                    return render(
                        request,
                        "registration/remote_pin.html",
                        {
                            "error": _("Too many incorrect PIN attempts. Wait 5 minutes and try again."),
                            "request_path": request.get_full_path(),
                        },
                        status=429,
                    )
                submitted = (request.POST.get("pin") or "").strip()
                if hmac.compare_digest(submitted, active_pin):
                    bucket.clear()
                    target = request.get_full_path() or "/"
                    if not url_has_allowed_host_and_scheme(target, allowed_hosts={active_host}, require_https=request.is_secure()):
                        target = "/"
                    resp = HttpResponseRedirect(target)
                    resp.set_cookie(
                        _PIN_COOKIE_NAME,
                        expected,
                        httponly=True,
                        secure=request.is_secure() or getattr(settings, "DOCOPS_HTTPS_ONLY", False),
                        samesite="Strict",
                        max_age=28800,
                    )
                    return resp
                bucket.append(now)
            return render(
                request,
                "registration/remote_pin.html",
                {"error": _("Invalid PIN. Check the 6-digit code in the DocOps launcher."), "request_path": request.get_full_path()},
                status=401,
            )

        return render(
            request,
            "registration/remote_pin.html",
            {"error": "", "request_path": request.get_full_path()},
            status=200,
        )


class DatabaseUnavailableGuard:
    """Return a clean 503 status page (or JSON on /api/) instead of a raw 500 when PostgreSQL is unreachable."""

    def __init__(self, get_response):
        self.get_response = get_response

    def _render_503(self, request):
        from django.http import JsonResponse
        from django.shortcuts import render
        from django.utils import translation

        logger.warning("Database connection error while serving %s", request.path)
        local_lang, local_theme, _ = _read_local_ui_preferences()
        request.DOCOPS_THEME = local_theme
        with translation.override(local_lang):
            request.LANGUAGE_CODE = local_lang
            if request.path.startswith("/api/") or request.path.startswith("/healthz"):
                return JsonResponse({"error": "database_unavailable"}, status=503)
            return render(request, "documents/database_unavailable.html", status=503)

    def __call__(self, request):
        from django.db import InterfaceError, OperationalError

        try:
            response = self.get_response(request)
            response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            response.setdefault("Cross-Origin-Opener-Policy", "same-origin")
            return response
        except (OperationalError, InterfaceError):
            return self._render_503(request)

    def process_exception(self, request, exception):
        from django.db import InterfaceError, OperationalError

        if isinstance(exception, (OperationalError, InterfaceError)):
            return self._render_503(request)
        return None


class CloudflareAccessGuard:
    """Enforce Cloudflare Access identity headers on remote tunnel requests when enabled."""

    LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "testserver"}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if os.environ.get("DOCOPS_REMOTE_ENABLED") != "1":
            return self.get_response(request)
        if os.environ.get("DOCOPS_CF_ACCESS_REQUIRED") != "1":
            return self.get_response(request)

        raw_host = request.get_host().split(":")[0].lower()
        if raw_host in self.LOCAL_HOSTS:
            return self.get_response(request)

        # Remote requests must arrive over HTTPS from the local cloudflared tunnel
        # and carry Cloudflare Access headers.
        if not request.is_secure():
            logger.warning("Blocked non-HTTPS remote request on Cloudflare tunnel host.")
            return HttpResponse("HTTPS is required for remote access.", status=403)

        jwt_token = (request.META.get("HTTP_CF_ACCESS_JWT_ASSERTION") or "").strip()
        email = (request.META.get("HTTP_CF_ACCESS_AUTHENTICATED_USER_EMAIL") or "").strip()
        if not jwt_token or not email:
            logger.warning("Blocked remote request missing Cloudflare Access assertion.")
            return HttpResponse("Cloudflare Access authentication is required.", status=403)

        expected_aud = (os.environ.get("DOCOPS_CF_ACCESS_AUD") or "").strip()
        expected_team = (os.environ.get("DOCOPS_CF_ACCESS_TEAM_DOMAIN") or "").strip().rstrip("/")
        if expected_aud or expected_team:
            if not self._claims_match(jwt_token, expected_aud, expected_team):
                logger.warning("Blocked remote request with mismatched Cloudflare Access claims.")
                return HttpResponse("Cloudflare Access policy mismatch.", status=403)

        return self.get_response(request)

    @staticmethod
    def _claims_match(jwt_token: str, expected_aud: str, expected_team: str) -> bool:
        parts = jwt_token.split(".")
        if len(parts) != 3:
            return False
        try:
            padded = parts[1] + "=" * (-len(parts[1]) % 4)
            claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return False
        if not isinstance(claims, dict):
            return False
        if expected_aud:
            aud = claims.get("aud")
            if isinstance(aud, list):
                if expected_aud not in aud:
                    return False
            elif aud != expected_aud:
                return False
        if expected_team:
            issuer = str(claims.get("iss") or "").rstrip("/")
            if issuer != expected_team:
                return False
        now_ts = unix_time()
        exp = claims.get("exp")
        if exp is not None:
            try:
                if float(exp) <= now_ts:
                    return False
            except (TypeError, ValueError):
                return False
        nbf = claims.get("nbf")
        if nbf is not None:
            try:
                if float(nbf) > now_ts + 60:
                    return False
            except (TypeError, ValueError):
                return False
        return True


class UploadLimit:
    BATCH_PATHS = ("/documents/batch/", "/api/v1/documents/batch/")
    BATCH_LIMIT = 100 * 1024 * 1024

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST":
            try:
                length = int(request.META.get("CONTENT_LENGTH") or "0")
            except ValueError:
                return HttpResponse("Invalid Content-Length.", status=400)
            limit = self.BATCH_LIMIT if request.path in self.BATCH_PATHS else PDF_LIMIT + 64 * 1024
            if length < 0 or length > limit:
                logger.warning("Rejected request exceeding DocOps body limit")
                return HttpResponse("Request exceeds the upload limit.", status=413)
        return self.get_response(request)

class UserLanguage:
    """Apply a user's saved interface language and theme for one request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.db import DatabaseError
        from django.utils import translation

        from .models import UserPreference

        local_lang, local_theme, _ = _read_local_ui_preferences()
        language = request.session.get("docops_language") or local_lang
        theme = request.session.get("docops_theme") or local_theme
        if getattr(request, "user", None) is not None and request.user.is_authenticated:
            try:
                saved = UserPreference.objects.filter(user=request.user).values("language", "theme").first()
            except DatabaseError:
                saved = None
            if saved:
                if saved.get("language"):
                    language = saved["language"]
                if saved.get("theme"):
                    theme = saved["theme"]
        if language not in {"en", "es"}:
            language = "en"
        if theme not in {"system", "light", "dark"}:
            theme = "system"
        request.DOCOPS_THEME = theme
        with translation.override(language):
            request.LANGUAGE_CODE = language
            return self.get_response(request)
