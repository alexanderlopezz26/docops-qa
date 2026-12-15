import base64
import json
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory
from django.urls import reverse

import docops_server
from config.cloudflare_tunnel import (
    build_tunnel_launch,
    clear_tunnel_config,
    load_tunnel_config,
    save_tunnel_config,
)
from config import db_profiles
from config.db_profiles import (
    delete_profile,
    detect_local_postgres,
    get_active_profile,
    list_profiles,
    load_or_create_local_secret_key,
    save_profile,
    set_active_profile,
)
from config.deployment import deployment_config
from documents.middleware import CloudflareAccessGuard
from documents.models import UserPreference

PASSWORD = "Lemon-Quasar-74!Harbor"


@pytest.mark.django_db
def test_theme_preference_persists_and_rejects_invalid_values(client, django_user_model):
    user = django_user_model.objects.create_user(username="theme-user", password=PASSWORD)
    client.force_login(user)

    resp = client.post(reverse("set-theme"), {"theme": "dark", "next": reverse("queue")})
    assert resp.status_code == 302
    pref = UserPreference.objects.get(user=user)
    assert pref.theme == UserPreference.Theme.DARK

    queue = client.get(reverse("queue"))
    assert queue.status_code == 200
    assert b'data-theme="dark"' in queue.content

    bad = client.post(reverse("set-theme"), {"theme": "neon"})
    assert bad.status_code == 400
    pref.refresh_from_db()
    assert pref.theme == UserPreference.Theme.DARK


@pytest.mark.django_db
def test_rendered_pages_omit_centered_dot_metadata_separators(client, django_user_model):
    user = django_user_model.objects.create_user(username="ui-clean-user", password=PASSWORD)
    client.force_login(user)

    for url_name in ("queue", "template-list", "database-settings", "assigned-reviews", "export-orders"):
        response = client.get(reverse(url_name))
        assert response.status_code == 200
        body = response.content.decode("utf-8").split("<body", 1)[1]
        assert "·" not in body, f"Unexpected centered dot separator in {url_name}"


@pytest.mark.django_db
def test_healthz_endpoint_reports_database_status(client, monkeypatch):
    ok = client.get(reverse("healthz"))
    assert ok.status_code == 200
    assert ok.json() == {"status": "ok", "database": True}

    def broken_cursor():
        raise RuntimeError("db down")

    from django.db import connection

    monkeypatch.setattr(connection, "cursor", broken_cursor)
    degraded = client.get(reverse("healthz"))
    assert degraded.status_code == 503
    assert degraded.json() == {"status": "degraded", "database": False}


def test_db_profiles_crud_hides_passwords_and_quarantines_corrupt_ciphertext(tmp_path):
    store = tmp_path / "config" / "postgres-profiles.dpapi"

    saved = save_profile({
        "name": "Local PG",
        "host": "127.0.0.1",
        "port": "5432",
        "dbname": "docops_qa",
        "user": "docops_qa",
        "password": "super-secret-password",
        "sslmode": "prefer",
    }, path=store)
    assert "password" not in saved
    assert saved["scope"] == "local"

    active_id, profiles = list_profiles(store)
    assert active_id == saved["id"]
    assert len(profiles) == 1
    assert "password" not in profiles[0]

    active = get_active_profile(store)
    assert active is not None
    assert active["password"] == "super-secret-password"

    second = save_profile({
        "name": "Private LAN PG",
        "host": "10.0.0.15",
        "port": "5432",
        "dbname": "docops_prod",
        "user": "docops_app",
        "password": "lan-secret-password",
        "sslmode": "require",
    }, path=store)
    assert second["scope"] == "external"
    assert set_active_profile(saved["id"], path=store) is True
    assert get_active_profile(store)["id"] == saved["id"]
    assert delete_profile(saved["id"], path=store) is True
    assert delete_profile(second["id"], path=store) is True
    assert not store.exists()


def test_db_profile_rejects_unencrypted_external_host_and_reports_unreachable():
    with pytest.raises(ValueError):
        save_profile({
            "host": "10.0.0.20",
            "port": "5432",
            "dbname": "docops",
            "user": "docops_app",
            "sslmode": "disable",
        })

    bad = db_profiles.test_connection({"host": "127.0.0.1", "port": "99999", "dbname": "docops", "user": "docops"})
    assert bad["ok"] is False
    assert bad["category"] == "invalid_config"

    unreachable = db_profiles.test_connection(
        {"host": "127.0.0.1", "port": "1", "dbname": "docops", "user": "docops", "password": "secret"},
        timeout=1,
    )
    assert unreachable["ok"] is False
    assert "secret" not in unreachable["message"]


