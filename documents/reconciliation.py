"""End-to-end 2-way and 3-way procurement document reconciliation engine.

Matches Purchase Orders <-> Goods Receipts <-> Supplier Invoices (including CFDI 4.0)
with line-item fuzzy matching, SKU alias mapping, partial receipts, multi-PO invoices,
hierarchical tolerances, and structured evidence.

INVARIANT: Never declares two documents matched merely because their totals are equal.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from difflib import SequenceMatcher
from typing import Any

from django.db import transaction

from .calibration import resolve_policy
from .domain import CENT, normalize_label
from .models import (
    Document,
    DocumentType,
    ReconciliationCase,
    ReconciliationDiscrepancy,
    Vendor,
)

DEFAULT_PRICE_TOL_PCT = Decimal("2.00")
DEFAULT_PRICE_TOL_ABS = Decimal("1.00")
DEFAULT_QTY_TOL_PCT = Decimal("0.00")
DEFAULT_QTY_TOL_ABS = Decimal("0.00")
DEFAULT_AMOUNT_TOL_ABS = Decimal("0.02")


def _dec(raw: Any, default: Decimal = Decimal("0.00")) -> Decimal:
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return Decimal(str(raw).strip())
    except InvalidOperation:
        return default


def match_vendor(owner, supplier_name: str = "", tax_id: str = "") -> Vendor | None:
    """Resolve supplier against owner's active Vendor catalog by tax_id, normalized name, or alias."""
    if owner is None:
        return None
    norm_tax = (tax_id or "").strip().upper()
    norm_name = normalize_label(supplier_name or "")
    vendors = list(Vendor.objects.filter(owner=owner, is_active=True))
    if not vendors:
        return None

    if norm_tax:
        for v in vendors:
            if v.tax_id and v.tax_id.strip().upper() == norm_tax:
                return v

    if norm_name:
        for v in vendors:
            if v.normalized_name == norm_name:
                return v
            alias_norms = {normalize_label(a) for a in (v.aliases or []) if a}
            if norm_name in alias_norms:
                return v
        # Fuzzy vendor name match (>= 0.86) for minor legal suffix differences (Ltd / S.A. / Inc).
        best_v = None
        best_score = 0.0
        for v in vendors:
            score = SequenceMatcher(None, norm_name, v.normalized_name).ratio()
            if score > best_score:
                best_score = score
                best_v = v
        if best_v is not None and best_score >= 0.86:
            return best_v
    return None


def _canonical_sku(raw_sku: str, vendor: Vendor | None) -> str:
    sku = normalize_label(raw_sku or "").replace(" ", "")
    if not sku:
        return ""
    if vendor and isinstance(vendor.sku_mappings, dict):
        for k, target in vendor.sku_mappings.items():
            if normalize_label(k).replace(" ", "") == sku:
                return normalize_label(str(target)).replace(" ", "")
    return sku


def _product_similarity(
    item_a: dict[str, Any],
    item_b: dict[str, Any],
    vendor: Vendor | None = None,
) -> tuple[float, str]:
    """Return (similarity [0..1], explanation) between two procurement line items."""
    sku_a = _canonical_sku(item_a.get("sku", ""), vendor)
    sku_b = _canonical_sku(item_b.get("sku", ""), vendor)
    if sku_a and sku_b and sku_a == sku_b:
        return 1.0, f"Exact/mapped SKU match ({sku_a})"

    desc_a = normalize_label(item_a.get("description", ""))
    desc_b = normalize_label(item_b.get("description", ""))
    if not desc_a or not desc_b:
        return 0.0, "Missing product description and SKU"

    if desc_a == desc_b:
        return 0.98, "Exact normalized product description match"

    tokens_a = {t for t in desc_a.split() if len(t) > 1}
    tokens_b = {t for t in desc_b.split() if len(t) > 1}
    jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b) if (tokens_a and tokens_b) else 0.0
    seq_ratio = SequenceMatcher(None, desc_a, desc_b).ratio()
    # Weighted combination favors shared technical tokens (model numbers, dimensions) + sequence overlap.
    combined = round(0.55 * jaccard + 0.45 * seq_ratio, 4)
    return combined, f"Fuzzy product match (Jaccard={jaccard:.2f}, Seq={seq_ratio:.2f})"


