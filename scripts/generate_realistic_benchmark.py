"""Generate a realistic multi-vendor Purchase Order evaluation benchmark.

Covers 7 distinct real-world B2B PO layouts (ERP 2-column, stacked colon-less,
Spanish Mexican OC with IVA 16%, European VAT with comma decimals, multi-page
POs with 14+ line items, inline-currency symbol-only POs, and defect edge cases)
with full header + line-item ground truth for rigorous evaluation.
"""

import argparse
import hashlib
import io
import json
import random
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen.canvas import Canvas

CENT = Decimal("0.01")
SEED = 20261216

SUPPLIERS_EN = (
    "Apex Industrial Components LLC",
    "Meridian Precision Supply Inc.",
    "Northstar Logistics & Hardware",
    "Redwood Electronics Corp.",
    "Summit Automation Systems",
)
SUPPLIERS_ES = (
    "Suministros Industriales del Norte S.A. de C.V.",
    "Tecnología y Equipos del Bajío S. de R.L.",
    "Aceros y Herramientas Monterrey S.A.",
    "Distribuidora Comercial Azteca S.A. de C.V.",
)
ITEMS_EN = (
    ("SKU-104", "Industrial Pressure Sensor 24V", Decimal("145.00")),
    ("SKU-209", "Stainless Steel Flange DN50", Decimal("38.50")),
    ("SKU-312", "PLC Analog Input Module 8-Ch", Decimal("420.00")),
    ("SKU-418", "Shielded Control Cable 100m Roll", Decimal("89.90")),
    ("SKU-522", "Hydraulic Quick Coupler Set", Decimal("64.25")),
    ("SKU-631", "LED High-Bay Luminaire 150W", Decimal("112.00")),
    ("SKU-745", "DIN Rail Power Supply 24V 10A", Decimal("76.50")),
    ("SKU-859", "Pneumatic Solenoid Valve 5/2", Decimal("53.40")),
)
ITEMS_ES = (
    ("REF-101", "Sensor de presion industrial 24V", Decimal("1850.00")),
    ("REF-205", "Valvula solenoide neumatica 1/2", Decimal("640.50")),
    ("REF-310", "Cable blindado de control 50m", Decimal("1120.00")),
    ("REF-415", "Fuente de poder riel DIN 24V", Decimal("980.00")),
    ("REF-520", "Brida de acero inoxidable DN50", Decimal("425.75")),
    ("REF-630", "Modulo de entradas analogicas", Decimal("4350.00")),
)


def fmt_money(val: Decimal, european: bool = False) -> str:
    s = f"{val:,.2f}"
    if european:
        return s.replace(",", "_").replace(".", ",").replace("_", ".")
    return s


def build_items(rng: random.Random, language: str, count: int, defect: str = ""):
    pool = ITEMS_ES if language == "es" else ITEMS_EN
    chosen = [rng.choice(pool) for _ in range(count)]
    lines = []
    subtotal = Decimal("0.00")
    for idx, (sku, desc, unit_price) in enumerate(chosen, start=1):
        qty = rng.randint(1, 12)
        line_total = (Decimal(qty) * unit_price).quantize(CENT, rounding=ROUND_HALF_UP)
        if defect == "line_math" and idx == 1:
            line_total = (line_total + Decimal("15.00")).quantize(CENT)
        subtotal += line_total
        lines.append({
            "sku": f"{sku}-{idx}",
            "description": desc,
            "quantity": f"{Decimal(qty):.2f}",
            "unit_price": f"{unit_price:.2f}",
            "line_total": f"{line_total:.2f}",
        })
    return lines, subtotal.quantize(CENT)


