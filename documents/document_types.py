"""Generic multi-document procurement coverage and classification.

Keeps core procurement document types (PO, Supplier Invoice, Goods Receipt,
Credit Note, Delivery Note, Account Statement) strictly decoupled from
jurisdiction-specific fiscal validators (e.g. documents.fiscal_mx).
"""

from __future__ import annotations

import re
from typing import Any

from .domain import DEFAULT_TEMPLATE_FIELDS, normalize_label
from .models import DocumentType

# Extended bilingual template blueprints per procurement document type.
DOCUMENT_TYPE_TEMPLATES: dict[str, dict[str, Any]] = {
    DocumentType.PURCHASE_ORDER: {
        "name": "Purchase order",
        "description": "Standard bilingual purchase order with header, totals, and line items.",
        "document_type": DocumentType.PURCHASE_ORDER,
        "fields": DEFAULT_TEMPLATE_FIELDS,
    },
    DocumentType.SUPPLIER_INVOICE: {
        "name": "Supplier invoice",
        "description": "Vendor commercial invoice with PO reference, tax ID, and totals.",
        "document_type": DocumentType.SUPPLIER_INVOICE,
        "fields": [
            {
                "key": "invoice_number",
                "label": "Invoice Number",
                "aliases": [
                    "Invoice Number", "Invoice No", "Invoice #", "Factura", "Folio Fiscal",
                    "No de factura", "Número de factura", "Bill Number", "Bill No", "Inv #",
                ],
                "data_type": "order_number",
                "required": True,
                "position": 0,
            },
            {
                "key": "order_number",
                "label": "PO Reference",
                "aliases": [
                    "PO Number", "PO Reference", "PO #", "Order Reference", "Orden de compra",
                    "Referencia OC", "Purchase Order", "Order No", "Ref PO",
                ],
                "data_type": "order_number",
                "required": False,
                "position": 1,
            },
            {
                "key": "supplier",
                "label": "Supplier",
                "aliases": ["Supplier", "Vendor", "Vendor Name", "Emisor", "Proveedor", "Razón social", "Seller"],
                "data_type": "supplier",
                "required": True,
                "position": 2,
            },
            {
                "key": "tax_id",
                "label": "Tax ID / RFC",
                "aliases": ["Tax ID", "VAT ID", "RFC", "RFC Emisor", "TIN", "NIF", "CIF"],
                "data_type": "identifier",
                "required": False,
                "position": 3,
            },
            {
                "key": "issue_date",
                "label": "Invoice Date",
                "aliases": ["Invoice Date", "Issue Date", "Fecha de emisión", "Fecha", "Dated", "Date"],
                "data_type": "date",
                "required": True,
                "position": 4,
            },
            {
                "key": "currency",
                "label": "Currency",
                "aliases": ["Currency", "Moneda", "Divisa", "ISO Currency"],
                "data_type": "currency",
                "required": True,
                "position": 5,
            },
            {
                "key": "subtotal",
                "label": "Subtotal",
                "aliases": ["Subtotal", "Sub Total", "Net Amount", "Importe antes de impuestos"],
                "data_type": "amount",
                "required": True,
                "position": 6,
            },
            {
                "key": "tax",
                "label": "Tax / IVA",
                "aliases": ["Tax", "VAT", "IVA", "Impuesto", "Sales Tax", "Impuestos"],
                "data_type": "amount",
                "required": True,
                "position": 7,
            },
            {
                "key": "total",
                "label": "Total",
                "aliases": ["Total", "Grand Total", "Amount Due", "Total a pagar", "Importe total", "Balance Due"],
                "data_type": "amount",
                "required": True,
                "position": 8,
            },
        ],
    },
    DocumentType.GOODS_RECEIPT: {
        "name": "Goods receipt (GRN)",
        "description": "Warehouse goods receipt note confirming received quantities against a PO.",
        "document_type": DocumentType.GOODS_RECEIPT,
        "fields": [
            {
                "key": "receipt_number",
                "label": "Receipt Number",
                "aliases": [
                    "Receipt Number", "GRN", "GRN #", "GRN No", "Comprobante de recepción",
                    "Folio de recepción", "Receiving Report", "Receipt ID",
                ],
                "data_type": "order_number",
                "required": True,
                "position": 0,
            },
            {
                "key": "order_number",
                "label": "PO Number",
                "aliases": ["PO Number", "PO #", "Orden de compra", "Purchase Order", "Order Reference", "Ref PO"],
                "data_type": "order_number",
                "required": True,
                "position": 1,
            },
            {
                "key": "supplier",
                "label": "Supplier",
                "aliases": ["Supplier", "Vendor", "Proveedor", "Shipped From", "Remitente"],
                "data_type": "supplier",
                "required": True,
                "position": 2,
            },
            {
                "key": "issue_date",
                "label": "Receipt Date",
                "aliases": ["Receipt Date", "Received Date", "Fecha de recepción", "Fecha", "Date"],
                "data_type": "date",
                "required": True,
                "position": 3,
            },
            {
                "key": "warehouse",
                "label": "Warehouse / Dock",
                "aliases": ["Warehouse", "Almacén", "Dock", "Receiving Location", "Bodega"],
                "data_type": "text",
                "required": False,
                "position": 4,
            },
        ],
    },
    DocumentType.CREDIT_NOTE: {
        "name": "Credit note",
        "description": "Supplier credit memo adjusting billed quantities, returns, or pricing.",
        "document_type": DocumentType.CREDIT_NOTE,
        "fields": [
            {
                "key": "credit_note_number",
                "label": "Credit Note Number",
                "aliases": [
                    "Credit Note", "Credit Note #", "Credit Memo", "Nota de crédito",
                    "Nota de credito", "CN #", "Folio NC",
                ],
                "data_type": "order_number",
                "required": True,
                "position": 0,
            },
            {
                "key": "invoice_number",
                "label": "Original Invoice",
                "aliases": ["Original Invoice", "Related Invoice", "Factura relacionada", "Invoice Ref", "Invoice #"],
                "data_type": "order_number",
                "required": False,
                "position": 1,
            },
            {
                "key": "order_number",
                "label": "PO Reference",
                "aliases": ["PO Number", "PO Reference", "Orden de compra", "PO #"],
                "data_type": "order_number",
                "required": False,
                "position": 2,
            },
            {
                "key": "supplier",
                "label": "Supplier",
                "aliases": ["Supplier", "Vendor", "Proveedor", "Emisor"],
                "data_type": "supplier",
                "required": True,
                "position": 3,
            },
            {
                "key": "issue_date",
                "label": "Issue Date",
                "aliases": ["Issue Date", "Credit Date", "Fecha de emisión", "Fecha", "Date"],
                "data_type": "date",
                "required": True,
                "position": 4,
            },
            {
                "key": "currency",
                "label": "Currency",
                "aliases": ["Currency", "Moneda", "Divisa"],
                "data_type": "currency",
                "required": True,
                "position": 5,
            },
            {
                "key": "subtotal",
                "label": "Subtotal",
                "aliases": ["Subtotal", "Net Credit"],
                "data_type": "amount",
                "required": True,
                "position": 6,
            },
            {
                "key": "tax",
                "label": "Tax / IVA",
                "aliases": ["Tax", "IVA", "VAT"],
                "data_type": "amount",
                "required": True,
                "position": 7,
            },
            {
                "key": "total",
                "label": "Total Credit",
                "aliases": ["Total", "Total Credit", "Importe total", "Crédito total"],
                "data_type": "amount",
                "required": True,
                "position": 8,
            },
        ],
    },
    DocumentType.DELIVERY_NOTE: {
        "name": "Delivery note / Albarán",
        "description": "Carrier delivery note, packing slip, or remisión documenting dispatched goods.",
        "document_type": DocumentType.DELIVERY_NOTE,
        "fields": [
            {
                "key": "delivery_note_number",
                "label": "Delivery Note Number",
                "aliases": [
                    "Delivery Note", "Albarán", "Albaran", "Remisión", "Remision",
                    "Packing Slip", "Packing List", "Delivery #", "DN #",
                ],
                "data_type": "order_number",
                "required": True,
                "position": 0,
            },
            {
                "key": "order_number",
                "label": "PO Number",
                "aliases": ["PO Number", "PO #", "Orden de compra", "Order Reference"],
                "data_type": "order_number",
                "required": True,
                "position": 1,
            },
            {
                "key": "supplier",
                "label": "Supplier",
                "aliases": ["Supplier", "Vendor", "Proveedor", "Consignor"],
                "data_type": "supplier",
                "required": True,
                "position": 2,
            },
            {
                "key": "issue_date",
                "label": "Delivery Date",
                "aliases": ["Delivery Date", "Ship Date", "Fecha de entrega", "Fecha", "Date"],
                "data_type": "date",
                "required": True,
                "position": 3,
            },
            {
                "key": "carrier",
                "label": "Carrier / Tracking",
                "aliases": ["Carrier", "Transportista", "Tracking", "Guía", "Waybill"],
                "data_type": "text",
                "required": False,
                "position": 4,
            },
        ],
    },
    DocumentType.ACCOUNT_STATEMENT: {
        "name": "Supplier account statement",
        "description": "Monthly vendor balance statement for reconciliation of open invoices and payments.",
        "document_type": DocumentType.ACCOUNT_STATEMENT,
        "fields": [
            {
                "key": "order_number",
                "label": "Statement ID",
                "aliases": ["Statement ID", "Statement #", "Estado de cuenta", "Folio", "Reference"],
                "data_type": "order_number",
                "required": True,
                "position": 0,
            },
            {
                "key": "supplier",
                "label": "Supplier",
                "aliases": ["Supplier", "Vendor", "Proveedor", "Account Name"],
                "data_type": "supplier",
                "required": True,
                "position": 1,
            },
            {
                "key": "issue_date",
                "label": "Statement Date",
                "aliases": ["Statement Date", "Cutoff Date", "Fecha de corte", "Fecha", "Date"],
                "data_type": "date",
                "required": True,
                "position": 2,
            },
            {
                "key": "currency",
                "label": "Currency",
                "aliases": ["Currency", "Moneda"],
                "data_type": "currency",
                "required": True,
                "position": 3,
            },
            {
                "key": "opening_balance",
                "label": "Opening Balance",
                "aliases": ["Opening Balance", "Saldo inicial", "Previous Balance"],
                "data_type": "amount",
                "required": False,
                "position": 4,
            },
            {
                "key": "total",
                "label": "Closing Balance / Total Due",
                "aliases": ["Closing Balance", "Ending Balance", "Saldo final", "Total Due", "Balance Due", "Total"],
                "data_type": "amount",
                "required": True,
                "position": 5,
            },
        ],
    },
}

