import pytest
from django.core.cache import cache

from documents import ocr_engines
from documents.models import Document, SourcePDF

pytestmark = pytest.mark.django_db


def test_preview_uses_cache_etag_and_304(client, django_user_model, monkeypatch):
    cache.clear()
    user = django_user_model.objects.create_user(username="cache_qa", password="SafePassword!2026")
    client.force_login(user)

    doc = Document.objects.create(
        owner=user,
        source_name="po-cache.pdf",
        checksum="a" * 64,
        status=Document.Status.READY,
        page_count=1,
    )
    SourcePDF.objects.create(document=doc, content=b"%PDF-1.4 mock")

    calls = []

    def fake_worker(content, mode, page=1):
        calls.append((mode, page))
        return {"ok": True}, b"\x89PNG\r\n\x1a\nmock-png"

    monkeypatch.setattr("documents.views.run_worker", fake_worker)

    first = client.get(f"/documents/{doc.pk}/preview/1/")
    assert first.status_code == 200
    assert first["Content-Type"] == "image/png"
    assert "immutable" in first["Cache-Control"]
    etag = first["ETag"]
    assert etag and len(calls) == 1

    # Second request hits in-memory cache without spawning a worker subprocess.
    second = client.get(f"/documents/{doc.pk}/preview/1/")
    assert second.status_code == 200
    assert len(calls) == 1

    # Conditional GET returns 304 without spawning worker or sending body.
    third = client.get(f"/documents/{doc.pk}/preview/1/", HTTP_IF_NONE_MATCH=etag)
    assert third.status_code == 304
    assert len(calls) == 1


def test_tesseract_lang_check_is_cached(monkeypatch):
    ocr_engines._installed_tesseract_langs.cache_clear()
    calls = []

    class _Completed:
        stdout = "List of available languages:\neng\nspa\n"

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return _Completed()

    monkeypatch.setattr("documents.ocr_engines.subprocess.run", fake_run)
    engine = ocr_engines.TesseractEngine(command="tesseract-mock")
    engine._check_languages("spa+eng", 10.0)
    engine._check_languages("spa+eng", 10.0)
    assert len(calls) == 1
