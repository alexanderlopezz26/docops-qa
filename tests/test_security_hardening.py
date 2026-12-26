import base64
import json
import time

import pytest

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
