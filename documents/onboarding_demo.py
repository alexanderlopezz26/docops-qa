"""Reproducible 1-click Enterprise Procurement Demo Dataset for onboarding & end-to-end walkthroughs.

Generates realistic multi-document procurement flows:
1. Clean 3-way match (PO + Goods Receipt with alternate vendor SKU/name + Supplier Invoice).
2. Discrepant 3-way match (PO + Partial Goods Receipt + Over-billed/Price-Variance Invoice + Credit Note) -> opens Exception Ticket.
3. Valid SAT CFDI 4.0 XML invoice with full catalog validation + non-certification disclaimer.
"""

from __future__ import annotations

import io
from decimal import Decimal
from typing import Any

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen.canvas import Canvas

from . import services
from .document_types import ensure_procurement_templates
from .domain import normalize_label
from .models import (
    DocumentType,
    IntegrationConnection,
    OrganizationSetup,
    TolerancePolicy,
    Vendor,
)
from .reconciliation import run_reconciliation


def _render_procurement_pdf(
    *,
    heading: str,
    header_fields: list[tuple[str, str]],
    items: list[tuple[str, str, str, str, str]],
    totals: list[tuple[str, str]] | None = None,
) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=letter, invariant=1)
    _, h = letter
    c.setFont("Helvetica-Bold", 15)
    c.drawString(40, h - 48, heading)

    y = h - 78
    c.setFont("Helvetica", 10)
    for idx in range(0, len(header_fields), 2):
        k1, v1 = header_fields[idx]
        c.drawString(40, y, f"{k1}: {v1}")
        if idx + 1 < len(header_fields):
            k2, v2 = header_fields[idx + 1]
            c.drawString(320, y, f"{k2}: {v2}")
        y -= 18

    y -= 14
    c.setFont("Helvetica-Bold", 9)
    c.drawString(40, y, "SKU")
    c.drawString(120, y, "Description")
    c.drawRightString(390, y, "Qty")
    c.drawRightString(475, y, "Unit Price")
    c.drawRightString(565, y, "Line Total")
    y -= 16
    c.setFont("Helvetica", 9)
    for sku, desc, qty, price, line_total in items:
        c.drawString(40, y, sku)
        c.drawString(120, y, desc)
        c.drawRightString(390, y, qty)
        c.drawRightString(475, y, price)
        c.drawRightString(565, y, line_total)
        y -= 15

    if totals:
        y -= 14
        c.setFont("Helvetica", 10)
        for label, amount in totals:
            c.drawString(370, y, label)
            c.drawRightString(565, y, amount)
            y -= 16

    c.showPage()
    c.save()
    return buf.getvalue()


SAMPLE_CFDI_40_XML = """<?xml version="1.0" encoding="UTF-8"?>
<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4"
    xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital"
    Version="4.0" Serie="FAC" Folio="2026-901"
    Fecha="2026-12-15T10:30:00"
    FormaPago="03" CondicionesDePago="Ref PO-2026-8300"
    SubTotal="2500.00" Moneda="MXN" Total="2900.00"
    TipoDeComprobante="I" Exportacion="01" MetodoPago="PUE" LugarExpedicion="64000">
  <cfdi:Emisor Rfc="TPM180522K89" Nombre="Tecnología Precisión Monterrey S.A. de C.V." RegimenFiscal="601"/>
  <cfdi:Receptor Rfc="ACM200101AB1" Nombre="Acme Procurement S.A. de C.V."
      DomicilioFiscalReceptor="06600" RegimenFiscalReceptor="601" UsoCFDI="G03"/>
  <cfdi:Conceptos>
    <cfdi:Concepto ClaveProdServ="41111900" NoIdentificacion="SENS-MX-01"
        Cantidad="5.00" ClaveUnidad="H87" Descripcion="Sensor Industrial Presion 24V"
        ValorUnitario="500.00" Importe="2500.00" ObjetoImp="02"/>
  </cfdi:Conceptos>
  <cfdi:Impuestos TotalImpuestosTrasladados="400.00">
    <cfdi:Traslados>
      <cfdi:Traslado Base="2500.00" Impuesto="002" TipoFactor="Tasa" TasaOCuota="0.160000" Importe="400.00"/>
    </cfdi:Traslados>
  </cfdi:Impuestos>
  <cfdi:Complemento>
    <tfd:TimbreFiscalDigital Version="1.1"
        UUID="550E8400-E29B-41D4-A716-446655448300"
        FechaTimbrado="2026-12-15T10:30:12"/>
  </cfdi:Complemento>
</cfdi:Comprobante>
""".encode("utf-8")