def test_local_secret_key_persists_across_reads(tmp_path):
    first = load_or_create_local_secret_key(tmp_path)
    second = load_or_create_local_secret_key(tmp_path)
    assert len(first) >= 50
    assert first == second


def test_detect_local_postgres_returns_structured_payload():
    info = detect_local_postgres()
    assert set(info.keys()) == {"installations", "listening_ports", "services"}
    assert isinstance(info["listening_ports"], list)


def test_opt_in_remote_cloudflare_deployment_and_external_db_rules(tmp_path):
    cfg = deployment_config({
        "DOCOPS_DEPLOYMENT_MODE": "local",
        "DOCOPS_REMOTE_ENABLED": "1",
        "DOCOPS_REMOTE_HOST": "docops.example.test",
    })
    assert "docops.example.test" in cfg["allowed_hosts"]
    assert cfg["csrf_trusted_origins"] == ["https://docops.example.test"]
    assert cfg["trusted_proxy"] is True

    with pytest.raises(ImproperlyConfigured):
        deployment_config({
            "DOCOPS_DEPLOYMENT_MODE": "local",
            "DOCOPS_REMOTE_ENABLED": "1",
            "DOCOPS_REMOTE_HOST": "*.example.test",
        })

    cert = tmp_path / "ca.crt"
    cert.write_text("synthetic-ca", encoding="utf-8")
    ext_cfg = deployment_config({
        "DOCOPS_DEPLOYMENT_MODE": "local",
        "DOCOPS_ALLOW_EXTERNAL_DB": "1",
        "DOCOPS_DB_HOST": "10.0.0.50",
        "DOCOPS_DB_SSLMODE": "verify-full",
        "DOCOPS_DB_SSLROOTCERT": str(cert),
    })
    assert ext_cfg["database"]["HOST"] == "10.0.0.50"
    assert ext_cfg["database"]["OPTIONS"]["sslmode"] == "verify-full"


def _fake_jwt(claims: dict) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"RS256"}').rstrip(b"=").decode("ascii")
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode("utf-8")).rstrip(b"=").decode("ascii")
    return f"{header}.{payload}.sig"


def test_cloudflare_access_guard_protects_remote_host_while_keeping_loopback_working(monkeypatch, settings):
    rf = RequestFactory()
    guard = CloudflareAccessGuard(lambda req: docops_server_ok_response())

    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "docops.example.test"]
    monkeypatch.setenv("DOCOPS_REMOTE_ENABLED", "1")
    monkeypatch.setenv("DOCOPS_CF_ACCESS_REQUIRED", "1")
    monkeypatch.setenv("DOCOPS_CF_ACCESS_TEAM_DOMAIN", "https://team.cloudflareaccess.com")
    monkeypatch.setenv("DOCOPS_CF_ACCESS_AUD", "aud-123")

    # Loopback works even without CF Access headers
    local_req = rf.get("/", HTTP_HOST="127.0.0.1:8000")
    assert guard(local_req).status_code == 200

    # Remote HTTP blocked
    http_remote = rf.get("/", HTTP_HOST="docops.example.test")
    assert guard(http_remote).status_code == 403

    # Remote HTTPS without CF Access headers blocked
    https_no_hdr = rf.get("/", HTTP_HOST="docops.example.test", secure=True)
    assert guard(https_no_hdr).status_code == 403

    # Remote HTTPS with mismatched AUD blocked
    bad_jwt = _fake_jwt({"aud": ["wrong-aud"], "iss": "https://team.cloudflareaccess.com"})
    https_bad_aud = rf.get(
        "/", HTTP_HOST="docops.example.test", secure=True,
        HTTP_CF_ACCESS_JWT_ASSERTION=bad_jwt,
        HTTP_CF_ACCESS_AUTHENTICATED_USER_EMAIL="op@example.test",
    )
    assert guard(https_bad_aud).status_code == 403

    # Remote HTTPS with valid CF Access headers allowed
    good_jwt = _fake_jwt({"aud": ["aud-123"], "iss": "https://team.cloudflareaccess.com"})
    https_good = rf.get(
        "/", HTTP_HOST="docops.example.test", secure=True,
        HTTP_CF_ACCESS_JWT_ASSERTION=good_jwt,
        HTTP_CF_ACCESS_AUTHENTICATED_USER_EMAIL="op@example.test",
    )
    assert guard(https_good).status_code == 200


