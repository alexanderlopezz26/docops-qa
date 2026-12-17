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
