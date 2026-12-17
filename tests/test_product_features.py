"""Tests for DocOps P0/P1/P2 real-world product capabilities.

Covers multi-layout spatial header extraction, line-item table extraction & math
validation, bounding-box evidence, business duplicate PO detection, batch
multi-PDF uploads, dry-run template testing, HITL alias promotion, and OCR
engine adapters.
"""

import io
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen.canvas import Canvas

from documents.domain import extract_line_items, parse, validate
from documents.extraction import extract
from documents.models import ApprovedRecord, AuditEvent, BatchUpload, Document, DocumentTemplate
from documents.ocr_engines import TesseractEngine, get_ocr_engine
from documents.template_services import ensure_default_template


def _make_erp_po_pdf(
    po_number="PO-2026-9001",
    supplier="Apex Industrial Supply",
    issue_date="2026-03-15",
    currency="USD",
    items=None,
    subtotal_override=None,
    total_override=None,
):
    items = items or [
        ("SKU-10", "Pressure Sensor 24V", 2, Decimal("150.00"), Decimal("300.00")),
        ("SKU-20", "Control Cable 50m", 4, Decimal("50.00"), Decimal("200.00")),
    ]
    subtotal = subtotal_override if subtotal_override is not None else sum(i[4] for i in items)
    tax = (subtotal * Decimal("0.10")).quantize(Decimal("0.01"))
    total = total_override if total_override is not None else (subtotal + tax).quantize(Decimal("0.01"))

    buf = io.BytesIO()
    c = Canvas(buf, pagesize=letter, invariant=1)
    _, h = letter
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, h - 50, "PURCHASE ORDER")
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 80, f"PO # {po_number}")
    c.drawString(340, h - 80, f"Order Date: {issue_date}")
    c.drawString(40, h - 98, f"Vendor: {supplier}")
    c.drawString(340, h - 98, f"Currency: {currency}")

    y = h - 140
    c.setFont("Helvetica-Bold", 9)
    c.drawString(40, y, "SKU")
    c.drawString(115, y, "Description")
    c.drawRightString(390, y, "Qty")
    c.drawRightString(475, y, "Unit Price")
    c.drawRightString(565, y, "Line Total")
    y -= 18
    c.setFont("Helvetica", 9)
    for sku, desc, qty, price, line_total in items:
        c.drawString(40, y, sku)
        c.drawString(115, y, desc)
        c.drawRightString(390, y, str(qty))
        c.drawRightString(475, y, f"${price:.2f}")
        c.drawRightString(565, y, f"${line_total:.2f}")
        y -= 16

    y -= 16
    c.setFont("Helvetica", 10)
    c.drawString(370, y, "Subtotal")
    c.drawRightString(565, y, f"${subtotal:.2f}")
    y -= 16
    c.drawString(370, y, "Sales Tax (10%)")
    c.drawRightString(565, y, f"${tax:.2f}")
    y -= 18
    c.setFont("Helvetica-Bold", 11)
    c.drawString(370, y, "Grand Total")
    c.drawRightString(565, y, f"${total:.2f}")
    c.showPage()
    c.save()
    return buf.getvalue()


def test_extracts_erp_two_column_headers_line_items_and_bboxes():
    pdf = _make_erp_po_pdf()
    result = extract(pdf, ocr=False)
    assert "error" not in result
    assert result["values"] == {
        "order_number": "PO-2026-9001",
        "supplier": "Apex Industrial Supply",
        "issue_date": "2026-03-15",
        "currency": "USD",
        "subtotal": "500.00",
        "tax": "50.00",
        "total": "550.00",
    }
    assert result["issues"] == []
    assert len(result["line_items"]) == 2
    assert result["line_items"][0]["sku"] == "SKU-10"
    assert result["line_items"][0]["line_total"] == "300.00"
    assert result["line_items"][1]["line_total"] == "200.00"
    # Verify normalized bounding boxes [0..1] are captured in evidence.
    for key in ("order_number", "supplier", "total"):
        bbox = result["evidence"][key][0].get("bbox")
        assert bbox is not None and len(bbox) == 4
        assert all(0.0 <= coord <= 1.0 for coord in bbox)


def test_detects_line_item_math_and_subtotal_reconciliation_errors():
    bad_items = [
        ("SKU-10", "Pressure Sensor 24V", 2, Decimal("150.00"), Decimal("325.00")),  # should be 300.00
    ]
    pdf = _make_erp_po_pdf(items=bad_items, subtotal_override=Decimal("300.00"))
    result = extract(pdf, ocr=False)
    codes = {entry["code"] for entry in result["issues"]}
    assert "inconsistent_line_item" in codes
    assert "inconsistent_subtotal_lines" in codes


def test_ocr_engine_adapter_defaults_to_tesseract(monkeypatch):
    monkeypatch.delenv("DOCOPS_OCR_ENGINE", raising=False)
    engine = get_ocr_engine()
    assert isinstance(engine, TesseractEngine)
    assert engine.name == "tesseract"