def _effective_tolerances(owner, vendor: Vendor | None, document_type: str = DocumentType.SUPPLIER_INVOICE) -> dict[str, Decimal]:
    pol = resolve_policy(owner, vendor=vendor, document_type=document_type)
    tols = {
        "price_pct": pol.price_tolerance_pct if pol else DEFAULT_PRICE_TOL_PCT,
        "price_abs": pol.price_tolerance_abs if pol else DEFAULT_PRICE_TOL_ABS,
        "qty_pct": pol.qty_tolerance_pct if pol else DEFAULT_QTY_TOL_PCT,
        "qty_abs": pol.qty_tolerance_abs if pol else DEFAULT_QTY_TOL_ABS,
        "amount_abs": pol.amount_tolerance_abs if pol else DEFAULT_AMOUNT_TOL_ABS,
    }
    if vendor and isinstance(vendor.tolerance_overrides, dict):
        for key in ("price_pct", "price_abs", "qty_pct", "qty_abs", "amount_abs"):
            if key in vendor.tolerance_overrides and vendor.tolerance_overrides[key] not in (None, ""):
                tols[key] = _dec(vendor.tolerance_overrides[key], tols[key])
    return tols


def _detect_duplicate_invoices(owner, invoices: list[Document]) -> list[dict[str, Any]]:
    """Detect duplicate supplier invoices by invoice number, CFDI UUID, or near-duplicate signature."""
    findings = []
    invoice_ids = {inv.pk for inv in invoices}
    other_invoices = Document.objects.filter(
        owner=owner,
        document_type__in=(DocumentType.SUPPLIER_INVOICE, DocumentType.CFDI_XML),
    ).exclude(pk__in=invoice_ids)

    for inv in invoices:
        vals = inv.values or {}
        inv_num = (vals.get("invoice_number") or vals.get("order_number") or "").strip().upper()
        cfdi_uuid = (vals.get("cfdi_uuid") or "").strip().upper()
        supplier_norm = normalize_label(vals.get("supplier") or "")
        total = (vals.get("total") or "").strip()
        issue_date = (vals.get("issue_date") or "").strip()

        for other in other_invoices:
            ov = other.values or {}
            o_uuid = (ov.get("cfdi_uuid") or "").strip().upper()
            o_num = (ov.get("invoice_number") or ov.get("order_number") or "").strip().upper()
            o_sup = normalize_label(ov.get("supplier") or "")
            o_total = (ov.get("total") or "").strip()
            o_date = (ov.get("issue_date") or "").strip()

            if cfdi_uuid and o_uuid and cfdi_uuid == o_uuid:
                findings.append({
                    "code": "duplicate_invoice",
                    "severity": "critical",
                    "field_key": "cfdi_uuid",
                    "expected_value": "Unique CFDI UUID",
                    "actual_value": cfdi_uuid,
                    "variance": "duplicate",
                    "explanation": f"Invoice {inv.source_name} shares CFDI UUID {cfdi_uuid} with existing document {other.source_name}.",
                    "evidence": {"invoice_id": str(inv.pk), "duplicate_of": str(other.pk)},
                })
                break
            if inv_num and o_num and inv_num == o_num and supplier_norm and supplier_norm == o_sup:
                findings.append({
                    "code": "duplicate_invoice",
                    "severity": "critical",
                    "field_key": "invoice_number",
                    "expected_value": "Unique vendor invoice number",
                    "actual_value": inv_num,
                    "variance": "duplicate",
                    "explanation": f"Invoice {inv_num} from {vals.get('supplier')} already exists ({other.source_name}).",
                    "evidence": {"invoice_id": str(inv.pk), "duplicate_of": str(other.pk)},
                })
                break
            if supplier_norm and supplier_norm == o_sup and total and total == o_total and issue_date and issue_date == o_date:
                findings.append({
                    "code": "duplicate_invoice",
                    "severity": "high",
                    "field_key": "total",
                    "expected_value": "Distinct invoice transaction",
                    "actual_value": f"{total} on {issue_date}",
                    "variance": "potential_duplicate",
                    "explanation": f"Potential duplicate invoice: same vendor, date ({issue_date}), and total ({total}) as {other.source_name}.",
                    "evidence": {"invoice_id": str(inv.pk), "duplicate_of": str(other.pk)},
                })
                break
    return findings