_DOC_TYPE_SIGNALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (DocumentType.CREDIT_NOTE, (
        "credit note", "credit memo", "nota de credito", "nota de crédito", "abono",
    )),
    (DocumentType.GOODS_RECEIPT, (
        "goods receipt", "receiving report", "comprobante de recepcion", "comprobante de recepción",
        "grn", "nota de recepcion", "nota de recepción", "acta de recepcion",
    )),
    (DocumentType.DELIVERY_NOTE, (
        "delivery note", "packing slip", "packing list", "albaran", "albarán",
        "remision", "remisión", "nota de entrega", "guia de remision",
    )),
    (DocumentType.ACCOUNT_STATEMENT, (
        "account statement", "statement of account", "estado de cuenta", "vendor statement",
        "saldo inicial", "opening balance", "closing balance", "saldo final",
    )),
    (DocumentType.SUPPLIER_INVOICE, (
        "commercial invoice", "tax invoice", "supplier invoice", "factura electronica",
        "factura", "comprobante fiscal", "cfdi", "invoice number", "invoice #", "bill to",
    )),
    (DocumentType.PURCHASE_ORDER, (
        "purchase order", "orden de compra", "pedido de compra", "po number", "po #",
    )),
)

_PO_REF_PATTERN = re.compile(r"\b(?:PO|OC|PED)[-_][A-Z0-9]{2,6}(?:[-_][A-Z0-9]{2,8})?\b", re.IGNORECASE)


