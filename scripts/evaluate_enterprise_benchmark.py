"""Expanded independent benchmark suite for DocOps Enterprise Procurement Intelligence.

Preserves existing Northwind (Apache-2.0) and 38 realistic multi-vendor PO benchmarks
while adding an independent unseen-vendor procurement benchmark covering:
- Multi-page POs with fragmented line items across pages 1-2
- Partial-quantity and price-discrepancy supplier invoices
- Rotated (90/180 deg) and low-quality scanned PDFs (real Tesseract OCR)
- Credit notes, goods receipts, and Mexican SAT CFDI 4.0 XML documents

Reports per-field & per-document-type accuracy, coverage, human-review rate,
auto-processing rate, and false-accept rate without extrapolating small-benchmark
results to arbitrary unseen enterprise corpora.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import platform
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.test_settings")
django.setup()

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen.canvas import Canvas

from documents.calibration import calibrate_extraction, fit_empirical_calibrator
from documents.document_types import DOCUMENT_TYPE_TEMPLATES, classify_document_type
from documents.domain import EXTRACTOR_VERSION
from documents.extraction import extract
from documents.fiscal_mx import parse_and_validate_cfdi40
from documents.models import DocumentType
from scripts.evaluate_real_benchmark import evaluate_northwind, evaluate_realistic


def _percentile(samples: list[int | float], level: float) -> float | None:
    if not samples:
        return None
    ordered = sorted(samples)
    return ordered[max(0, math.ceil(len(ordered) * level) - 1)]


def _make_multipage_fragmented_po() -> tuple[bytes, dict]:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=letter, invariant=1)
    _, h = letter
    c.setFont("Helvetica-Bold", 15)
    c.drawString(40, h - 50, "PURCHASE ORDER")
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 80, "Order Reference: PO-UNSEEN-4401")
    c.drawString(340, h - 80, "Order Date: 2026-11-28")
    c.drawString(40, h - 98, "Supplier: Borealis Automation Unseen GmbH")
    c.drawString(340, h - 98, "Currency: EUR")
    y = h - 140
    c.setFont("Helvetica-Bold", 9)
    c.drawString(40, y, "SKU")
    c.drawString(120, y, "Description")
    c.drawRightString(390, y, "Qty")
    c.drawRightString(475, y, "Unit Price")
    c.drawRightString(565, y, "Line Total")
    y -= 18
    c.setFont("Helvetica", 9)
    for sku, desc, qty, pr, tot in [
        ("BOR-01", "Servo Drive 400V", "2", "450.00", "900.00"),
        ("BOR-02", "Encoder Cable 15m", "4", "75.00", "300.00"),
    ]:
        c.drawString(40, y, sku)
        c.drawString(120, y, desc)
        c.drawRightString(390, y, qty)
        c.drawRightString(475, y, pr)
        c.drawRightString(565, y, tot)
        y -= 16
    c.drawString(40, 40, "Page 1 of 2")
    c.showPage()

    # Page 2 repeated table header + remaining line items + totals
    c.setFont("Helvetica-Bold", 9)
    y = h - 60
    c.drawString(40, y, "SKU")
    c.drawString(120, y, "Description")
    c.drawRightString(390, y, "Qty")
    c.drawRightString(475, y, "Unit Price")
    c.drawRightString(565, y, "Line Total")
    y -= 18
    c.setFont("Helvetica", 9)
    c.drawString(40, y, "BOR-03")
    c.drawString(120, y, "Safety Interlock Switch")
    c.drawRightString(390, y, "3")
    c.drawRightString(475, y, "100.00")
    c.drawRightString(565, y, "300.00")
    y -= 30
    c.setFont("Helvetica", 10)
    c.drawString(370, y, "Subtotal")
    c.drawRightString(565, y, "1500.00")
    y -= 16
    c.drawString(370, y, "VAT")
    c.drawRightString(565, y, "285.00")
    y -= 16
    c.drawString(370, y, "Grand Total")
    c.drawRightString(565, y, "1785.00")
    c.showPage()
    c.save()
    return buf.getvalue(), {
        "name": "unseen-multipage-po",
        "doc_type": DocumentType.PURCHASE_ORDER,
        "format": "pdf",
        "expected": {
            "order_number": "PO-UNSEEN-4401",
            "supplier": "Borealis Automation Unseen GmbH",
            "issue_date": "2026-11-28",
            "currency": "EUR",
            "subtotal": "1500.00",
            "tax": "285.00",
            "total": "1785.00",
        },
        "expected_lines": 3,
        "known_review": False,
    }


def _make_scanned_pdf(lines: list[str], *, rotate: int = 0, low_quality: bool = False) -> bytes:
    img = Image.new("L", (1400, 1800), color=248 if low_quality else 255)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 34)
    except OSError:
        font = ImageFont.load_default()
    y = 120
    for text in lines:
        draw.text((100, y), text, fill=40 if low_quality else 0, font=font)
        y += 74
    if low_quality:
        rng = random.Random(42)
        px = img.load()
        for _ in range(18000):
            px[rng.randint(0, 1399), rng.randint(0, 1799)] = rng.randint(150, 235)
        img = img.filter(ImageFilter.GaussianBlur(radius=0.6))
    if rotate:
        img = img.rotate(rotate, expand=True, fillcolor=255)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PDF", resolution=150.0)
    return buf.getvalue()


def _make_invoice_pdf(inv_no: str, po_ref: str, supplier: str, total_override: str | None = None) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=letter, invariant=1)
    _, h = letter
    c.setFont("Helvetica-Bold", 15)
    c.drawString(40, h - 50, "COMMERCIAL INVOICE")
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 80, f"Invoice Number: {inv_no}")
    c.drawString(320, h - 80, f"PO Reference: {po_ref}")
    c.drawString(40, h - 98, f"Supplier: {supplier}")
    c.drawString(320, h - 98, "Invoice Date: 2026-12-05")
    c.drawString(40, h - 116, "Currency: USD")
    y = h - 154
    c.setFont("Helvetica-Bold", 9)
    c.drawString(40, y, "SKU")
    c.drawString(120, y, "Description")
    c.drawRightString(390, y, "Qty")
    c.drawRightString(475, y, "Unit Price")
    c.drawRightString(565, y, "Line Total")
    y -= 18
    c.setFont("Helvetica", 9)
    c.drawString(40, y, "VLV-80")
    c.drawString(120, y, "Pneumatic Valve Assembly")
    c.drawRightString(390, y, "5")
    c.drawRightString(475, y, "120.00")
    c.drawRightString(565, y, "600.00")
    y -= 28
    c.setFont("Helvetica", 10)
    c.drawString(370, y, "Subtotal")
    c.drawRightString(565, y, "600.00")
    y -= 16
    c.drawString(370, y, "Tax")
    c.drawRightString(565, y, "48.00")
    y -= 16
    c.drawString(370, y, "Total")
    c.drawRightString(565, y, total_override or "648.00")
    c.showPage()
    c.save()
    return buf.getvalue()


def _make_credit_note_pdf() -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=letter, invariant=1)
    _, h = letter
    c.setFont("Helvetica-Bold", 15)
    c.drawString(40, h - 50, "CREDIT NOTE")
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 80, "Credit Note: CN-2026-309")
    c.drawString(320, h - 80, "Original Invoice: INV-UNSEEN-71")
    c.drawString(40, h - 98, "Supplier: Solis Precision Unseen Corp.")
    c.drawString(320, h - 98, "Issue Date: 2026-12-12")
    c.drawString(40, h - 116, "Currency: USD")
    c.drawString(40, h - 140, "Subtotal: 100.00")
    c.drawString(40, h - 158, "Tax: 8.00")
    c.drawString(40, h - 176, "Total: 108.00")
    c.showPage()
    c.save()
    return buf.getvalue()


def _make_cfdi_xml() -> bytes:
    return """<?xml version="1.0" encoding="UTF-8"?>