def _check_doc_completeness_and_math(doc: Document, amount_tol: Decimal) -> list[dict[str, Any]]:
    issues = []
    vals = doc.values or {}
    required = ("supplier", "total") if doc.document_type != DocumentType.GOODS_RECEIPT else ("order_number", "supplier")
    missing = [k for k in required if not vals.get(k)]
    if missing:
        issues.append({
            "code": "incomplete_document",
            "severity": "high",
            "field_key": ",".join(missing),
            "expected_value": "Required procurement fields present",
            "actual_value": f"Missing: {', '.join(missing)}",
            "variance": str(len(missing)),
            "explanation": f"Document {doc.source_name} is missing required fields: {', '.join(missing)}.",
            "evidence": {"document_id": str(doc.pk), "missing": missing},
        })

    if not doc.line_items:
        issues.append({
            "code": "incomplete_document",
            "severity": "high",
            "field_key": "line_items",
            "expected_value": "At least 1 structured line item for line-level matching",
            "actual_value": "0 line items",
            "variance": "missing_lines",
            "explanation": (
                f"Document {doc.source_name} has no extracted line items. DocOps never approves "
                "a match based solely on equal grand totals."
            ),
            "evidence": {"document_id": str(doc.pk)},
        })

    if all(vals.get(k) for k in ("subtotal", "tax", "total")):
        sub = _dec(vals["subtotal"])
        tax = _dec(vals["tax"])
        tot = _dec(vals["total"])
        diff = abs((sub + tax) - tot)
        if diff > amount_tol:
            issues.append({
                "code": "tax_amount_inconsistency",
                "severity": "critical",
                "field_key": "total",
                "expected_value": str((sub + tax).quantize(CENT, rounding=ROUND_HALF_UP)),
                "actual_value": str(tot.quantize(CENT, rounding=ROUND_HALF_UP)),
                "variance": str(diff.quantize(CENT, rounding=ROUND_HALF_UP)),
                "explanation": f"Document {doc.source_name}: subtotal ({sub}) + tax ({tax}) != total ({tot}).",
                "evidence": {"document_id": str(doc.pk), "subtotal": str(sub), "tax": str(tax), "total": str(tot)},
            })

    if doc.line_items and vals.get("subtotal"):
        line_sum = sum((_dec(it.get("line_total")) for it in doc.line_items), Decimal("0.00"))
        sub = _dec(vals["subtotal"])
        diff = abs(line_sum - sub)
        if diff > max(amount_tol, Decimal("0.05")):
            issues.append({
                "code": "tax_amount_inconsistency",
                "severity": "high",
                "field_key": "subtotal",
                "expected_value": str(line_sum.quantize(CENT, rounding=ROUND_HALF_UP)),
                "actual_value": str(sub.quantize(CENT, rounding=ROUND_HALF_UP)),
                "variance": str(diff.quantize(CENT, rounding=ROUND_HALF_UP)),
                "explanation": f"Document {doc.source_name}: sum of line items ({line_sum}) differs from header subtotal ({sub}).",
                "evidence": {"document_id": str(doc.pk)},
            })
    return issues