def render_erp_two_column(doc: dict) -> bytes:
    """Layout A: Realistic ERP 2-column header (no colons on some labels) + table."""
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=letter, invariant=1)
    w, h = letter
    c.setFont("Helvetica-Bold", 18)
    c.drawString(40, h - 50, "PURCHASE ORDER")
    c.setFont("Helvetica", 10)
    # Two-column header on the same horizontal line!
    c.drawString(40, h - 80, f"PO # {doc['expected']['order_number']}")
    c.drawString(340, h - 80, f"Order Date: {doc['display_date']}")
    c.drawString(40, h - 98, f"Vendor: {doc['expected']['supplier']}")
    c.drawString(340, h - 98, f"Currency: {doc['expected']['currency']}")

    y = h - 140
    c.setFillColor(colors.HexColor("#e5e7eb"))
    c.rect(40, y - 4, w - 80, 18, fill=1, stroke=0)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(45, y, "Item")
    c.drawString(115, y, "Description")
    c.drawRightString(390, y, "Qty")
    c.drawRightString(470, y, "Unit Price")
    c.drawRightString(560, y, "Line Total")
    y -= 20
    c.setFont("Helvetica", 9)
    for item in doc["expected_items"]:
        c.drawString(45, y, item["sku"])
        c.drawString(115, y, item["description"])
        c.drawRightString(390, y, str(int(Decimal(item["quantity"]))))
        c.drawRightString(470, y, f"${fmt_money(Decimal(item['unit_price']))}")
        c.drawRightString(560, y, f"${fmt_money(Decimal(item['line_total']))}")
        y -= 16

    y -= 16
    c.line(360, y + 10, 565, y + 10)
    c.setFont("Helvetica", 10)
    c.drawString(370, y, "Subtotal")
    c.drawRightString(560, y, f"${fmt_money(Decimal(doc['display_subtotal']))}")
    y -= 16
    c.drawString(370, y, "Sales Tax (8%)")
    c.drawRightString(560, y, f"${fmt_money(Decimal(doc['display_tax']))}")
    y -= 18
    c.setFont("Helvetica-Bold", 11)
    c.drawString(370, y, "Grand Total")
    c.drawRightString(560, y, f"${fmt_money(Decimal(doc['display_total']))}")
    c.showPage()
    c.save()
    return buf.getvalue()


def render_stacked_colonless(doc: dict) -> bytes:
    """Layout B: Stacked uppercase labels without colons (modern SaaS PO)."""
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=letter, invariant=1)
    w, h = letter
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, h - 50, "ORDER SUMMARY")

    # Stacked header columns
    c.setFont("Helvetica-Bold", 8)
    c.drawString(40, h - 80, "PURCHASE ORDER NO.")
    c.drawString(220, h - 80, "ISSUE DATE")
    c.drawString(380, h - 80, "CURRENCY")
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 95, doc["expected"]["order_number"])
    c.drawString(220, h - 95, doc["display_date"])
    c.drawString(380, h - 95, doc["expected"]["currency"])

    c.setFont("Helvetica-Bold", 8)
    c.drawString(40, h - 122, "SUPPLIER")
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 137, doc["expected"]["supplier"])

    y = h - 175
    c.setFont("Helvetica-Bold", 9)
    c.drawString(40, y, "SKU")
    c.drawString(115, y, "Product Description")
    c.drawRightString(390, y, "Quantity")
    c.drawRightString(475, y, "Unit Price")
    c.drawRightString(565, y, "Amount")
    c.line(40, y - 4, 565, y - 4)
    y -= 18
    c.setFont("Helvetica", 9)
    for item in doc["expected_items"]:
        c.drawString(40, y, item["sku"])
        c.drawString(115, y, item["description"])
        c.drawRightString(390, y, str(int(Decimal(item["quantity"]))))
        c.drawRightString(475, y, fmt_money(Decimal(item["unit_price"])))
        c.drawRightString(565, y, fmt_money(Decimal(item["line_total"])))
        y -= 16

    y -= 14
    c.setFont("Helvetica", 10)
    c.drawString(380, y, f"Subtotal: {fmt_money(Decimal(doc['display_subtotal']))}")
    y -= 16
    c.drawString(380, y, f"Tax: {fmt_money(Decimal(doc['display_tax']))}")
    y -= 16
    c.setFont("Helvetica-Bold", 10)
    c.drawString(380, y, f"Total: {fmt_money(Decimal(doc['display_total']))}")
    c.showPage()
    c.save()
    return buf.getvalue()


