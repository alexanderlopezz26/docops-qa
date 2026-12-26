import base64
import json
import os
import subprocess
import sys
import time

import pytest

from config.deployment import deployment_config
from documents import middleware, views

pytestmark = pytest.mark.django_db


def _make_jwt(claims: dict) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"RS256"}').decode("ascii").rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps(claims).encode("utf-8")).decode("ascii").rstrip("=")
    return f"{hdr}.{body}.sig"


def test_cloudflare_access_rejects_expired_and_future_jwt():
    now = int(time.time())
    expired = _make_jwt({"aud": "aud-1", "iss": "https://team.cloudflareaccess.com", "exp": now - 60})
    future = _make_jwt({"aud": "aud-1", "iss": "https://team.cloudflareaccess.com", "nbf": now + 600})
    valid = _make_jwt({"aud": "aud-1", "iss": "https://team.cloudflareaccess.com", "exp": now + 300, "nbf": now - 10})

    assert not middleware.CloudflareAccessGuard._claims_match(expired, "aud-1", "https://team.cloudflareaccess.com")
    assert not middleware.CloudflareAccessGuard._claims_match(future, "aud-1", "https://team.cloudflareaccess.com")
    assert middleware.CloudflareAccessGuard._claims_match(valid, "aud-1", "https://team.cloudflareaccess.com")


def test_sign_in_enforces_rate_limit(client, django_user_model):
    views._LOGIN_ATTEMPTS.clear()
    django_user_model.objects.create_user(username="rl_user", password="StrongPassword!2026")
    for _ in range(views._LOGIN_MAX_ATTEMPTS):
        resp = client.post("/login/", {"username": "rl_user", "password": "wrong-password"})
        assert resp.status_code == 200
    blocked = client.post("/login/", {"username": "rl_user", "password": "wrong-password"})
    assert blocked.status_code == 429
    views._LOGIN_ATTEMPTS.clear()


def test_docops_https_only_enables_strict_transport_settings():
    env = os.environ.copy()
    env.update(
        {
            "DOCOPS_HTTPS_ONLY": "1",
            "DOCOPS_DEPLOYMENT_MODE": "local",
            "DJANGO_SETTINGS_MODULE": "config.settings",
        }
    )
    code = (
        "from django.conf import settings; "
        "assert settings.DOCOPS_HTTPS_ONLY is True; "
        "assert settings.SECURE_SSL_REDIRECT is True; "
        "assert settings.SESSION_COOKIE_SECURE is True; "
        "assert settings.CSRF_COOKIE_SECURE is True; "
        "assert settings.SECURE_HSTS_SECONDS == 31536000; "
        "assert settings.SECURE_HSTS_INCLUDE_SUBDOMAINS is True; "
        "assert settings.SECURE_HSTS_PRELOAD is True; "
        "assert settings.SECURE_PROXY_SSL_HEADER == ('HTTP_X_FORWARDED_PROTO', 'https')"
    )
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_deployment_config_parses_database_url():
    cfg = deployment_config(
        {
            "DOCOPS_DEPLOYMENT_MODE": "local",
            "DOCOPS_ALLOW_EXTERNAL_DB": "1",
            "DATABASE_URL": "postgresql://appuser:s3cr3t@db.neon.tech:5432/docops?sslmode=require",
        }
    )
    assert cfg["database"]["HOST"] == "db.neon.tech"
    assert cfg["database"]["NAME"] == "docops"
    assert cfg["database"]["USER"] == "appuser"
    assert cfg["database"]["OPTIONS"]["sslmode"] == "require"


def test_security_headers_include_permissions_policy_and_coop(client):
    resp = client.get("/healthz")
    assert resp["Permissions-Policy"] == "camera=(), microphone=(), geolocation=()"
    assert resp["Cross-Origin-Opener-Policy"] == "same-origin"


def test_load_sample_creates_and_extracts_realistic_pdf(client, django_user_model):
    user = django_user_model.objects.create_user(username="sample_op", password="StrongPassword!2026")
    client.force_login(user)
    resp = client.post("/samples/load/", {"sample": "po_en"})
    assert resp.status_code == 302
    assert resp["Location"].startswith("/documents/")
    detail = client.get(resp["Location"])
    assert detail.status_code == 200
    assert b"PO-2026-4812" in detail.content


def test_load_sample_enforces_upload_rate_limit(client, django_user_model):
    views._UPLOAD_ATTEMPTS.clear()
    user = django_user_model.objects.create_user(username="rl_up_user", password="StrongPassword!2026")
    client.force_login(user)
    key = f"u:{user.pk}"
    for _ in range(views._UPLOAD_MAX_ATTEMPTS):
        assert views._consume_upload_quota(key) is True
    blocked = client.post("/samples/load/", {"sample": "service_invoice_eu"})
    assert blocked.status_code == 429
    views._UPLOAD_ATTEMPTS.clear()


def test_demo_sign_in_respects_demo_mode_flag(client, settings):
    settings.DOCOPS_DEMO_MODE = False
    denied = client.post("/demo-login/")
    assert denied.status_code == 403

    settings.DOCOPS_DEMO_MODE = True
    allowed = client.post("/demo-login/")
    assert allowed.status_code == 302
    assert allowed["Location"] == "/"
