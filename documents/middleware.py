import base64
import json
import logging
import os

from django.http import HttpResponse

from .domain import PDF_LIMIT

logger = logging.getLogger(__name__)


class DatabaseUnavailableGuard:
    """Return a clean 503 status page (or JSON on /api/) instead of a raw 500 when PostgreSQL is unreachable."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.db import InterfaceError, OperationalError
        from django.http import JsonResponse
        from django.shortcuts import render

        try:
            return self.get_response(request)
        except (OperationalError, InterfaceError):
            logger.warning("Database connection error while serving %s", request.path)
            if request.path.startswith("/api/") or request.path.startswith("/healthz"):
                return JsonResponse({"error": "database_unavailable"}, status=503)
            return render(request, "documents/database_unavailable.html", status=503)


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
        return True


class UploadLimit:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST":
            try:
                length = int(request.META.get("CONTENT_LENGTH") or "0")
            except ValueError:
                return HttpResponse("Invalid Content-Length.", status=400)
            if length < 0 or length > PDF_LIMIT + 64 * 1024:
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

        language = request.session.get("docops_language", "en")
        theme = request.session.get("docops_theme", "system")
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