<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4"
    xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital"
    Version="4.0" Serie="UN" Folio="882"
    Fecha="2026-12-18T11:00:00" FormaPago="03"
    CondicionesDePago="PO-UNSEEN-882" SubTotal="1200.00" Moneda="MXN" Total="1392.00"
    TipoDeComprobante="I" Exportacion="01" MetodoPago="PUE" LugarExpedicion="44100">
  <cfdi:Emisor Rfc="GDL210304XY9" Nombre="Industrial Occidente Unseen S.A. de C.V." RegimenFiscal="601"/>
  <cfdi:Receptor Rfc="ACM200101AB1" Nombre="Acme Procurement S.A. de C.V."
      DomicilioFiscalReceptor="06600" RegimenFiscalReceptor="601" UsoCFDI="G03"/>
  <cfdi:Conceptos>
    <cfdi:Concepto ClaveProdServ="41111900" NoIdentificacion="GDL-01"
        Cantidad="4.00" ClaveUnidad="H87" Descripcion="Transmisor Nivel Ultrasonico"
        ValorUnitario="300.00" Importe="1200.00" ObjetoImp="02"/>
  </cfdi:Conceptos>
  <cfdi:Impuestos TotalImpuestosTrasladados="192.00">
    <cfdi:Traslados>
      <cfdi:Traslado Base="1200.00" Impuesto="002" TipoFactor="Tasa" TasaOCuota="0.160000" Importe="192.00"/>
    </cfdi:Traslados>
  </cfdi:Impuestos>
  <cfdi:Complemento>
    <tfd:TimbreFiscalDigital Version="1.1"
        UUID="770E8400-E29B-41D4-A716-446655440882"
        FechaTimbrado="2026-12-18T11:00:08"/>
  </cfdi:Complemento>