@pytest.mark.django_db
def test_business_duplicate_order_number_flags_review(client):
    user = get_user_model().objects.create_user(username="op_dup", password="StrongPassword123!")
    client.force_login(user)

    pdf1 = _make_erp_po_pdf(po_number="PO-2026-7777", supplier="Meridian Supply")
    # Distinct PDF bytes (different date), same order_number + supplier.
    pdf2 = _make_erp_po_pdf(po_number="PO-2026-7777", supplier="Meridian Supply", issue_date="2026-03-16")
    assert pdf1 != pdf2

    r1 = client.post(reverse("queue"), {"pdf": SimpleUploadedFile("po1.pdf", pdf1, "application/pdf")})
    assert r1.status_code == 302
    r2 = client.post(reverse("queue"), {"pdf": SimpleUploadedFile("po2.pdf", pdf2, "application/pdf")})
    assert r2.status_code == 302

    docs = list(Document.objects.filter(owner=user).order_by("created_at"))
    assert len(docs) == 2
    assert docs[0].status == Document.Status.READY
    assert docs[1].status == Document.Status.REVIEW
    assert any(i["code"] == "duplicate_order_number" for i in docs[1].issues)


@pytest.mark.django_db
def test_batch_upload_processes_multiple_pdfs_and_tracks_rejected(client, monkeypatch):
    monkeypatch.setenv("DOCOPS_SYNC_BATCH", "1")
    user = get_user_model().objects.create_user(username="op_batch", password="StrongPassword123!")
    client.force_login(user)
    template = ensure_default_template(user)

    pdf1 = SimpleUploadedFile("b1.pdf", _make_erp_po_pdf(po_number="PO-2026-0101"), "application/pdf")
    pdf2 = SimpleUploadedFile("b2.pdf", _make_erp_po_pdf(po_number="PO-2026-0102"), "application/pdf")
    bad = SimpleUploadedFile("not_a_pdf.txt", b"hello", "text/plain")

    resp = client.post(
        reverse("batch-upload"),
        {"template_id": template.pk, "pdfs": [pdf1, pdf2, bad]},
    )
    assert resp.status_code == 302
    batch = BatchUpload.objects.get(owner=user)
    assert batch.total_files == 3
    assert batch.processed_files == 2
    assert batch.failed_files == 1
    assert batch.status == BatchUpload.Status.COMPLETED_WITH_ERRORS
    assert batch.documents.count() == 2

    detail_resp = client.get(reverse("batch-detail", args=[batch.pk]))
    assert detail_resp.status_code == 200
    assert b"PO-2026-0101" in detail_resp.content
    assert b"PO-2026-0102" in detail_resp.content


@pytest.mark.django_db
def test_template_dry_run_test_does_not_persist_document(client):
    user = get_user_model().objects.create_user(username="op_test_tpl", password="StrongPassword123!")
    other = get_user_model().objects.create_user(username="op_other_tpl", password="StrongPassword123!")
    template = ensure_default_template(user)

    client.force_login(other)
    assert client.get(reverse("template-test", args=[template.pk])).status_code == 404

    client.force_login(user)
    pdf = SimpleUploadedFile("sample.pdf", _make_erp_po_pdf(po_number="PO-2026-5555"), "application/pdf")
    resp = client.post(reverse("template-test", args=[template.pk]), {"pdf": pdf})
    assert resp.status_code == 200
    assert b"PO-2026-5555" in resp.content
    assert b"SKU-10" in resp.content
    assert Document.objects.filter(owner=user).count() == 0


@pytest.mark.django_db
def test_promote_alias_updates_template_and_prevents_collisions(client):
    user = get_user_model().objects.create_user(username="op_alias", password="StrongPassword123!")
    client.force_login(user)
    template = ensure_default_template(user)
    initial_rev = template.revision

    pdf = SimpleUploadedFile("po.pdf", _make_erp_po_pdf(po_number="PO-2026-8888"), "application/pdf")
    client.post(reverse("queue"), {"template_id": template.pk, "pdf": pdf})
    doc = Document.objects.get(owner=user)

    # Promote a brand-new vendor label to order_number.
    resp = client.post(reverse("detail", args=[doc.pk]), {
        "revision": doc.revision,
        "action": "promote_alias",
        "alias_field_key": "order_number",
        "alias_label": "Vendor Ref Code",
    })
    assert resp.status_code == 302
    template.refresh_from_db()
    assert template.revision == initial_rev + 1
    order_field = template.fields.get(key="order_number")
    assert "Vendor Ref Code" in order_field.aliases
    assert AuditEvent.objects.filter(document=doc, action="alias_promoted").exists()

    # Colliding alias (already belonging to supplier) must be rejected with 409.
    conflict = client.post(reverse("detail", args=[doc.pk]), {
        "revision": doc.revision,
        "action": "promote_alias",
        "alias_field_key": "order_number",
        "alias_label": "Supplier",
    })
    assert conflict.status_code == 409


@pytest.mark.django_db
def test_approved_json_export_includes_line_items(client):
    user = get_user_model().objects.create_user(username="op_export_li", password="StrongPassword123!")
    client.force_login(user)
    pdf = SimpleUploadedFile("po.pdf", _make_erp_po_pdf(po_number="PO-2026-4444"), "application/pdf")
    client.post(reverse("queue"), {"pdf": pdf})
    doc = Document.objects.get(owner=user)
    assert doc.status == Document.Status.READY
    assert len(doc.line_items) == 2

    client.post(reverse("detail", args=[doc.pk]), {"revision": doc.revision, "action": "approve"})
    rec = ApprovedRecord.objects.get(document=doc)
    assert len(rec.line_items) == 2

    export_resp = client.get(reverse("export", args=[doc.pk]) + "?format=json")
    assert export_resp.status_code == 200
    payload = export_resp.json()
    assert payload["values"]["order_number"] == "PO-2026-4444"
    assert len(payload["line_items"]) == 2