def render_spanish_oc(doc: dict) -> bytes:
    """Layout C: Spanish / Mexican Orden de Compra with IVA 16% and MXN."""
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=letter, invariant=1)
    w, h = letter
    c.setFont("Helvetica-Bold", 17)
    c.drawString(40, h - 50, "ORDEN DE COMPRA")
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 80, f"Folio OC: {doc['expected']['order_number']}")
    c.drawString(320, h - 80, f"Fecha de emision: {doc['display_date']}")
    c.drawString(40, h - 98, f"Proveedor: {doc['expected']['supplier']}")
    c.drawString(320, h - 98, "Moneda: Pesos mexicanos")

    y = h - 140
    c.setFont("Helvetica-Bold", 9)
    c.drawString(40, y, "Clave")
    c.drawString(110, y, "Descripcion")
    c.drawRightString(385, y, "Cant.")
    c.drawRightString(470, y, "P. Unitario")
    c.drawRightString(565, y, "Importe")
    c.line(40, y - 4, 565, y - 4)
    y -= 18
    c.setFont("Helvetica", 9)
    for item in doc["expected_items"]:
        c.drawString(40, y, item["sku"])
        c.drawString(110, y, item["description"])
        c.drawRightString(385, y, str(int(Decimal(item["quantity"]))))
        c.drawRightString(470, y, f"${fmt_money(Decimal(item['unit_price']))}")
        c.drawRightString(565, y, f"${fmt_money(Decimal(item['line_total']))}")
        y -= 16

    y -= 16
    c.setFont("Helvetica", 10)
    c.drawString(360, y, "Subtotal")
    c.drawRightString(565, y, f"${fmt_money(Decimal(doc['display_subtotal']))}")
    y -= 16
    c.drawString(360, y, "IVA 16%")
    c.drawRightString(565, y, f"${fmt_money(Decimal(doc['display_tax']))}")
    y -= 18
    c.setFont("Helvetica-Bold", 11)
    c.drawString(360, y, "Total a pagar")
    c.drawRightString(565, y, f"${fmt_money(Decimal(doc['display_total']))}")
    c.showPage()
    c.save()
    return buf.getvalue()


def render_european_vat(doc: dict) -> bytes:
    """Layout D: European EUR PO with comma decimal separators and inline currency."""
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=letter, invariant=1)
    w, h = letter
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, h - 50, "PURCHASE ORDER")
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 80, f"Order No. {doc['expected']['order_number']}")
    c.drawString(340, h - 80, f"Date: {doc['display_date']}")
    c.drawString(40, h - 98, f"Supplier: {doc['expected']['supplier']}")

    y = h - 140
    c.setFont("Helvetica-Bold", 9)
    c.drawString(40, y, "Ref")
    c.drawString(115, y, "Description")
    c.drawRightString(390, y, "Qty")
    c.drawRightString(475, y, "Unit Price")
    c.drawRightString(565, y, "Total")
    c.line(40, y - 4, 565, y - 4)
    y -= 18
    c.setFont("Helvetica", 9)
    for item in doc["expected_items"]:
        c.drawString(40, y, item["sku"])
        c.drawString(115, y, item["description"])
        c.drawRightString(390, y, str(int(Decimal(item["quantity"]))))
        c.drawRightString(475, y, f"EUR {fmt_money(Decimal(item['unit_price']), european=True)}")
        c.drawRightString(565, y, f"EUR {fmt_money(Decimal(item['line_total']), european=True)}")
        y -= 16

    y -= 16
    c.setFont("Helvetica", 10)
    c.drawString(355, y, "Net Amount")
    c.drawRightString(565, y, f"EUR {fmt_money(Decimal(doc['display_subtotal']), european=True)}")
    y -= 16
    c.drawString(355, y, "VAT 21%")
    c.drawRightString(565, y, f"EUR {fmt_money(Decimal(doc['display_tax']), european=True)}")
    y -= 18
    c.setFont("Helvetica-Bold", 11)
    c.drawString(355, y, "Total Due")
    c.drawRightString(565, y, f"EUR {fmt_money(Decimal(doc['display_total']), european=True)}")
    c.showPage()
    c.save()
    return buf.getvalue()


def render_multipage(doc: dict) -> bytes:
    """Layout E: 2-page PO with 14 line items spanning pages, totals on page 2."""
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=letter, invariant=1)
    w, h = letter
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, h - 50, "PURCHASE ORDER (MULTI-PAGE)")
    c.setFont("Helvetica", 10)
    c.drawString(40, h - 78, f"PO Number: {doc['expected']['order_number']}")
    c.drawString(330, h - 78, f"Order Date: {doc['display_date']}")
    c.drawString(40, h - 96, f"Vendor Name: {doc['expected']['supplier']}")
    c.drawString(330, h - 96, f"Currency: {doc['expected']['currency']}")

    def draw_header(y_pos):
        c.setFont("Helvetica-Bold", 9)
        c.drawString(40, y_pos, "Item")
        c.drawString(115, y_pos, "Description")
        c.drawRightString(390, y_pos, "Qty")
        c.drawRightString(475, y_pos, "Unit Price")
        c.drawRightString(565, y_pos, "Line Total")
        c.line(40, y_pos - 4, 565, y_pos - 4)
        return y_pos - 18

    y = draw_header(h - 135)
    c.setFont("Helvetica", 9)
    for idx, item in enumerate(doc["expected_items"]):
        if idx == 8:
            c.showPage()
            y = draw_header(h - 60)
            c.setFont("Helvetica", 9)
        c.drawString(40, y, item["sku"])
        c.drawString(115, y, item["description"])
        c.drawRightString(390, y, str(int(Decimal(item["quantity"]))))
        c.drawRightString(475, y, f"${fmt_money(Decimal(item['unit_price']))}")
        c.drawRightString(565, y, f"${fmt_money(Decimal(item['line_total']))}")
        y -= 18

    y -= 20
    c.setFont("Helvetica", 10)
    c.drawString(370, y, "Subtotal")
    c.drawRightString(565, y, f"${fmt_money(Decimal(doc['display_subtotal']))}")
    y -= 16
    c.drawString(370, y, "Tax")
    c.drawRightString(565, y, f"${fmt_money(Decimal(doc['display_tax']))}")
    y -= 18
    c.setFont("Helvetica-Bold", 11)
    c.drawString(370, y, "Total")
    c.drawRightString(565, y, f"${fmt_money(Decimal(doc['display_total']))}")
    c.showPage()
    c.save()
    return buf.getvalue()