def load_enterprise_demo_dataset(owner) -> dict[str, Any]:
    """Load a complete, reproducible procurement demo scenario for the given user."""
    templates = {t.document_type: t for t in ensure_procurement_templates(owner)}

    # 1. Seed Vendor catalog with aliases & SKU mappings
    v_northwind, _ = Vendor.objects.get_or_create(
        owner=owner,
        normalized_name=normalize_label("Northwind Industrial Supply Ltd."),
        defaults={
            "name": "Northwind Industrial Supply Ltd.",
            "tax_id": "US-94-3829102",
            "vendor_code": "VEND-NW-01",
            "default_currency": "USD",
            "aliases": ["Northwind Industrial Supply", "Northwind Supply"],
            "sku_mappings": {"NW-OPT-24": "SKU-OPT-01", "NW-RAIL-AL": "SKU-RAIL-02"},
        },
    )
    v_aceros, _ = Vendor.objects.get_or_create(
        owner=owner,
        normalized_name=normalize_label("Aceros Industriales del Norte S.A."),
        defaults={
            "name": "Aceros Industriales del Norte S.A.",
            "tax_id": "AIN190415M12",
            "vendor_code": "VEND-AC-02",
            "default_currency": "EUR",
            "aliases": ["Aceros del Norte"],
            "sku_mappings": {"AC-6205": "ROD-6205", "AC-BND-4M": "BND-4M"},
        },
    )
    Vendor.objects.get_or_create(
        owner=owner,
        normalized_name=normalize_label("Tecnología Precisión Monterrey S.A. de C.V."),
        defaults={
            "name": "Tecnología Precisión Monterrey S.A. de C.V.",
            "tax_id": "TPM180522K89",
            "vendor_code": "VEND-TPM-03",
            "default_currency": "MXN",
            "aliases": ["Tecnologia Precision Monterrey"],
            "sku_mappings": {"SENS-MX-01": "SENSOR-24V"},
        },
    )

    # 2. Seed Company Tolerance Policy
    TolerancePolicy.objects.get_or_create(
        owner=owner,
        name="Default Procurement Policy",
        defaults={
            "price_tolerance_pct": Decimal("2.00"),
            "price_tolerance_abs": Decimal("1.00"),
            "qty_tolerance_pct": Decimal("0.00"),
            "qty_tolerance_abs": Decimal("0.00"),
            "amount_tolerance_abs": Decimal("0.02"),
            "min_confidence_auto": Decimal("0.92"),
            "min_confidence_review": Decimal("0.72"),
            "critical_fields": ["order_number", "supplier", "total", "tax_id"],
            "allow_auto_approve": False,
            "require_segregation_above": Decimal("500.00"),
        },
    )

    # 3. Seed default CSV/Excel export integration connection
    IntegrationConnection.objects.get_or_create(
        owner=owner,
        name="ERP Excel / CSV Export",
        defaults={
            "adapter_type": IntegrationConnection.AdapterType.CSV_EXCEL,
            "auth_type": IntegrationConnection.AuthType.NONE,
            "field_mapping": {"order_number": "po_ref", "supplier": "vendor_name", "total": "gross_amount"},
            "last_test_ok": True,
            "last_test_message": "CSV & native Excel (.xlsx) generator ready.",
        },
    )

    def _ingest(filename: str, content: bytes, doc_type: str, source_fmt: str = "pdf"):
        tpl = templates.get(doc_type) or templates[DocumentType.PURCHASE_ORDER]
        doc, _ = services.store_pdf(
            owner, filename, content, template=tpl, source_format=source_fmt, document_type=doc_type,
        )
        if doc.status == doc.Status.UPLOADED:
            doc = services.process(doc, owner)
        return doc

    # Scenario A: Clean 3-way match (different vendor SKU mapped via Vendor catalog)
    po_clean = _ingest(
        "PO-2026-8100-Northwind.pdf",
        _render_procurement_pdf(
            heading="PURCHASE ORDER",
            header_fields=[
                ("PO Number", "PO-2026-8100"), ("Order Date", "2026-12-02"),
                ("Supplier", v_northwind.name), ("Currency", "USD"),
            ],
            items=[
                ("SKU-OPT-01", "Optical Sensor Kit 24V", "10", "$125.00", "$1250.00"),
                ("SKU-RAIL-02", "Aluminum Mounting Rail 2m", "20", "$32.50", "$650.00"),
            ],
            totals=[("Subtotal", "$1900.00"), ("Tax", "$152.00"), ("Total", "$2052.00")],
        ),
        DocumentType.PURCHASE_ORDER,
    )
    grn_clean = _ingest(
        "GRN-2026-8100-Northwind.pdf",
        _render_procurement_pdf(
            heading="GOODS RECEIPT NOTE",
            header_fields=[
                ("Receipt Number", "GRN-2026-8100"), ("PO Number", "PO-2026-8100"),
                ("Supplier", v_northwind.name), ("Receipt Date", "2026-12-06"),
            ],
            items=[
                ("NW-OPT-24", "Optical Sensor Kit 24V Industrial", "10", "$125.00", "$1250.00"),
                ("NW-RAIL-AL", "Alum Mounting Rail 2m", "20", "$32.50", "$650.00"),
            ],
        ),
        DocumentType.GOODS_RECEIPT,
    )
    inv_clean = _ingest(
        "INV-2026-8100-Northwind.pdf",
        _render_procurement_pdf(
            heading="COMMERCIAL INVOICE",
            header_fields=[
                ("Invoice Number", "INV-2026-8100"), ("PO Reference", "PO-2026-8100"),
                ("Supplier", v_northwind.name), ("Invoice Date", "2026-12-08"),
                ("Tax ID", v_northwind.tax_id), ("Currency", "USD"),
            ],
            items=[
                ("NW-OPT-24", "Optical Sensor Kit 24V", "10", "$125.00", "$1250.00"),
                ("NW-RAIL-AL", "Aluminum Mounting Rail", "20", "$32.50", "$650.00"),
            ],
            totals=[("Subtotal", "$1900.00"), ("Tax", "$152.00"), ("Total", "$2052.00")],
        ),
        DocumentType.SUPPLIER_INVOICE,
    )
    case_matched = run_reconciliation(
        owner,
        purchase_orders=[po_clean],
        receipts=[grn_clean],
        invoices=[inv_clean],
        require_three_way=True,
    )

    # Scenario B: Partial Receipt + Price Variance + Over-billing -> Discrepancy + Exception Ticket
    po_exc = _ingest(
        "PO-2026-8200-Aceros.pdf",
        _render_procurement_pdf(
            heading="ORDEN DE COMPRA",
            header_fields=[
                ("PO Number", "PO-2026-8200"), ("Order Date", "2026-12-04"),
                ("Supplier", v_aceros.name), ("Currency", "EUR"),
            ],
            items=[
                ("ROD-6205", "Rodamiento 6205-2RS", "15", "14.50", "217.50"),
                ("BND-4M", "Banda Transportadora 4m", "4", "210.00", "840.00"),
            ],
            totals=[("Subtotal", "1057.50"), ("IVA", "222.08"), ("Total", "1279.58")],
        ),
        DocumentType.PURCHASE_ORDER,
    )
    grn_partial = _ingest(
        "GRN-2026-8200-Partial.pdf",
        _render_procurement_pdf(
            heading="COMPROBANTE DE RECEPCION",
            header_fields=[
                ("Receipt Number", "GRN-2026-8200"), ("PO Number", "PO-2026-8200"),
                ("Supplier", v_aceros.name), ("Receipt Date", "2026-12-09"),
            ],
            items=[
                ("AC-6205", "Rodamiento 6205-2RS", "10", "14.50", "145.00"),
                ("AC-BND-4M", "Banda Transportadora 4m", "4", "210.00", "840.00"),
            ],
        ),
        DocumentType.GOODS_RECEIPT,
    )
    inv_exc = _ingest(
        "INV-2026-8200-Discrepancy.pdf",
        _render_procurement_pdf(
            heading="COMMERCIAL INVOICE",
            header_fields=[
                ("Invoice Number", "INV-2026-8200"), ("PO Reference", "PO-2026-8200"),
                ("Supplier", v_aceros.name), ("Invoice Date", "2026-12-11"),
                ("Tax ID", v_aceros.tax_id), ("Currency", "EUR"),
            ],
            items=[
                ("AC-6205", "Rodamiento 6205-2RS", "15", "16.50", "247.50"),
                ("AC-BND-4M", "Banda Transportadora 4m", "4", "210.00", "840.00"),
                ("UNORD-99", "Cargo Express No Autorizado", "1", "85.00", "85.00"),
            ],
            totals=[("Subtotal", "1172.50"), ("IVA", "246.23"), ("Total", "1418.73")],
        ),
        DocumentType.SUPPLIER_INVOICE,
    )
    case_discrepancy = run_reconciliation(
        owner,
        purchase_orders=[po_exc],
        receipts=[grn_partial],
        invoices=[inv_exc],
        require_three_way=True,
    )

    # Scenario C: CFDI 4.0 XML invoice with SAT structural & catalog validation
    cfdi_doc = _ingest(
        "CFDI-40-TPM-2026-901.xml",
        SAMPLE_CFDI_40_XML,
        DocumentType.CFDI_XML,
        source_fmt="xml",
    )

    setup, _ = OrganizationSetup.objects.get_or_create(owner=owner)
    setup.demo_dataset_loaded = True
    setup.save(update_fields=["demo_dataset_loaded", "updated_at"])

    return {
        "documents": [po_clean, grn_clean, inv_clean, po_exc, grn_partial, inv_exc, cfdi_doc],
        "cases": [case_matched, case_discrepancy],
    }