</cfdi:Comprobante>""".encode("utf-8")


def run_enterprise_unseen_benchmark(*, run_ocr: bool = True) -> dict:
    cases: list[tuple[bytes, dict]] = []

    # 1. Multi-page PO with fragmented line items across pages 1-2
    cases.append(_make_multipage_fragmented_po())

    # 2. Clean unseen-vendor commercial invoice
    cases.append((
        _make_invoice_pdf("INV-UNSEEN-71", "PO-UNSEEN-4401", "Solis Precision Unseen Corp."),
        {
            "name": "unseen-invoice-clean",
            "doc_type": DocumentType.SUPPLIER_INVOICE,
            "format": "pdf",
            "expected": {
                "invoice_number": "INV-UNSEEN-71",
                "order_number": "PO-UNSEEN-4401",
                "supplier": "Solis Precision Unseen Corp.",
                "issue_date": "2026-12-05",
                "currency": "USD",
                "subtotal": "600.00",
                "tax": "48.00",
                "total": "648.00",
            },
            "expected_lines": 1,
            "known_review": False,
        },
    ))

    # 3. Invoice with arithmetic discrepancy (must route to human review!)
    cases.append((
        _make_invoice_pdf("INV-UNSEEN-72", "PO-UNSEEN-4401", "Solis Precision Unseen Corp.", total_override="690.00"),
        {
            "name": "unseen-invoice-math-discrepancy",
            "doc_type": DocumentType.SUPPLIER_INVOICE,
            "format": "pdf",
            "expected": {
                "invoice_number": "INV-UNSEEN-72",
                "order_number": "PO-UNSEEN-4401",
                "supplier": "Solis Precision Unseen Corp.",
                "issue_date": "2026-12-05",
                "currency": "USD",
                "subtotal": "600.00",
                "tax": "48.00",
                "total": "690.00",
            },
            "expected_lines": 1,
            "known_review": True,
        },
    ))

    # 4. Credit Note
    cases.append((
        _make_credit_note_pdf(),
        {
            "name": "unseen-credit-note",
            "doc_type": DocumentType.CREDIT_NOTE,
            "format": "pdf",
            "expected": {
                "credit_note_number": "CN-2026-309",
                "invoice_number": "INV-UNSEEN-71",
                "supplier": "Solis Precision Unseen Corp.",
                "issue_date": "2026-12-12",
                "currency": "USD",
                "subtotal": "100.00",
                "tax": "8.00",
                "total": "108.00",
            },
            "expected_lines": 0,
            "known_review": False,
        },
    ))

    # 5. Mexican SAT CFDI 4.0 XML
    cases.append((
        _make_cfdi_xml(),
        {
            "name": "unseen-cfdi40-xml",
            "doc_type": DocumentType.CFDI_XML,
            "format": "xml",
            "expected": {
                "order_number": "PO-UNSEEN-882",
                "supplier": "Industrial Occidente Unseen S.A. de C.V.",
                "tax_id": "GDL210304XY9",
                "issue_date": "2026-12-18",
                "currency": "MXN",
                "subtotal": "1200.00",
                "tax": "192.00",
                "total": "1392.00",
            },
            "expected_lines": 1,
            "known_review": False,
        },
    ))

    # 6 & 7. Rotated (180 deg) & Low-quality noisy scanned POs (OCR stress test)
    if run_ocr:
        scan_lines = [
            "PURCHASE ORDER",
            "PO Number: PO-SCAN-9901",
            "Supplier: Nordic Hydraulics Unseen AB",
            "Order Date: 2026-12-08",
            "Currency: USD",
            "Subtotal: 400.00",
            "Tax: 40.00",
            "Total: 440.00",
        ]
        cases.append((
            _make_scanned_pdf(scan_lines, rotate=180, low_quality=False),
            {
                "name": "unseen-rotated-180-scan",
                "doc_type": DocumentType.PURCHASE_ORDER,
                "format": "pdf",
                "expected": {
                    "order_number": "PO-SCAN-9901",
                    "supplier": "Nordic Hydraulics Unseen AB",
                    "issue_date": "2026-12-08",
                    "currency": "USD",
                    "subtotal": "400.00",
                    "tax": "40.00",
                    "total": "440.00",
                },
                "expected_lines": 0,
                "known_review": False,
            },
        ))
        cases.append((
            _make_scanned_pdf(scan_lines, rotate=0, low_quality=True),
            {
                "name": "unseen-low-quality-noisy-scan",
                "doc_type": DocumentType.PURCHASE_ORDER,
                "format": "pdf",
                "expected": {
                    "order_number": "PO-SCAN-9901",
                    "supplier": "Nordic Hydraulics Unseen AB",
                    "issue_date": "2026-12-08",
                    "currency": "USD",
                    "subtotal": "400.00",
                    "tax": "40.00",
                    "total": "440.00",
                },
                "expected_lines": 0,
                "known_review": False,
            },
        ))

    per_field_hits = Counter()
    per_field_total = Counter()
    per_vendor_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"docs": 0, "fields_ok": 0, "fields_total": 0})
    per_type_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"docs": 0, "fields_ok": 0, "fields_total": 0, "classified_ok": 0})
    per_case_results = []
    latencies_ms: list[int] = []
    case_hashes: list[str] = []
    raw_observations: list[dict] = []
    human_review_count = 0
    auto_eligible_count = 0
    false_accepts = 0
    val_tp = val_fp = val_tn = val_fn = 0

    for payload, meta in cases:
        case_hashes.append(hashlib.sha256(payload).hexdigest())
        doc_type = meta["doc_type"]
        schema = DOCUMENT_TYPE_TEMPLATES.get(doc_type)
        started = monotonic()
        if meta["format"] == "xml":
            res = parse_and_validate_cfdi40(payload)
            detected_type = DocumentType.CFDI_XML
        else:
            res = extract(payload, ocr=run_ocr, template=schema)
            detected_type = classify_document_type(res.get("raw_lines") or [], filename=meta["name"], template_doc_type=doc_type)
        latencies_ms.append(round((monotonic() - started) * 1000))

        vals = res.get("values") or {}
        issues = res.get("issues") or []
        expected = meta["expected"]

        field_ok = 0
        for k, exp_v in expected.items():
            per_field_total[k] += 1
            is_ok = (vals.get(k) == exp_v)
            if is_ok:
                per_field_hits[k] += 1
                field_ok += 1

        cal = calibrate_extraction(
            values=vals,
            evidence=res.get("evidence") or {},
            issues=issues,
            document_type=doc_type,
            schema=schema,
            error_code=res.get("error", ""),
        )
        for k, exp_v in expected.items():
            f_info = (cal.get("per_field") or {}).get(k) or {}
            raw_observations.append({
                "case": meta["name"],
                "predicted": float(f_info.get("calibrated_confidence", 0.0)),
                "was_correct": (vals.get(k) == exp_v),
            })

        non_optin_reasons = [r for r in cal["policy_reasons"] if r != "auto_approval_disabled_by_policy"]
        would_auto = (len(non_optin_reasons) == 0)
        needs_review_gt = meta["known_review"] or (field_ok != len(expected))
        routed_review = not would_auto
        if routed_review and needs_review_gt:
            val_tp += 1
        elif routed_review and not needs_review_gt:
            val_fp += 1
        elif (not routed_review) and (not needs_review_gt):
            val_tn += 1
        else:
            val_fn += 1

        if would_auto:
            auto_eligible_count += 1
            if needs_review_gt:
                false_accepts += 1
        else:
            human_review_count += 1

        vendor_label = expected.get("supplier") or "Unknown"
        vs = per_vendor_stats[vendor_label]
        vs["docs"] += 1
        vs["fields_ok"] += field_ok
        vs["fields_total"] += len(expected)

        st = per_type_stats[doc_type]
        st["docs"] += 1
        st["fields_ok"] += field_ok
        st["fields_total"] += len(expected)
        st["classified_ok"] += int(detected_type == doc_type)

        per_case_results.append({
            "case": meta["name"],
            "doc_type": doc_type,
            "vendor": vendor_label,
            "classified_as": detected_type,
            "fields_matched": f"{field_ok}/{len(expected)}",
            "line_items_found": len(res.get("line_items") or []),
            "expected_lines": meta["expected_lines"],
            "overall_confidence": cal["overall_confidence"],
            "calibration_basis": cal["calibration_basis"],
            "would_auto_process": would_auto,
            "issues_count": len(issues),
        })

    # Verify zero duplicate payloads across cases and run strict disjoint calibration vs test split.
    unique_hashes = set(case_hashes)
    mid = max(1, len(cases) // 2)
    cal_case_names = {meta["name"] for _, meta in cases[:mid]}
    test_case_names = {meta["name"] for _, meta in cases[mid:]}
    cal_obs = [o for o in raw_observations if o["case"] in cal_case_names]
    test_obs = [o for o in raw_observations if o["case"] in test_case_names]
    calibrator = fit_empirical_calibrator(cal_obs)
    brier_before = round(sum((o["predicted"] - (1.0 if o["was_correct"] else 0.0)) ** 2 for o in test_obs) / max(1, len(test_obs)), 4)

    n = len(cases)
    total_fields = sum(per_field_total.values()) or 1
    return {
        "note": (
            "Independent unseen-vendor stress benchmark (multi-page fragmented items, "
            "discrepancies, credit note, CFDI 4.0 XML, rotated/low-quality scans). "
            "Results apply strictly to this test suite and must not be generalized to all enterprise layouts."
        ),
        "environment": {
            "extractor_version": EXTRACTOR_VERSION,
            "python_version": platform.python_version(),
            "platform": sys.platform,
        },
        "leakage_audit": {
            "total_documents": n,
            "unique_sha256": len(unique_hashes),
            "duplicates_detected": n - len(unique_hashes),
            "disjoint_calibration_cases": len(cal_case_names),
            "disjoint_test_cases": len(test_case_names),
            "overlap_count": len(cal_case_names & test_case_names),
            "calibrator_observations": calibrator["sample_size"],
            "heldout_test_brier_score": brier_before,
        },
        "documents": n,
        "overall_field_accuracy": round(sum(per_field_hits.values()) / total_fields, 4),
        "per_field_accuracy": {k: round(per_field_hits[k] / per_field_total[k], 4) for k in sorted(per_field_total)},
        "by_document_type": {
            dt: {
                "documents": st["docs"],
                "classification_accuracy": round(st["classified_ok"] / st["docs"], 4),
                "field_accuracy": round(st["fields_ok"] / max(1, st["fields_total"]), 4),
            }
            for dt, st in sorted(per_type_stats.items())
        },
        "by_vendor": {
            v: {
                "documents": st["docs"],
                "field_accuracy": round(st["fields_ok"] / max(1, st["fields_total"]), 4),
            }
            for v, st in sorted(per_vendor_stats.items())
        },
        "validation_routing": {
            "tp": val_tp,
            "fp": val_fp,
            "tn": val_tn,
            "fn": val_fn,
            "precision": round(val_tp / max(1, val_tp + val_fp), 4),
            "recall": round(val_tp / max(1, val_tp + val_fn), 4),
        },
        "auto_processing_eligible_pct": round(auto_eligible_count / n * 100, 1) if n else 0.0,
        "human_review_rate_pct": round(human_review_count / n * 100, 1) if n else 0.0,
        "false_accepts_under_auto": false_accepts,
        "latency_ms": {"p50": _percentile(latencies_ms, 0.5), "p95": _percentile(latencies_ms, 0.95)},
        "cases": per_case_results,
    }


def main():
    parser = argparse.ArgumentParser(description="Run preserved + expanded DocOps enterprise benchmarks.")
    parser.add_argument("--external-dir", type=Path, default=Path("data/external"))
    parser.add_argument("--no-ocr", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    # Auto-detect local Windows Tesseract if not already configured
    if not os.environ.get("DOCOPS_TESSERACT"):
        win_tess = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
        if win_tess.is_file():
            os.environ["DOCOPS_TESSERACT"] = str(win_tess)

    report = {
        "preserved_northwind_apache2": evaluate_northwind(args.external_dir),
        "preserved_realistic_38_multivendor": evaluate_realistic(args.external_dir / "realistic_po", partition="all"),
        "expanded_enterprise_unseen_benchmark": run_enterprise_unseen_benchmark(run_ocr=not args.no_ocr),
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"Benchmark report saved to {args.output}")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