def generate_benchmark(output_dir: Path, seed: int = SEED) -> list[dict]:
    output_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    layouts = [
        ("erp_two_column", "en", "USD", Decimal("0.08"), render_erp_two_column, 4, ""),
        ("stacked_colonless", "en", "USD", Decimal("0.10"), render_stacked_colonless, 3, ""),
        ("spanish_oc", "es", "MXN", Decimal("0.16"), render_spanish_oc, 4, ""),
        ("european_vat", "en", "EUR", Decimal("0.21"), render_european_vat, 3, ""),
        ("multipage_erp", "en", "USD", Decimal("0.08"), render_multipage, 14, ""),
        ("defect_inconsistent_total", "en", "USD", Decimal("0.08"), render_erp_two_column, 3, "total_mismatch"),
        ("defect_line_math", "en", "USD", Decimal("0.08"), render_erp_two_column, 3, "line_math"),
    ]
    manifest = []
    idx = 0
    for layout_name, lang, currency, tax_rate, renderer, n_items, defect in layouts:
        copies = 6 if not defect else 4
        for copy in range(copies):
            idx += 1
            po_num = f"PO-2026-{idx:04d}"
            issue_dt = date(2026, 1, 10) + timedelta(days=idx * 5)
            supplier = rng.choice(SUPPLIERS_ES if lang == "es" else SUPPLIERS_EN)
            items, subtotal = build_items(rng, lang, n_items, defect=defect)
            tax = (subtotal * tax_rate).quantize(CENT, rounding=ROUND_HALF_UP)
            total = (subtotal + tax).quantize(CENT, rounding=ROUND_HALF_UP)
            display_total = (total + Decimal("25.00")) if defect == "total_mismatch" else total

            if lang == "es":
                months = ("enero", "febrero", "marzo", "abril", "mayo", "junio",
                          "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")
                display_date = f"{issue_dt.day} de {months[issue_dt.month - 1]} de {issue_dt.year}"
            elif layout_name == "european_vat":
                display_date = issue_dt.strftime("%d/%m/%Y")
            else:
                display_date = issue_dt.isoformat()

            doc = {
                "id": f"real-{idx:03d}-{layout_name}",
                "file": f"real-{idx:03d}-{layout_name}.pdf",
                "layout": layout_name,
                "language": lang,
                "partition": "holdout" if copy >= copies // 2 else "validation",
                "known_review": bool(defect),
                "defect": defect,
                "display_date": display_date,
                "display_subtotal": f"{subtotal:.2f}",
                "display_tax": f"{tax:.2f}",
                "display_total": f"{display_total:.2f}",
                "expected": {
                    "order_number": po_num,
                    "supplier": supplier,
                    "issue_date": issue_dt.isoformat(),
                    "currency": currency,
                    "subtotal": f"{subtotal:.2f}",
                    "tax": f"{tax:.2f}",
                    "total": f"{display_total:.2f}",
                },
                "expected_items": items,
            }
            pdf_bytes = renderer(doc)
            (output_dir / doc["file"]).write_bytes(pdf_bytes)
            doc["sha256"] = hashlib.sha256(pdf_bytes).hexdigest()
            manifest.append(doc)

    (output_dir / "manifest.json").write_text(
        json.dumps({"seed": seed, "count": len(manifest), "documents": manifest}, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate realistic multi-vendor PO benchmark.")
    parser.add_argument("--output", type=Path, default=Path("data/external/realistic_po"))
    args = parser.parse_args()
    docs = generate_benchmark(args.output)
    print(f"Generated {len(docs)} realistic POs in {args.output}")