@transaction.atomic
def run_reconciliation(
    owner,
    *,
    purchase_orders: list[Document],
    invoices: list[Document],
    receipts: list[Document] | None = None,
    require_three_way: bool = False,
    auto_create_ticket: bool = True,
) -> ReconciliationCase:
    """Execute 2-way or 3-way reconciliation with full line-level evidence and discrepancy records."""
    receipts = list(receipts or [])
    purchase_orders = list(purchase_orders or [])
    invoices = list(invoices or [])
    match_type = (
        ReconciliationCase.MatchType.THREE_WAY
        if (require_three_way or bool(receipts))
        else ReconciliationCase.MatchType.TWO_WAY
    )

    all_docs = [*purchase_orders, *receipts, *invoices]
    supplier_hint = next(((d.values or {}).get("supplier", "") for d in all_docs if (d.values or {}).get("supplier")), "")
    tax_id_hint = next(((d.values or {}).get("tax_id", "") for d in all_docs if (d.values or {}).get("tax_id")), "")
    vendor = next((d.vendor for d in all_docs if d.vendor_id), None) or match_vendor(owner, supplier_hint, tax_id_hint)

    tols = _effective_tolerances(owner, vendor)
    findings: list[dict[str, Any]] = []

    # 1. Unknown vendor check
    if vendor is None:
        findings.append({
            "code": "unknown_vendor",
            "severity": "high",
            "field_key": "supplier",
            "expected_value": "Registered active vendor in catalog",
            "actual_value": supplier_hint or "Unknown",
            "variance": "unregistered",
            "explanation": f"Supplier '{supplier_hint or 'unspecified'}' is not registered in the active Vendor catalog.",
            "evidence": {"supplier": supplier_hint, "tax_id": tax_id_hint},
        })

    # 2. Completeness & tax/amount consistency across all participating docs
    for doc in all_docs:
        findings.extend(_check_doc_completeness_and_math(doc, tols["amount_abs"]))

    # 3. Duplicate invoice detection
    findings.extend(_detect_duplicate_invoices(owner, invoices))

    # 4. Missing PO or Invoice or Pending Receipt in 3-way
    if not purchase_orders:
        findings.append({
            "code": "incomplete_document",
            "severity": "critical",
            "field_key": "purchase_orders",
            "expected_value": "At least 1 Purchase Order",
            "actual_value": "0 POs",
            "variance": "missing_po",
            "explanation": "Cannot complete procurement matching without a Purchase Order.",
            "evidence": {},
        })
    if not invoices:
        findings.append({
            "code": "incomplete_document",
            "severity": "high",
            "field_key": "invoices",
            "expected_value": "At least 1 Supplier Invoice",
            "actual_value": "0 Invoices",
            "variance": "missing_invoice",
            "explanation": "No supplier invoice linked to this reconciliation case.",
            "evidence": {},
        })
    if match_type == ReconciliationCase.MatchType.THREE_WAY and not receipts:
        findings.append({
            "code": "pending_receipt",
            "severity": "high",
            "field_key": "receipts",
            "expected_value": "Goods Receipt (GRN) confirming delivery",
            "actual_value": "0 Receipts",
            "variance": "pending_grn",
            "explanation": "3-way matching requires a Goods Receipt / Delivery Note before payment approval.",
            "evidence": {},
        })

    # 5. Cross-document currency & vendor consistency
    currencies = {(d.values or {}).get("currency") for d in [*purchase_orders, *invoices] if (d.values or {}).get("currency")}
    if len(currencies) > 1:
        findings.append({
            "code": "currency_mismatch",
            "severity": "critical",
            "field_key": "currency",
            "expected_value": sorted(currencies)[0],
            "actual_value": ", ".join(sorted(currencies)),
            "variance": "mismatch",
            "explanation": f"Conflicting currencies across PO and invoice documents: {', '.join(sorted(currencies))}.",
            "evidence": {"currencies": sorted(currencies)},
        })

    # 6. Build pooled PO lines (supporting multi-PO invoices!) and pooled Receipt quantities (supporting partial receipts!)
    po_pool: list[dict[str, Any]] = []
    for po in purchase_orders:
        po_num = (po.values or {}).get("order_number") or po.source_name
        for idx, item in enumerate(po.line_items or []):
            po_pool.append({
                "doc_id": str(po.pk),
                "po_number": po_num,
                "line_index": idx,
                "item": item,
                "ordered_qty": _dec(item.get("quantity")),
                "unit_price": _dec(item.get("unit_price")),
                "received_qty": Decimal("0.00"),
                "invoiced_qty": Decimal("0.00"),
                "receipt_matches": [],
            })

    # Map receipts to PO pool lines (handles partial deliveries across multiple GRNs)
    for grn in receipts:
        grn_num = (grn.values or {}).get("receipt_number") or grn.source_name
        for r_idx, r_item in enumerate(grn.line_items or []):
            r_qty = _dec(r_item.get("quantity"))
            best_po_line = None
            best_score = 0.0
            best_reason = ""
            for po_line in po_pool:
                score, reason = _product_similarity(po_line["item"], r_item, vendor)
                if score > best_score:
                    best_score = score
                    best_po_line = po_line
                    best_reason = reason
            if best_po_line is not None and best_score >= 0.45:
                best_po_line["received_qty"] += r_qty
                best_po_line["receipt_matches"].append({
                    "receipt_doc_id": str(grn.pk),
                    "receipt_number": grn_num,
                    "line_index": r_idx,
                    "quantity": str(r_qty),
                    "similarity": best_score,
                    "explanation": best_reason,
                })
            else:
                findings.append({
                    "code": "missing_line_item",
                    "severity": "medium",
                    "field_key": f"receipt_line_{r_idx + 1}",
                    "expected_value": "Matching PO line",
                    "actual_value": r_item.get("description") or r_item.get("sku") or "Unknown item",
                    "variance": str(r_qty),
                    "explanation": f"Received item '{r_item.get('description') or r_item.get('sku')}' on {grn_num} was not found on any linked PO.",
                    "evidence": {"receipt_doc_id": str(grn.pk), "best_similarity": best_score},
                })

    # Match Invoice lines against PO pool (and Receipt quantities in 3-way)
    matched_lines_evidence: list[dict[str, Any]] = []
    for inv in invoices:
        inv_num = (inv.values or {}).get("invoice_number") or (inv.values or {}).get("order_number") or inv.source_name
        for i_idx, inv_item in enumerate(inv.line_items or []):
            inv_qty = _dec(inv_item.get("quantity"))
            inv_price = _dec(inv_item.get("unit_price"))

            best_po_line = None
            best_score = 0.0
            best_reason = ""
            for po_line in po_pool:
                score, reason = _product_similarity(po_line["item"], inv_item, vendor)
                if score > best_score:
                    best_score = score
                    best_po_line = po_line
                    best_reason = reason

            if best_po_line is None or best_score < 0.45:
                findings.append({
                    "code": "missing_line_item",
                    "severity": "critical",
                    "field_key": f"invoice_line_{i_idx + 1}",
                    "expected_value": "Matching PO line item",
                    "actual_value": inv_item.get("description") or inv_item.get("sku") or f"Line {i_idx + 1}",
                    "variance": str(inv_item.get("line_total") or inv_qty),
                    "explanation": (
                        f"Invoiced item '{inv_item.get('description') or inv_item.get('sku')}' on {inv_num} "
                        f"does not match any PO line (highest similarity={best_score:.2f})."
                    ),
                    "evidence": {"invoice_doc_id": str(inv.pk), "line_index": i_idx, "best_similarity": best_score},
                })
                continue

            best_po_line["invoiced_qty"] += inv_qty

            # Price variance check against tolerances (pct AND abs)
            po_price = best_po_line["unit_price"]
            price_diff = abs(inv_price - po_price)
            price_pct = (price_diff / po_price * Decimal("100")) if po_price > 0 else Decimal("0.00")
            price_within_tol = (price_diff <= tols["price_abs"]) or (price_pct <= tols["price_pct"])
            if not price_within_tol:
                findings.append({
                    "code": "price_variance",
                    "severity": "high",
                    "field_key": best_po_line["item"].get("sku") or f"line_{i_idx + 1}",
                    "expected_value": str(po_price.quantize(CENT, rounding=ROUND_HALF_UP)),
                    "actual_value": str(inv_price.quantize(CENT, rounding=ROUND_HALF_UP)),
                    "variance": f"{price_diff.quantize(CENT)} ({price_pct.quantize(CENT)}%)",
                    "explanation": (
                        f"Unit price variance on '{inv_item.get('description') or inv_item.get('sku')}': "
                        f"PO={po_price} vs Invoice={inv_price} exceeds tolerance ({tols['price_pct']}% / {tols['price_abs']})."
                    ),
                    "evidence": {
                        "po_number": best_po_line["po_number"],
                        "invoice_number": inv_num,
                        "similarity": best_score,
                    },
                })

            matched_lines_evidence.append({
                "po_number": best_po_line["po_number"],
                "po_description": best_po_line["item"].get("description", ""),
                "po_sku": best_po_line["item"].get("sku", ""),
                "invoice_number": inv_num,
                "invoice_description": inv_item.get("description", ""),
                "invoice_sku": inv_item.get("sku", ""),
                "similarity": best_score,
                "match_explanation": best_reason,
                "ordered_qty": str(best_po_line["ordered_qty"]),
                "received_qty": str(best_po_line["received_qty"]) if match_type == ReconciliationCase.MatchType.THREE_WAY else None,
                "invoiced_qty": str(inv_qty),
                "po_unit_price": str(po_price),
                "invoice_unit_price": str(inv_price),
                "price_within_tolerance": price_within_tol,
            })

    # 7. Quantity reconciliation across PO vs Receipt vs Invoice (handles partial receipts/invoices cleanly!)
    partial_fulfillment = False
    for po_line in po_pool:
        ordered = po_line["ordered_qty"]
        received = po_line["received_qty"]
        invoiced = po_line["invoiced_qty"]
        label = po_line["item"].get("description") or po_line["item"].get("sku") or f"PO line {po_line['line_index'] + 1}"

        if match_type == ReconciliationCase.MatchType.THREE_WAY and receipts:
            # In 3-way: invoiced cannot exceed received beyond tolerance; received < ordered means partial receipt.
            qty_over_recv = invoiced - received
            qty_tol = max(tols["qty_abs"], ordered * tols["qty_pct"] / Decimal("100"))
            if qty_over_recv > qty_tol:
                findings.append({
                    "code": "qty_mismatch",
                    "severity": "critical",
                    "field_key": po_line["item"].get("sku") or f"po_line_{po_line['line_index'] + 1}",
                    "expected_value": f"<= {received} received",
                    "actual_value": f"{invoiced} invoiced",
                    "variance": f"+{qty_over_recv}",
                    "explanation": (
                        f"Over-billing detected on '{label}': invoiced quantity ({invoiced}) exceeds "
                        f"received quantity ({received}) across linked goods receipts."
                    ),
                    "evidence": {"po_number": po_line["po_number"], "ordered": str(ordered), "received": str(received), "invoiced": str(invoiced)},
                })
            elif received < ordered:
                partial_fulfillment = True
                findings.append({
                    "code": "pending_receipt",
                    "severity": "low",
                    "field_key": po_line["item"].get("sku") or f"po_line_{po_line['line_index'] + 1}",
                    "expected_value": f"{ordered} ordered",
                    "actual_value": f"{received} received",
                    "variance": f"-{ordered - received}",
                    "explanation": (
                        f"Partial receipt on '{label}': {received} of {ordered} units received so far "
                        f"({ordered - received} pending delivery)."
                    ),
                    "evidence": {"po_number": po_line["po_number"], "ordered": str(ordered), "received": str(received)},
                })
        else:
            # 2-way: compare invoiced vs ordered
            qty_tol = max(tols["qty_abs"], ordered * tols["qty_pct"] / Decimal("100"))
            if invoiced > ordered + qty_tol:
                findings.append({
                    "code": "qty_mismatch",
                    "severity": "critical",
                    "field_key": po_line["item"].get("sku") or f"po_line_{po_line['line_index'] + 1}",
                    "expected_value": str(ordered),
                    "actual_value": str(invoiced),
                    "variance": f"+{invoiced - ordered}",
                    "explanation": f"Invoiced quantity ({invoiced}) exceeds PO ordered quantity ({ordered}) on '{label}'.",
                    "evidence": {"po_number": po_line["po_number"], "ordered": str(ordered), "invoiced": str(invoiced)},
                })
            elif invoiced < ordered - qty_tol and invoiced > 0:
                partial_fulfillment = True
            elif invoiced == 0 and invoices:
                findings.append({
                    "code": "qty_mismatch",
                    "severity": "medium",
                    "field_key": po_line["item"].get("sku") or f"po_line_{po_line['line_index'] + 1}",
                    "expected_value": str(ordered),
                    "actual_value": "0",
                    "variance": f"-{ordered}",
                    "explanation": f"PO line '{label}' ({ordered} units) has not been invoiced yet.",
                    "evidence": {"po_number": po_line["po_number"]},
                })

    # Totals summary (informational only; NEVER used alone to declare match!)
    po_total = sum((_dec((d.values or {}).get("total")) for d in purchase_orders), Decimal("0.00"))
    inv_total = sum((_dec((d.values or {}).get("total")) for d in invoices), Decimal("0.00"))
    totals_equal = abs(po_total - inv_total) <= tols["amount_abs"]

    # Determine final case status strictly from evidence & findings
    codes = {f["code"] for f in findings}
    blocking_findings = [f for f in findings if f["severity"] in {"critical", "high", "medium"}]
    if "duplicate_invoice" in codes:
        status = ReconciliationCase.Status.DUPLICATE
    elif "incomplete_document" in codes or not matched_lines_evidence:
        status = ReconciliationCase.Status.INCOMPLETE
    elif blocking_findings:
        status = ReconciliationCase.Status.DISCREPANCY
    elif partial_fulfillment:
        status = ReconciliationCase.Status.PARTIAL
    else:
        status = ReconciliationCase.Status.MATCHED

    avg_sim = (
        round(sum(m["similarity"] for m in matched_lines_evidence) / len(matched_lines_evidence), 4)
        if matched_lines_evidence
        else 0.0
    )
    confidence_score = round(max(0.0, avg_sim - 0.15 * len(blocking_findings)), 4)

    summary = {
        "match_type": match_type,
        "po_count": len(purchase_orders),
        "receipt_count": len(receipts),
        "invoice_count": len(invoices),
        "po_total": str(po_total.quantize(CENT, rounding=ROUND_HALF_UP)),
        "invoice_total": str(inv_total.quantize(CENT, rounding=ROUND_HALF_UP)),
        "totals_numerically_equal": totals_equal,
        "matched_lines_count": len(matched_lines_evidence),
        "discrepancies_count": len(findings),
        "anti_total_shortcut_enforced": True,
        "tolerances_applied": {k: str(v) for k, v in tols.items()},
    }

    case = ReconciliationCase.objects.create(
        owner=owner,
        vendor=vendor,
        match_type=match_type,
        status=status,
        confidence_score=confidence_score,
        summary=summary,
        evidence={"matched_lines": matched_lines_evidence},
    )
    if purchase_orders:
        case.purchase_orders.set(purchase_orders)
    if receipts:
        case.receipts.set(receipts)
    if invoices:
        case.invoices.set(invoices)

    if findings:
        ReconciliationDiscrepancy.objects.bulk_create([
            ReconciliationDiscrepancy(
                case=case,
                code=f["code"],
                severity=f["severity"],
                field_key=f.get("field_key", ""),
                expected_value=str(f.get("expected_value", ""))[:200],
                actual_value=str(f.get("actual_value", ""))[:200],
                variance=str(f.get("variance", ""))[:60],
                explanation=f["explanation"],
                evidence=f.get("evidence") or {},
            )
            for f in findings
        ])

    # Update reconciliation_status on participating documents
    doc_recon_map = {
        ReconciliationCase.Status.MATCHED: (
            Document.ReconciliationStatus.MATCHED_3WAY
            if match_type == ReconciliationCase.MatchType.THREE_WAY
            else Document.ReconciliationStatus.MATCHED_2WAY
        ),
        ReconciliationCase.Status.PARTIAL: Document.ReconciliationStatus.PARTIAL,
        ReconciliationCase.Status.DUPLICATE: Document.ReconciliationStatus.DUPLICATE,
        ReconciliationCase.Status.DISCREPANCY: Document.ReconciliationStatus.DISCREPANCY,
        ReconciliationCase.Status.INCOMPLETE: Document.ReconciliationStatus.DISCREPANCY,
    }
    target_doc_status = doc_recon_map.get(status, Document.ReconciliationStatus.UNMATCHED)
    for doc in all_docs:
        updates = ["reconciliation_status"]
        doc.reconciliation_status = target_doc_status
        if vendor and doc.vendor_id is None:
            doc.vendor = vendor
            updates.append("vendor")
        doc.save(update_fields=updates)

    if auto_create_ticket and (blocking_findings or status in {
        ReconciliationCase.Status.DUPLICATE,
        ReconciliationCase.Status.DISCREPANCY,
        ReconciliationCase.Status.INCOMPLETE,
    }):
        from .exceptions import open_reconciliation_exception

        open_reconciliation_exception(case, owner)

    return case


