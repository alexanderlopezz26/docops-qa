import io
import os
import random
import shutil
import subprocess
from collections import Counter

import pytest
from reportlab.pdfgen.canvas import Canvas

from documents import extraction
from documents.extraction import extract, run_worker
from scripts.evaluate_orientation import scanned_order
from scripts.generate_documents import expected, generate, make_pdf


@pytest.mark.parametrize("template", range(3))
def test_extracts_the_three_native_templates(template):
    rng = random.Random(35)
    values = expected(4, rng)
    result = extract(make_pdf(values, template, "native", rng))
    assert result["values"] == values
    assert result["method"] == "native"
    assert result["page_count"] == 1
    assert not result["issues"]


def test_rejects_corruption_encryption_and_page_limits():
    assert extract(b"%PDF-1.7\nbroken")["error"] == "invalid_pdf"
    stream = io.BytesIO()
    encrypted = Canvas(stream, encrypt="test-only")
    encrypted.drawString(30, 40, "Synthetic")
    encrypted.save()
    assert extract(stream.getvalue())["error"] == "encrypted_pdf"
    stream = io.BytesIO()
    pdf = Canvas(stream)
    for _ in range(9):
        pdf.showPage()
    pdf.save()
    assert extract(stream.getvalue())["error"] == "page_limit"
    stream = io.BytesIO()
    pdf = Canvas(stream, pagesize=(1601, 400))
    pdf.showPage()
    pdf.save()
    assert extract(stream.getvalue())["error"] == "dimension_limit"


def test_worker_timeout_returns_a_stable_code(monkeypatch):
    monkeypatch.setattr(extraction, "WORKER_SECONDS", 0)
    assert extract(b"%PDF-1.7\nbounded test")["error"] == "worker_timeout"


def test_raster_preview():
    rng = random.Random(3)
    data = make_pdf(expected(1, rng), 0, "native", rng)
    metadata, png = run_worker(data, "preview", page=1)
    assert metadata["page_count"] == 1
    assert png.startswith(b"\x89PNG")
    assert run_worker(data, "preview", page=2)[0]["error"] == "invalid_page"


def test_missing_ocr_preserves_native_evidence(monkeypatch):
    rng = random.Random(5)
    data = make_pdf(expected(1, rng), 0, "mixed", rng)
    monkeypatch.setenv("DOCOPS_TESSERACT", "/missing/docops-tesseract")
    result = extract(data)
    assert result["values"]["order_number"] == "PO-00001"
    assert result["ocr_error"] == "ocr_unavailable"
    assert any(entry["code"] == "ocr_unavailable" for entry in result["issues"])


@pytest.fixture
def english_ocr():
    command = os.environ.get("DOCOPS_TESSERACT") or shutil.which("tesseract")
    if not command:
        pytest.skip("English Tesseract executable is required")
    result = subprocess.run([command, "--list-langs"], capture_output=True, text=True, check=True)
    assert "eng" in result.stdout.splitlines()


@pytest.mark.parametrize("scenario", ("scan", "mixed"))
def test_real_english_ocr(scenario, english_ocr):
    rng = random.Random(5)
    values = expected(1, rng)
    result = extract(make_pdf(values, 0, scenario, rng))
    assert result["values"] == values
    assert "ocr" in result["method"]


@pytest.mark.parametrize("angle", (90, 180, 270))
def test_recovers_rotated_scan_with_original_page_evidence(angle, english_ocr):
    rng = random.Random(622)
    values = expected(14000, rng)
    content = scanned_order(values, 1, angle, "scan", rng)
    result = extract(content)
    assert result["values"] == values
    assert result["method"] == "ocr"
    assert result["issues"] == []
    for evidence in result["evidence"].values():
        assert evidence[0]["page"] == 1
        assert evidence[0]["rotation_degrees"] == 360 - angle
    assert run_worker(content, "preview", page=1)[0]["page_count"] == 1


def test_rotated_scan_with_inconsistent_total_still_requires_review(english_ocr):
    rng = random.Random(625)
    values = expected(14001, rng)
    result = extract(scanned_order(values, 1, 180, "inconsistent", rng))
    assert result["issues"]
    assert all("rotation_degrees" not in item for matches in result["evidence"].values() for item in matches)


def test_dataset_is_reproducible_and_grouped(tmp_path):
    left, right = tmp_path / "left", tmp_path / "right"
    first = generate(left)
    assert first == generate(right)
    assert len(first) == 120
    assert len({row["family"] for row in first}) == 108
    assert Counter(row["template"] for row in first) == {1: 40, 2: 40, 3: 40}
    by_family = {row["family"]: row for row in first if "duplicate_of" not in row}
    for row in first:
        source = by_family[row["family"]]
        assert row["partition"] == source["partition"]
        assert (left / row["file"]).read_bytes() == (right / row["file"]).read_bytes()
        assert row["sha256"] == source["sha256"]