def docops_server_ok_response():
    from django.http import HttpResponse

    return HttpResponse("ok", status=200)


def test_cloudflare_tunnel_config_and_launch_never_put_token_in_argv(tmp_path):
    cfg_path = tmp_path / "config" / "cloudflare-tunnel.dpapi"
    saved = save_tunnel_config({
        "enabled": True,
        "mode": "named",
        "hostname": "docops.example.test",
        "require_cf_access": True,
        "cf_access_team_domain": "https://myteam.cloudflareaccess.com",
        "cf_access_aud": "aud-abc",
        "token": "secret-tunnel-token-xyz",
    }, path=cfg_path)
    assert "token" not in saved
    assert saved["has_token"] is True

    loaded = load_tunnel_config(cfg_path, include_token=True)
    args, env = build_tunnel_launch("cloudflared.exe", 8000, loaded)
    assert "secret-tunnel-token-xyz" not in " ".join(args)
    assert env["TUNNEL_TOKEN"] == "secret-tunnel-token-xyz"

    quick_args, quick_env = build_tunnel_launch("cloudflared.exe", 8123, {"mode": "quick"})
    assert "http://127.0.0.1:8123" in quick_args
    assert quick_env == {}

    clear_tunnel_config(cfg_path)
    assert load_tunnel_config(cfg_path)["has_token"] is False


def test_shutdown_middleware_requires_loopback_and_valid_token():
    called = []
    app = docops_server._ShutdownMiddleware(
        lambda env, sr: (sr("200 OK", []), [b"app"])[1],
        token="valid-token-123",
        trigger_shutdown=lambda: called.append(True),
    )

    statuses = []

    def start_response(status, _headers):
        statuses.append(status)

    # Wrong token -> 403
    app({"PATH_INFO": "/__docops_shutdown", "REQUEST_METHOD": "POST", "REMOTE_ADDR": "127.0.0.1", "HTTP_X_DOCOPS_SHUTDOWN_TOKEN": "bad"}, start_response)
    assert statuses[-1] == "403 Forbidden"

    # Non-loopback -> 403
    app({"PATH_INFO": "/__docops_shutdown", "REQUEST_METHOD": "POST", "REMOTE_ADDR": "10.0.0.5", "HTTP_X_DOCOPS_SHUTDOWN_TOKEN": "valid-token-123"}, start_response)
    assert statuses[-1] == "403 Forbidden"


def test_portable_build_script_and_launcher_contracts():
    root = Path(__file__).resolve().parent.parent
    build_script = (root / "scripts" / "build_portable_windows.ps1").read_text(encoding="utf-8")
    launcher_cs = (root / "launcher" / "Program.cs").read_text(encoding="utf-8")

    assert "git archive" in build_script or "archive --format=zip" in build_script
    assert "Get-VerifiedDownload" in build_script
    assert "DocOps-Portable-Windows-x64" in build_script
    assert ".sha256" in build_script
    assert "155" in build_script
    assert "--self-test" in build_script
    assert "Local\\\\DocOpsQA_Portable_Launcher" in launcher_cs
    assert "TUNNEL_TOKEN" in launcher_cs
    assert "--app=" in launcher_cs
    assert "msedge.exe" in launcher_cs
    assert "ModernTrayMenu" in launcher_cs
    assert "DwmSetWindowAttribute" in launcher_cs
    assert "AppsUseLightTheme" in launcher_cs
    assert "SetForegroundWindow" in launcher_cs


def test_database_unavailable_guard_returns_503_instead_of_500():
    from django.db import OperationalError
    from documents.middleware import DatabaseUnavailableGuard

    rf = RequestFactory()

    def broken_view(_request):
        raise OperationalError("connection refused")

    guard = DatabaseUnavailableGuard(broken_view)

    html_resp = guard(rf.get("/login/"))
    assert html_resp.status_code == 503
    assert b"PostgreSQL is not connected" in html_resp.content

    api_resp = guard(rf.get("/api/v1/documents/"))
    assert api_resp.status_code == 503
    assert json.loads(api_resp.content) == {"error": "database_unavailable"}


