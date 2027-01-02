import json
import re
from pathlib import Path

import pytest
from django.test import Client
from django.utils import translation

import docops_server


def test_spanish_po_has_zero_missing_template_strings_and_zero_empty_or_fuzzy():
    repo_root = Path(__file__).resolve().parent.parent
    po_text = (repo_root / "locale" / "es" / "LC_MESSAGES" / "django.po").read_text(encoding="utf-8")
    assert "#, fuzzy" not in po_text

    entries = re.findall(r'msgid "((?:[^"\\]|\\.)*)"\s*\nmsgstr "((?:[^"\\]|\\.)*)"', po_text)
    assert len(entries) >= 280
    empty = [k for k, v in entries if k and not v]
    assert empty == []

    po_keys = {k for k, _ in entries}
    missing = []
    for tpl in sorted((repo_root / "templates").rglob("*.html")):
        txt = tpl.read_text(encoding="utf-8")
        for match in re.finditer(r'\{%\s*trans\s+["\']([^"\']+)["\']\s*%\}', txt):
            if match.group(1) not in po_keys:
                missing.append((tpl.name, match.group(1)))
    assert missing == []


def test_compiled_mo_translates_recently_added_strings():
    with translation.override("es"):
        assert translation.gettext("Pending assignments") == "Asignaciones pendientes"
        assert translation.gettext("Approved orders") == "Órdenes aprobadas"
        assert translation.gettext("Download selected CSV") == "Descargar CSV seleccionado"
        assert translation.gettext("Extraction schema") == "Esquema de extracción"
        assert translation.gettext("Cloudflare Quick Tunnel") == "Túnel rápido de Cloudflare"


@pytest.mark.django_db
def test_language_and_theme_sync_to_local_ui_preferences(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_DATA_DIR", str(tmp_path))
    client = Client()
    resp_lang = client.post("/preferences/language/", {"language": "es", "next": "/login/"})
    assert resp_lang.status_code == 302
    resp_theme = client.post("/preferences/theme/", {"theme": "dark", "next": "/login/"})
    assert resp_theme.status_code == 302

    pref_file = tmp_path / "config" / "ui-preferences.json"
    assert pref_file.is_file()
    saved = json.loads(pref_file.read_text(encoding="utf-8"))
    assert saved == {"language": "es", "theme": "dark"}


def test_wait_for_database_ready_retries_transient_errors(tmp_path, monkeypatch):
    calls = {"probe": 0, "sleeps": [], "ensure": 0}
    monkeypatch.setattr(
        docops_server,
        "ensure_managed_local_postgres",
        lambda _root: calls.__setitem__("ensure", calls["ensure"] + 1),
    )

    def flaky_probe():
        calls["probe"] += 1
        if calls["probe"] < 3:
            raise RuntimeError("the database system is starting up")

    ok = docops_server.wait_for_database_ready(
        tmp_path,
        flaky_probe,
        max_attempts=4,
        base_delay=0.05,
        sleep_fn=lambda d: calls["sleeps"].append(d),
    )
    assert ok is True
    assert calls["probe"] == 3
    assert calls["ensure"] == 1
    assert len(calls["sleeps"]) == 2


def test_wait_for_database_ready_does_not_retry_auth_error(tmp_path):
    calls = {"probe": 0}

    def bad_auth():
        calls["probe"] += 1
        raise RuntimeError("password authentication failed for user docops")

    with pytest.raises(RuntimeError, match="password authentication failed"):
        docops_server.wait_for_database_ready(
            tmp_path, bad_auth, max_attempts=4, base_delay=0.05, sleep_fn=lambda _d: None
        )
    assert calls["probe"] == 1


def test_docops_icon_asset_exists():
    repo_root = Path(__file__).resolve().parent.parent
    ico = repo_root / "launcher" / "DocOps.ico"
    assert ico.is_file()
    assert ico.stat().st_size > 1024


def test_database_unavailable_503_respects_local_ui_preferences(tmp_path, monkeypatch):
    from django.db import OperationalError
    from django.test import RequestFactory

    from documents.middleware import DatabaseUnavailableGuard

    monkeypatch.setenv("DOCOPS_DATA_DIR", str(tmp_path))
    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "ui-preferences.json").write_text(json.dumps({"language": "es", "theme": "dark"}), encoding="utf-8")

    def boom(_req):
        raise OperationalError("connection refused")

    mw = DatabaseUnavailableGuard(boom)
    rf = RequestFactory()
    html_resp = mw(rf.get("/"))
    assert html_resp.status_code == 503
    body = html_resp.content.decode("utf-8")
    assert 'lang="es"' in body
    assert 'data-theme="dark"' in body
    assert "PostgreSQL no está conectado" in body

    api_resp = mw(rf.get("/api/v1/documents/"))
    assert api_resp.status_code == 503
    payload = json.loads(api_resp.content.decode("utf-8"))
    assert payload == {"error": "database_unavailable"}