def suggest_reconciliation_candidates(owner, *, limit: int = 8) -> list[dict[str, Any]]:
    """Group unmatched or open procurement documents by PO reference for 1-click reconciliation.

    Eliminates manual UUID selection by automatically surfacing PO <-> GRN <-> Invoice bundles
    sharing a PO reference or vendor+order link.
    """
    docs = list(
        Document.objects.filter(owner=owner)
        .select_related("vendor")
        .order_by("-created_at")[:150]
    )
    groups: dict[str, dict[str, list[Document]]] = {}
    for doc in docs:
        vals = doc.values or {}
        po_keys = list(doc.related_po_numbers or [])
        if not po_keys and vals.get("order_number"):
            po_keys = [str(vals["order_number"]).strip().upper()]
        if not po_keys:
            continue
        primary_po = po_keys[0]
        bucket = groups.setdefault(primary_po, {"pos": [], "receipts": [], "invoices": []})
        if doc.document_type == DocumentType.PURCHASE_ORDER:
            bucket["pos"].append(doc)
        elif doc.document_type in {DocumentType.GOODS_RECEIPT, DocumentType.DELIVERY_NOTE}:
            bucket["receipts"].append(doc)
        elif doc.document_type in {DocumentType.SUPPLIER_INVOICE, DocumentType.CFDI_XML}:
            bucket["invoices"].append(doc)

    # Filter out bundles already covered by an existing ReconciliationCase with the exact same invoice IDs.
    existing_invoice_sets = [
        frozenset(c.invoices.values_list("pk", flat=True))
        for c in ReconciliationCase.objects.filter(owner=owner).prefetch_related("invoices")[:80]
    ]

    suggestions = []
    for po_ref, bucket in groups.items():
        if not bucket["pos"] or not bucket["invoices"]:
            continue
        inv_set = frozenset(d.pk for d in bucket["invoices"])
        already_matched = inv_set in existing_invoice_sets
        mode = "3_way" if bucket["receipts"] else "2_way"
        supplier = (
            (bucket["pos"][0].vendor.name if bucket["pos"][0].vendor_id else "")
            or (bucket["pos"][0].values or {}).get("supplier", "")
            or (bucket["invoices"][0].values or {}).get("supplier", "")
        )
        suggestions.append({
            "po_ref": po_ref,
            "supplier": supplier,
            "match_mode": mode,
            "already_reconciled": already_matched,
            "purchase_orders": bucket["pos"],
            "receipts": bucket["receipts"],
            "invoices": bucket["invoices"],
        })

    # Prioritize fresh un-reconciled 3-way bundles first.
    suggestions.sort(key=lambda s: (s["already_reconciled"], s["match_mode"] != "3_way", s["po_ref"]))
    return suggestions[:limit]
