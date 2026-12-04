import io
import os
import random
import shutil
import subprocess
from collections import Counter

import pytest
from reportlab.pdfgen.canvas import Canvas

from documents import extraction
from documents.domain import DEFAULT_TEMPLATE_FIELDS, parse
from documents.extraction import extract, run_worker
from documents.worker import join_stacked_fields, read_pages
from scripts.evaluate_layout import layout_pdf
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


@pytest.fixture
def spanish_ocr():
    command = os.environ.get("DOCOPS_TESSERACT") or shutil.which("tesseract")
    if not command:
        pytest.skip("Tesseract with Spanish and English language data is required")
    result = subprocess.run([command, "--list-langs"], capture_output=True, text=True, check=True)
    installed = set(result.stdout.splitlines())
    if not {"eng", "spa"}.issubset(installed):
        pytest.skip("Spanish and English Tesseract language data are required")


@pytest.mark.parametrize("ocr_languages", ("spa", "spa+eng"))
def test_real_spanish_ocr_with_configured_template(ocr_languages, spanish_ocr):
    rng = random.Random(2026)
    values = expected(31, rng)
    values["supplier"] = "Suministros del Pacífico"
    content = make_pdf(values, 0, "scan", rng, language="es")
    template = {
        "ocr_languages": ocr_languages,
        "date_order": "auto",
        "fields": DEFAULT_TEMPLATE_FIELDS,
    }
    result = extract(content, template=template)

    assert "error" not in result
    assert "ocr" in result["method"]
    assert result["values"] == values
    assert result["issues"] == []
    for field, matches in result["evidence"].items():
        assert matches
        assert matches[0]["method"] == "ocr"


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


def test_stacked_geometry_preserves_weak_confidence_and_rejects_another_column():
    texts = ("Subtotal:", "10.00", "Currency:", "USD", "Tax:", "1.00", "Total:", "11.00")
    lines = [{"text": text, "page": 2, "method": "ocr", "confidence": 90} for text in texts]
    lines[3]["confidence"] = 40
    positions = [("1", (30, top, 20)) for top in (0, 25, 70, 95, 150, 175, 220, 245)]
    positions[5] = ("1", (130, 175, 20))
    positions[7] = ("2", (30, 245, 20))
    values, evidence, issues = parse(join_stacked_fields(lines, positions))
    assert values == {"subtotal": "10.00", "currency": "USD"}
    assert evidence["subtotal"][0]["layout"] == "stacked"
    assert evidence["subtotal"][0]["page"] == 2
    assert evidence["currency"][0]["confidence"] == 40
    assert {"field": "currency", "code": "low_ocr_confidence"} in issues
    assert join_stacked_fields(lines[:2], positions[:2]) == lines[:2]


def test_stacked_geometry_rejects_close_column_beyond_half_height():
    texts = ("Subtotal:", "10.00", "Currency:", "USD", "Tax:", "1.00")
    lines = [{"text": text, "page": 1, "method": "ocr", "confidence": 90} for text in texts]
    positions = [("1", (30, top, 20)) for top in (0, 25, 70, 95, 150, 175)]
    positions[-1] = ("1", (41, 175, 20))
    values, evidence, issues = parse(join_stacked_fields(lines, positions))
    assert values == {"subtotal": "10.00", "currency": "USD"}
    assert evidence["tax"] == []
    assert {"field": "tax", "code": "missing"} in issues


def test_extracts_stacked_scan_but_does_not_infer_missing_tax(english_ocr):
    rng = random.Random(631)
    values = expected(17000, rng)
    result = extract(layout_pdf(values, 1, "development", "stacked", rng))
    assert result["values"] == values
    assert result["issues"] == []
    assert result["evidence"]["total"][0]["layout"] == "stacked"
    result = extract(layout_pdf(values, 1, "development", "missing_tax", rng))
    assert "tax" not in result["values"]
    assert {"field": "tax", "code": "missing"} in result["issues"]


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

def test_parser_maps_custom_ocr_alias_to_an_arbitrary_template_key():
    schema = {
        "date_order": "auto",
        "fields": [{
            "key": "delivery_address",
            "label": "Delivery address",
            "aliases": ["Ship To", "Delivery location"],
            "data_type": "text",
            "required": True,
        }],
    }
    values, evidence, issues = parse(
        [{"text": "Ship To: 42 Harbor Road", "page": 1, "method": "ocr", "confidence": 98}],
        schema=schema,
    )
    assert values == {"delivery_address": "42 Harbor Road"}
    assert evidence["delivery_address"][0]["raw"] == "42 Harbor Road"
    assert issues == []


def test_scanned_page_passes_custom_template_schema_to_ocr(monkeypatch, tmp_path):
    schema = {
        "date_order": "auto",
        "fields": [{
            "key": "delivery_address",
            "label": "Delivery address",
            "aliases": ["Ship To"],
            "data_type": "text",
            "required": False,
        }],
    }
    observed = {}

    def fake_ocr(page, page_number, folder, deadline, *, recover_orientation, schema=None):
        observed["schema"] = schema
        return [{"text": "Ship To: 42 Harbor Road", "page": page_number,
                 "method": "ocr", "confidence": 98}]

    class FakeTextPage:
        def count_chars(self):
            return 0

        def get_text_bounded(self):
            return ""

        def close(self):
            pass

    class FakePage:
        def get_size(self):
            return (612, 792)

        def get_textpage(self):
            return FakeTextPage()

        def close(self):
            pass

    class FakePdf:
        def __len__(self):
            return 1

        def __getitem__(self, index):
            assert index == 0
            return FakePage()

    monkeypatch.setattr("documents.worker.ocr_lines", fake_ocr)
    result = read_pages(FakePdf(), tmp_path, "extract", 1, schema)

    assert observed["schema"] == schema
    assert result["lines"][0]["text"] == "Ship To: 42 Harbor Road"
    assert result["method"] == "ocr"