def test_error_pages_and_remote_pin_messages_compiled_in_mo():
    with translation.override("es"):
        assert translation.gettext("Access denied") == "Acceso denegado"
        assert translation.gettext("Page not found") == "Página no encontrada"
        assert translation.gettext("Unexpected server error") == "Error inesperado del servidor"
        assert translation.gettext("Invalid PIN. Check the 6-digit code in the DocOps launcher.") == (
            "PIN no válido. Revisa el código de 6 dígitos en el lanzador de DocOps."
        )


def test_launcher_source_localizes_all_dialogs():
    repo_root = Path(__file__).resolve().parent.parent
    src = (repo_root / "launcher" / "Program.cs").read_text(encoding="utf-8")
    assert "LauncherUiPrefs.DetectOsDefault()" in src
    assert 'LauncherUiPrefs.T("DocOps QA — System Diagnostics"' in src
    assert 'LauncherUiPrefs.T("DocOps QA — PostgreSQL Profile (DPAPI Protected)"' in src
    assert 'LauncherUiPrefs.T("DocOps QA — Remote Access (Cloudflare Tunnel)"' in src
    assert 'LauncherUiPrefs.T("DocOps QA is ready"' in src
    assert 'verifyPsi.EnvironmentVariables.Remove("PSModulePath")' in src
    assert "status 429" in src
    assert "PostRemoteControl(true, _activeRemoteHost, _activeRemotePin)" in src


def test_python_gettext_strings_compiled_in_spanish_mo_and_zero_missing():
    repo_root = Path(__file__).resolve().parent.parent
    po_text = (repo_root / "locale" / "es" / "LC_MESSAGES" / "django.po").read_text(encoding="utf-8")
    po_keys = {
        k.replace('\\"', '"')
        for k, v in re.findall(r'msgid "((?:[^"\\]|\\.)*)"\s*\nmsgstr "((?:[^"\\]|\\.)*)"', po_text)
        if v.strip()
    }
    missing = []
    for py in sorted((repo_root / "documents").rglob("*.py")):
        if "migrations" in py.parts:
            continue
        raw = py.read_text(encoding="utf-8")
        for m in re.finditer(r'(?<![A-Za-z0-9_])_\(\s*"([^"]+)"\s*\)', raw):
            if m.group(1) not in po_keys:
                missing.append((py.name, m.group(1)))
    assert missing == []

    with translation.override("es"):
        assert translation.gettext("Purchase order") == "Orden de compra"
        assert translation.gettext("Supplier invoice") == "Factura de proveedor"
        assert translation.gettext("HTTPS is required for remote access.") == "Se requiere HTTPS para el acceso remoto."
        assert translation.gettext("Vendor saved to catalog.") == "Proveedor guardado en el catálogo."


def test_waitress_server_trusts_loopback_forwarded_https_and_pin_guard_enforces_https(settings):
    from django.http import HttpResponse
    from django.test import RequestFactory

    from documents.middleware import RemotePinGuard, configure_remote_pin

    server_src = (Path(__file__).resolve().parent.parent / "docops_server.py").read_text(encoding="utf-8")
    assert 'trusted_proxy="127.0.0.1"' in server_src
    assert 'trusted_proxy_headers={"x-forwarded-proto", "x-forwarded-for"}' in server_src

    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "remote-check.trycloudflare.com"]
    configure_remote_pin(enabled=True, host="remote-check.trycloudflare.com", pin="123456")
    try:
        rf = RequestFactory()
        guard = RemotePinGuard(lambda _req: HttpResponse("ok"))
        # Plain HTTP without X-Forwarded-Proto: https must be rejected
        insecure = guard(rf.get("/", HTTP_HOST="remote-check.trycloudflare.com"))
        assert insecure.status_code == 403
        # Forwarded HTTPS from local cloudflared tunnel succeeds and sets Secure cookie
        ok = guard(
            rf.post(
                "/",
                {"pin": "123456"},
                HTTP_HOST="remote-check.trycloudflare.com",
                HTTP_X_FORWARDED_PROTO="https",
                secure=True,
            )
        )
        assert ok.status_code == 302
        assert ok.cookies["docops_remote_pin"]["secure"] is True
        assert ok.cookies["docops_remote_pin"]["httponly"] is True
        assert ok.cookies["docops_remote_pin"]["samesite"] == "Strict"
    finally:
        configure_remote_pin(enabled=False)