def test_remote_pin_guard_and_dynamic_control_endpoint(settings):
    from documents.middleware import RemotePinGuard, configure_remote_pin

    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "demo-123.trycloudflare.com"]
    configure_remote_pin(enabled=True, host="demo-123.trycloudflare.com", pin="654321")
    try:
        rf = RequestFactory()
        guard = RemotePinGuard(lambda req: docops_server_ok_response())

        # Loopback bypasses PIN
        assert guard(rf.get("/", HTTP_HOST="127.0.0.1:8000")).status_code == 200
        # Healthz bypasses PIN for DNS/HTTPS readiness probe
        assert guard(rf.get("/healthz/", HTTP_HOST="demo-123.trycloudflare.com", secure=True)).status_code == 200
        # Remote GET without cookie renders PIN form
        pin_page = guard(rf.get("/", HTTP_HOST="demo-123.trycloudflare.com", secure=True))
        assert pin_page.status_code == 200
        assert b"Enter access PIN" in pin_page.content
        # Wrong PIN returns 401
        bad = guard(rf.post("/", {"pin": "000000"}, HTTP_HOST="demo-123.trycloudflare.com", secure=True))
        assert bad.status_code == 401
        # Correct PIN sets HttpOnly cookie and redirects
        good = guard(rf.post("/", {"pin": "654321"}, HTTP_HOST="demo-123.trycloudflare.com", secure=True))
        assert good.status_code == 302
        cookie_val = good.cookies["docops_remote_pin"].value
        # Subsequent request with cookie reaches app
        authed_req = rf.get("/", HTTP_HOST="demo-123.trycloudflare.com", secure=True)
        authed_req.COOKIES["docops_remote_pin"] = cookie_val
        assert guard(authed_req).status_code == 200
    finally:
        configure_remote_pin(enabled=False)


@pytest.mark.django_db
def test_removing_fields_in_template_create_persists_only_remaining_fields_for_ocr(client, django_user_model):
    from documents.domain import DEFAULT_TEMPLATE_FIELDS, parse
    from documents.models import DocumentTemplate
    from documents.template_services import template_snapshot

    owner = django_user_model.objects.create_user(username="tpl-remove-owner", password=PASSWORD)
    client.force_login(owner)

    # Start from all 7 default fields, mark 2 of them (tax and currency) as DELETE=on
    payload = {
        "name": "Compact PO",
        "description": "Only 5 fields",
        "ocr_languages": "spa+eng",
        "date_order": "auto",
        "is_active": "on",
        "fields-TOTAL_FORMS": str(len(DEFAULT_TEMPLATE_FIELDS)),
        "fields-INITIAL_FORMS": "0",
        "fields-MIN_NUM_FORMS": "0",
        "fields-MAX_NUM_FORMS": "50",
    }
    for idx, f in enumerate(DEFAULT_TEMPLATE_FIELDS):
        payload[f"fields-{idx}-id"] = ""
        payload[f"fields-{idx}-key"] = f["key"]
        payload[f"fields-{idx}-label"] = f["label"]
        payload[f"fields-{idx}-data_type"] = f["data_type"]
        payload[f"fields-{idx}-required"] = "on" if f.get("required", True) else ""
        payload[f"fields-{idx}-position"] = str(idx)
        payload[f"fields-{idx}-aliases_text"] = "\n".join(f.get("aliases", []))
        if f["key"] in {"tax", "currency"}:
            payload[f"fields-{idx}-DELETE"] = "on"

    resp = client.post(reverse("template-create"), payload)
    assert resp.status_code == 302
    tpl = DocumentTemplate.objects.get(owner=owner, name="Compact PO")
    saved_keys = set(tpl.fields.values_list("key", flat=True))
    assert "tax" not in saved_keys
    assert "currency" not in saved_keys
    assert len(saved_keys) == len(DEFAULT_TEMPLATE_FIELDS) - 2

    snap = template_snapshot(tpl)
    values, _ev, _issues = parse(
        [
            {"text": "PO Number: PO-2026-0099", "page": 1, "method": "ocr", "confidence": 98},
            {"text": "Tax: 16.00", "page": 1, "method": "ocr", "confidence": 98},
            {"text": "Currency: USD", "page": 1, "method": "ocr", "confidence": 98},
        ],
        schema=snap,
    )
    assert values.get("order_number") == "PO-2026-0099"
    assert "tax" not in values
    assert "currency" not in values