def classify_document_type(
    lines: list[dict[str, Any]] | None = None,
    *,
    filename: str = "",
    source_format: str = "pdf",
    template_doc_type: str = "",
) -> str:
    """Classify procurement document type from content signals, format, and filename."""
    if source_format == "xml":
        return DocumentType.CFDI_XML

    corpus_parts = [filename]
    for line in (lines or [])[:25]:
        text = line.get("text")
        if text:
            corpus_parts.append(str(text))
    corpus = normalize_label(" ".join(corpus_parts))

    scores: dict[str, int] = {}
    for doc_type, keywords in _DOC_TYPE_SIGNALS:
        hit = sum(1 for kw in keywords if normalize_label(kw) in corpus)
        if hit:
            scores[doc_type] = hit

    if scores:
        # Prefer explicit stronger match; credit note / receipt / delivery beat generic invoice/PO if tied.
        return max(scores.items(), key=lambda pair: pair[1])[0]

    if template_doc_type and template_doc_type in DocumentType.values:
        return template_doc_type
    return DocumentType.PURCHASE_ORDER


def extract_related_po_numbers(
    lines: list[dict[str, Any]] | None = None,
    values: dict[str, Any] | None = None,
) -> list[str]:
    """Extract all distinct PO/OC references from header values and document text.

    Enables many-to-one reconciliation when one invoice consolidates several POs.
    """
    found: list[str] = []
    seen: set[str] = set()

    def _add(code: str) -> None:
        cleaned = code.strip().upper()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            found.append(cleaned)

    vals = values or {}
    for key in ("order_number", "po_reference"):
        raw = str(vals.get(key) or "").strip()
        if not raw:
            continue
        matches = _PO_REF_PATTERN.findall(raw)
        if matches:
            for match in matches:
                _add(match)
        elif key == "order_number" and not raw.upper().startswith(("INV", "FAC", "GRN", "CN", "DN")):
            _add(raw)

    for line in lines or []:
        text = str(line.get("text") or "")
        for match in _PO_REF_PATTERN.findall(text):
            _add(match)

    return found


def ensure_procurement_templates(owner) -> list[Any]:
    """Create reusable default templates for all core procurement document types if missing."""
    from .models import DocumentTemplate, TemplateField
    from .template_services import ensure_default_template

    created = [ensure_default_template(owner)]
    for doc_type, spec in DOCUMENT_TYPE_TEMPLATES.items():
        if doc_type == DocumentType.PURCHASE_ORDER:
            continue
        existing = DocumentTemplate.objects.filter(owner=owner, name=spec["name"]).first()
        if existing is not None:
            created.append(existing)
            continue
        tpl = DocumentTemplate.objects.create(
            owner=owner,
            name=spec["name"],
            description=spec["description"],
            document_type=doc_type,
            ocr_languages=DocumentTemplate.OCRLanguages.BILINGUAL,
            date_order=DocumentTemplate.DateOrder.AUTO,
            is_default=False,
            is_active=True,
        )
        TemplateField.objects.bulk_create([
            TemplateField(template=tpl, **field_spec) for field_spec in spec["fields"]
        ])
        created.append(tpl)
    return created
