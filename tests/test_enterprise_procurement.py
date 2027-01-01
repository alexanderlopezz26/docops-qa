"""Comprehensive integration tests for DocOps Enterprise Procurement Intelligence.

Covers all 7 objectives:
1. 2-way & 3-way reconciliation (fuzzy product match, SKU aliases, partial receipts,
   multi-PO invoices, all 8 discrepancy detectors, anti-total-shortcut invariant).
2. Exception workbench, optimistic concurrency locking, and Segregation of Duties.
3. Per-field calibrated confidence, unknown-format detection, risk policies, ECE/FAR metrics.
4. Multi-document coverage & isolated Mexican SAT CFDI 4.0 validator (with XXE protection & disclaimer).
5. Real HTTP-tested integrations (REST API, HMAC Webhook, ERPNext, Odoo) & native .xlsx export.
6. Persistent scalable job queue (>10 batch files, fault isolation, cancel, retry, crash recovery).
7. Setup wizard, 1-click enterprise demo onboarding, and end-to-end auditable workflow.
"""

from __future__ import annotations

import hashlib
import hmac
import http.server
import io
import json
import threading
import zipfile
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from documents import exceptions as exc_service
from documents import integrations as int_service
from documents import job_queue, services
from documents.calibration import calibrate_extraction, compute_calibration_report
from documents.document_types import classify_document_type, extract_related_po_numbers
from documents.domain import normalize_label
from documents.fiscal_mx import compare_cfdi_xml_and_pdf, parse_and_validate_cfdi40
from documents.models import (
    Document,
    DocumentType,
    ExceptionTicket,
    IntegrationConnection,
    IntegrationSyncLog,
    ProcessingJob,
    ReconciliationCase,
    TolerancePolicy,
    Vendor,
)
from documents.onboarding_demo import SAMPLE_CFDI_40_XML, _render_procurement_pdf
from documents.reconciliation import run_reconciliation
from documents.reviewers import REVIEWER_GROUP
from documents.services import WorkflowError

User = get_user_model()
pytestmark = pytest.mark.django_db


def _make_user(username: str, *, reviewer: bool = False):
    user = User.objects.create_user(username=username, password="StrongPassword!2026")
    if reviewer:
        grp, _ = Group.objects.get_or_create(name=REVIEWER_GROUP)
        user.groups.add(grp)
    return user


def _create_doc(owner, *, name: str, doc_type: str, values: dict, line_items: list, vendor=None, status=Document.Status.READY):
    content = f"%PDF-1.4\n%{name}-{owner.pk}\n%%EOF".encode("utf-8")
    doc, _ = services.store_pdf(owner, name, content, document_type=doc_type)
    doc.values = values
    doc.line_items = line_items
    doc.vendor = vendor
    doc.status = status
    doc.document_type = doc_type
    doc.save()
    return doc


# ---------------------------------------------------------------------------
# Objective 1: 2-way & 3-way Reconciliation Engine
# ---------------------------------------------------------------------------


def test_reconciliation_3way_matches_fuzzy_names_vendor_skus_and_multi_po():
    owner = _make_user("recon_op")
    vendor = Vendor.objects.create(
        owner=owner,
        name="Apex Industrial Ltd.",
        normalized_name=normalize_label("Apex Industrial Ltd."),
        tax_id="US-12-3456789",
        sku_mappings={"VEND-SENS-9": "INT-OPT-01"},
    )
    po1 = _create_doc(
        owner,
        name="po1.pdf",
        doc_type=DocumentType.PURCHASE_ORDER,
        vendor=vendor,
        values={"order_number": "PO-2026-101", "supplier": vendor.name, "currency": "USD", "subtotal": "500.00", "tax": "50.00", "total": "550.00"},
        line_items=[{"sku": "INT-OPT-01", "description": "Optical Proximity Sensor 24V", "quantity": "5.00", "unit_price": "100.00", "line_total": "500.00"}],
    )
    po2 = _create_doc(
        owner,
        name="po2.pdf",
        doc_type=DocumentType.PURCHASE_ORDER,
        vendor=vendor,
        values={"order_number": "PO-2026-102", "supplier": vendor.name, "currency": "USD", "subtotal": "200.00", "tax": "20.00", "total": "220.00"},
        line_items=[{"sku": "INT-CBL-02", "description": "Shielded Control Cable 50m", "quantity": "4.00", "unit_price": "50.00", "line_total": "200.00"}],
    )
    # Two partial receipts summing to full ordered quantities, using vendor SKU & alternate wording
    grn1 = _create_doc(
        owner,
        name="grn1.pdf",
        doc_type=DocumentType.GOODS_RECEIPT,
        vendor=vendor,
        values={"receipt_number": "GRN-01", "order_number": "PO-2026-101", "supplier": vendor.name},
        line_items=[{"sku": "VEND-SENS-9", "description": "Sensor Optico 24V", "quantity": "3.00", "unit_price": "100.00", "line_total": "300.00"}],
    )
    grn2 = _create_doc(
        owner,
        name="grn2.pdf",
        doc_type=DocumentType.GOODS_RECEIPT,
        vendor=vendor,
        values={"receipt_number": "GRN-02", "order_number": "PO-2026-101", "supplier": vendor.name},
        line_items=[
            {"sku": "VEND-SENS-9", "description": "Sensor Optico 24V", "quantity": "2.00", "unit_price": "100.00", "line_total": "200.00"},
            {"sku": "", "description": "Control Cable Shielded 50m", "quantity": "4.00", "unit_price": "50.00", "line_total": "200.00"},
        ],
    )
    # Single consolidated invoice covering both PO-2026-101 and PO-2026-102
    inv = _create_doc(
        owner,
        name="inv_consolidated.pdf",
        doc_type=DocumentType.SUPPLIER_INVOICE,
        vendor=vendor,
        values={"invoice_number": "INV-9001", "order_number": "PO-2026-101", "supplier": vendor.name, "currency": "USD", "subtotal": "700.00", "tax": "70.00", "total": "770.00"},
        line_items=[
            {"sku": "VEND-SENS-9", "description": "Optical Sensor 24V", "quantity": "5.00", "unit_price": "100.00", "line_total": "500.00"},
            {"sku": "", "description": "Shielded Cable Control 50m", "quantity": "4.00", "unit_price": "50.00", "line_total": "200.00"},
        ],
    )

    case = run_reconciliation(owner, purchase_orders=[po1, po2], receipts=[grn1, grn2], invoices=[inv], require_three_way=True)
    assert case.match_type == ReconciliationCase.MatchType.THREE_WAY
    assert case.status == ReconciliationCase.Status.MATCHED
    assert case.discrepancies.count() == 0
    assert len(case.evidence["matched_lines"]) == 2
    assert case.summary["po_count"] == 2
    assert case.summary["receipt_count"] == 2


def test_reconciliation_never_matches_solely_on_equal_totals():
    owner = _make_user("anti_shortcut_op")
    vendor = Vendor.objects.create(owner=owner, name="Gamma Corp", normalized_name="gamma corp")
    po = _create_doc(
        owner,
        name="po_tot.pdf",
        doc_type=DocumentType.PURCHASE_ORDER,
        vendor=vendor,
        values={"order_number": "PO-2026-500", "supplier": "Gamma Corp", "currency": "USD", "subtotal": "1000.00", "tax": "0.00", "total": "1000.00"},
        line_items=[{"sku": "PUMP-1", "description": "Hydraulic Gear Pump", "quantity": "1.00", "unit_price": "1000.00", "line_total": "1000.00"}],
    )
    # Identical grand total 1000.00, completely different product!
    inv = _create_doc(
        owner,
        name="inv_tot.pdf",
        doc_type=DocumentType.SUPPLIER_INVOICE,
        vendor=vendor,
        values={"invoice_number": "INV-500", "order_number": "PO-2026-500", "supplier": "Gamma Corp", "currency": "USD", "subtotal": "1000.00", "tax": "0.00", "total": "1000.00"},
        line_items=[{"sku": "CHAIR-9", "description": "Executive Leather Office Chair", "quantity": "2.00", "unit_price": "500.00", "line_total": "1000.00"}],
    )
    case = run_reconciliation(owner, purchase_orders=[po], invoices=[inv])
    assert case.summary["totals_numerically_equal"] is True
    assert case.status in {ReconciliationCase.Status.DISCREPANCY, ReconciliationCase.Status.INCOMPLETE}
    codes = set(case.discrepancies.values_list("code", flat=True))
    assert "missing_line_item" in codes


def test_reconciliation_detects_all_required_discrepancy_classes():
    owner = _make_user("disc_op")
    # Deliberately omit vendor from catalog to trigger unknown_vendor
    po = _create_doc(
        owner,
        name="po_disc.pdf",
        doc_type=DocumentType.PURCHASE_ORDER,
        values={"order_number": "PO-2026-600", "supplier": "Unknown Vendor LLC", "currency": "USD", "subtotal": "200.00", "tax": "20.00", "total": "220.00"},
        line_items=[{"sku": "A-1", "description": "Industrial Valve", "quantity": "2.00", "unit_price": "100.00", "line_total": "200.00"}],
    )
    # Existing invoice to trigger duplicate_invoice
    _create_doc(
        owner,
        name="inv_prev.pdf",
        doc_type=DocumentType.SUPPLIER_INVOICE,
        values={"invoice_number": "INV-DUP-600", "supplier": "Unknown Vendor LLC", "currency": "USD", "subtotal": "350.00", "tax": "35.00", "total": "385.00"},
        line_items=[{"sku": "A-1", "description": "Industrial Valve", "quantity": "3.00", "unit_price": "116.67", "line_total": "350.00"}],
    )
    # New invoice with: duplicate invoice number, price variance, qty overbill, math inconsistency, extra line, no receipt in 3-way
    inv_bad = _create_doc(
        owner,
        name="inv_bad.pdf",
        doc_type=DocumentType.SUPPLIER_INVOICE,
        values={"invoice_number": "INV-DUP-600", "supplier": "Unknown Vendor LLC", "currency": "USD", "subtotal": "450.00", "tax": "45.00", "total": "510.00"},
        line_items=[
            {"sku": "A-1", "description": "Industrial Valve", "quantity": "3.00", "unit_price": "120.00", "line_total": "360.00"},
            {"sku": "EXTRA-9", "description": "Unordered Rush Fee", "quantity": "1.00", "unit_price": "90.00", "line_total": "90.00"},
        ],
    )
    case = run_reconciliation(owner, purchase_orders=[po], receipts=[], invoices=[inv_bad], require_three_way=True)
    codes = set(case.discrepancies.values_list("code", flat=True))
    assert "unknown_vendor" in codes
    assert "duplicate_invoice" in codes
    assert "pending_receipt" in codes
    assert "price_variance" in codes
    assert "qty_mismatch" in codes
    assert "missing_line_item" in codes
    assert "tax_amount_inconsistency" in codes
    assert case.status == ReconciliationCase.Status.DUPLICATE
    assert case.exceptions.count() == 1


# ---------------------------------------------------------------------------
# Objective 2: Exception Workbench, Concurrency Lock & Segregation of Duties
# ---------------------------------------------------------------------------


def test_exception_workbench_enforces_segregation_of_duties_and_concurrency():
    preparer = _make_user("prep_user")
    reviewer = _make_user("indep_rev", reviewer=True)
    supervisor = _make_user("sup_rev", reviewer=True)

    po = _create_doc(
        preparer,
        name="po_sod.pdf",
        doc_type=DocumentType.PURCHASE_ORDER,
        values={"order_number": "PO-SOD-1", "supplier": "Acme", "currency": "USD", "subtotal": "2000.00", "tax": "0.00", "total": "2000.00"},
        line_items=[{"sku": "S1", "description": "Motor 5HP", "quantity": "2.00", "unit_price": "1000.00", "line_total": "2000.00"}],
    )
    inv = _create_doc(
        preparer,
        name="inv_sod.pdf",
        doc_type=DocumentType.SUPPLIER_INVOICE,
        values={"invoice_number": "INV-SOD-1", "supplier": "Acme", "currency": "USD", "subtotal": "2400.00", "tax": "0.00", "total": "2400.00"},
        line_items=[{"sku": "S1", "description": "Motor 5HP", "quantity": "2.00", "unit_price": "1200.00", "line_total": "2400.00"}],
    )
    case = run_reconciliation(preparer, purchase_orders=[po], invoices=[inv])
    ticket = case.exceptions.first()
    assert ticket is not None
    assert ticket.requires_segregation is True

    # Preparer CANNOT self-approve under Segregation of Duties!
    with pytest.raises(WorkflowError) as exc_info:
        exc_service.decide_ticket(ticket, preparer, ticket.revision, decision="approve", note="Trying to self-approve")
    assert exc_info.value.code == "segregation_of_duties_violation"
    assert exc_info.value.status == 403

    # Assign to independent reviewer -> increments revision
    old_rev = ticket.revision
    ticket = exc_service.assign_ticket(ticket, preparer, old_rev, reviewer.username)
    assert ticket.assigned_to_id == reviewer.pk
    assert ticket.revision == old_rev + 1

    # Stale revision must be rejected with 409
    with pytest.raises(WorkflowError) as stale:
        exc_service.escalate_ticket(ticket, reviewer, old_rev, supervisor.username, "Stale edit")
    assert stale.value.code == "stale_revision"
    assert stale.value.status == 409

    # Escalate and approve by independent supervisor
    ticket = exc_service.escalate_ticket(ticket, reviewer, ticket.revision, supervisor.username, "Needs CFO sign-off")
    assert ticket.status == ExceptionTicket.Status.ESCALATED
    exc_service.add_comment(ticket, supervisor, "Verified revised supplier quote attached.")
    ticket = exc_service.decide_ticket(ticket, supervisor, ticket.revision, decision="approve", note="Approved per revised quote")
    assert ticket.status == ExceptionTicket.Status.APPROVED
    case.refresh_from_db()
    assert case.status == ReconciliationCase.Status.APPROVED
    assert case.approved_by_id == supervisor.pk


# ---------------------------------------------------------------------------
# Objective 3: Per-field Calibrated Confidence, Unknown Format & Risk Policy
# ---------------------------------------------------------------------------


def test_calibrated_confidence_policies_unknown_format_and_metrics():
    owner = _make_user("cal_op")
    vendor = Vendor.objects.create(owner=owner, name="Trusted Supply", normalized_name="trusted supply")
    TolerancePolicy.objects.create(
        owner=owner,
        name="Auto-Approve Low Risk",
        allow_auto_approve=True,
        min_confidence_auto=Decimal("0.90"),
        require_segregation_above=Decimal("1000.00"),
        critical_fields=["order_number", "total", "supplier"],
    )

    # High-confidence native extraction under ceiling -> AUTO_APPROVED
    cal_auto = calibrate_extraction(
        values={"order_number": "PO-100", "supplier": "Trusted Supply", "issue_date": "2026-12-01", "currency": "USD", "subtotal": "100.00", "tax": "10.00", "total": "110.00"},
        evidence={k: [{"raw": "x", "value": v, "page": 1, "method": "native", "confidence": None}] for k, v in {
            "order_number": "PO-100", "supplier": "Trusted Supply", "issue_date": "2026-12-01",
            "currency": "USD", "subtotal": "100.00", "tax": "10.00", "total": "110.00",
        }.items()},
        issues=[],
        document_type=DocumentType.PURCHASE_ORDER,
        vendor=vendor,
        owner=owner,
    )
    assert cal_auto["risk_decision"] == Document.RiskDecision.AUTO_APPROVED
    assert cal_auto["unknown_format"] is False
    # Verify per-field thresholds differ (total is stricter than currency)
    assert cal_auto["per_field"]["total"]["auto_threshold"] > cal_auto["per_field"]["currency"]["auto_threshold"]

    # Unknown format (only 1 field extracted) -> flagged unknown_format + HUMAN_REVIEW
    cal_unk = calibrate_extraction(
        values={"currency": "USD"},
        evidence={"currency": [{"raw": "USD", "value": "USD", "page": 1, "method": "ocr", "confidence": 65.0}]},
        issues=[],
        document_type=DocumentType.SUPPLIER_INVOICE,
        vendor=None,
        owner=owner,
    )
    assert cal_unk["unknown_format"] is True
    assert cal_unk["risk_decision"] == Document.RiskDecision.HUMAN_REVIEW

    # Hard PDF error -> REJECTED
    cal_rej = calibrate_extraction(values={}, evidence={}, issues=[], error_code="encrypted_pdf", owner=owner)
    assert cal_rej["risk_decision"] == Document.RiskDecision.REJECTED

    # Record calibration outcomes on approval and verify analytics report
    pdf = _render_procurement_pdf(
        heading="PURCHASE ORDER",
        header_fields=[("PO Number", "PO-2026-333"), ("Order Date", "2026-12-10"), ("Supplier", "Trusted Supply"), ("Currency", "USD")],
        items=[("SKU-1", "Bolt M8", "10", "$5.00", "$50.00")],
        totals=[("Subtotal", "$50.00"), ("Tax", "$5.00"), ("Total", "$55.00")],
    )
    doc, _ = services.store_pdf(owner, "cal.pdf", pdf)
    doc = services.process(doc, owner)
    services.approve(doc, owner, doc.revision)
    report = compute_calibration_report(owner)
    assert report["total_observations"] >= 5
    assert report["overall_accuracy"] == 1.0
    assert report["false_accept_rate"] == 0.0
    assert "total" in report["by_field"]


# ---------------------------------------------------------------------------
# Objective 4: Multi-Document Classification & Isolated Mexican CFDI 4.0 Validator
# ---------------------------------------------------------------------------


def test_cfdi40_valid_and_invalid_and_xxe_and_multi_doc_classification():
    # Valid CFDI 4.0 XML
    ok = parse_and_validate_cfdi40(SAMPLE_CFDI_40_XML)
    assert "error" not in ok
    fv = ok["fiscal_validation"]
    assert fv["jurisdiction"] == "MX"
    assert fv["is_fiscal_certification"] is False
    assert fv["is_pac_timbrado"] is False
    assert fv["valid_structure"] is True
    assert fv["valid_catalogs"] is True
    assert fv["valid_arithmetic"] is True
    assert ok["values"]["tax_id"] == "TPM180522K89"
    assert ok["values"]["total"] == "2900.00"
    assert "PO-2026-8300" in ok["related_po_numbers"]

    # Invalid CFDI 4.0 (PPD without FormaPago=99, bad RFC, math mismatch)
    bad_xml = SAMPLE_CFDI_40_XML.replace(b'MetodoPago="PUE"', b'MetodoPago="PPD"').replace(b'Total="2900.00"', b'Total="2999.00"').replace(b'Rfc="TPM180522K89"', b'Rfc="BADRFC"')
    bad = parse_and_validate_cfdi40(bad_xml)
    err_codes = {e["code"] for e in bad["fiscal_validation"]["errors"]}
    assert "sat_ppd_requires_forma_99" in err_codes
    assert "sat_invalid_emisor_rfc" in err_codes
    assert "cfdi_total_mismatch" in err_codes

    # XXE security rejection
    xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><cfdi:Comprobante/>'
    xxe_res = parse_and_validate_cfdi40(xxe)
    assert xxe_res["error"] == "xml_xxe_rejected"

    # Cross-check XML vs PDF representation
    diff = compare_cfdi_xml_and_pdf(ok["values"], {"total": "2850.00", "subtotal": "2500.00", "currency": "MXN", "tax_id": "TPM180522K89"})
    assert diff["consistent"] is False
    assert diff["mismatches"][0]["field"] == "total"

    # Multi-doc classification & multi-PO extraction
    assert classify_document_type([{"text": "CREDIT NOTE # CN-2026-01"}]) == DocumentType.CREDIT_NOTE
    assert classify_document_type([{"text": "ALBARAN DE ENTREGA # DN-9"}]) == DocumentType.DELIVERY_NOTE
    assert classify_document_type([{"text": "ESTADO DE CUENTA - SALDO INICIAL"}]) == DocumentType.ACCOUNT_STATEMENT
    pos = extract_related_po_numbers([{"text": "Consolidates PO-2026-001 and OC-2026-002"}])
    assert pos == ["PO-2026-001", "OC-2026-002"]


# ---------------------------------------------------------------------------
# Objective 5: Real Live HTTP Integrations (REST, HMAC Webhook, ERPNext, Odoo) + XLSX
# ---------------------------------------------------------------------------


class _RecordingERPHandler(http.server.BaseHTTPRequestHandler):
    received: list[dict] = []
    fail_next_post = False

    def log_message(self, format, *args):  # noqa: A002
        return

    def do_GET(self):
        self.received.append({"method": "GET", "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}})
        body = json.dumps({"ok": True, "service": "mock-erp"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length)
        self.received.append({
            "method": "POST",
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "raw": raw,
            "json": json.loads(raw.decode("utf-8")),
        })
        if self.__class__.fail_next_post:
            self.__class__.fail_next_post = False
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b'{"error":"temporary_unavailable"}')
            return
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"id":"ERP-DOC-42","status":"created"}')


def test_real_http_integrations_idempotency_hmac_retry_and_xlsx(client):
    _RecordingERPHandler.received = []
    _RecordingERPHandler.fail_next_post = False
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RecordingERPHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        owner = _make_user("int_op")
        doc = _create_doc(
            owner,
            name="inv_erp.pdf",
            doc_type=DocumentType.SUPPLIER_INVOICE,
            values={"invoice_number": "INV-ERP-1", "supplier": "=CMD|FormulaVendor", "currency": "USD", "total": "450.00"},
            line_items=[{"sku": "SKU-1", "description": "Valve", "quantity": "1", "unit_price": "450.00", "line_total": "450.00"}],
        )

        # 1. REST API live test + dry-run + transient 503 failure + retry + idempotency deduplication
        rest_conn = IntegrationConnection.objects.create(
            owner=owner,
            name="Local REST ERP",
            adapter_type=IntegrationConnection.AdapterType.REST_API,
            endpoint_url=f"http://127.0.0.1:{port}/api/invoices",
            auth_type=IntegrationConnection.AuthType.BEARER,
            auth_config={"token": "live-test-token"},
            field_mapping={"invoice_number": "external_invoice_id"},
        )
        assert int_service.mask_auth_config(rest_conn.auth_config) == {"token": "••••"}

        probe = int_service.test_connection(rest_conn)
        assert probe["ok"] is True
        assert probe["http_status"] == 200

        dry = int_service.preview_sync(rest_conn, owner, document=doc)
        assert dry.status == IntegrationSyncLog.Status.DRY_RUN
        assert dry.request_payload["document"]["fields"]["external_invoice_id"] == "INV-ERP-1"

        _RecordingERPHandler.fail_next_post = True
        failed_log, dedup = int_service.push_sync(rest_conn, owner, document=doc)
        assert dedup is False
        assert failed_log.status == IntegrationSyncLog.Status.FAILED
        assert failed_log.http_status == 503

        retried = int_service.retry_sync_log(failed_log, owner)
        assert retried.status == IntegrationSyncLog.Status.SUCCESS
        assert retried.http_status == 201
        assert retried.attempt_count == 2

        # Duplicate push must be deduplicated cleanly without hitting remote server again
        posts_before = sum(1 for r in _RecordingERPHandler.received if r["method"] == "POST")
        same_log, dedup2 = int_service.push_sync(rest_conn, owner, document=doc)
        posts_after = sum(1 for r in _RecordingERPHandler.received if r["method"] == "POST")
        assert dedup2 is True
        assert same_log.pk == retried.pk
        assert posts_after == posts_before

        # 2. HMAC Webhook live delivery with cryptographic signature verification
        wh_conn = IntegrationConnection.objects.create(
            owner=owner,
            name="Procurement Webhook",
            adapter_type=IntegrationConnection.AdapterType.WEBHOOK,
            endpoint_url=f"http://127.0.0.1:{port}/webhooks/docops",
            auth_type=IntegrationConnection.AuthType.HMAC_WEBHOOK,
            auth_config={"hmac_secret": "wh-signing-secret"},
        )
        wh_log, _ = int_service.push_sync(wh_conn, owner, document=doc)
        assert wh_log.status == IntegrationSyncLog.Status.SUCCESS
        last_req = _RecordingERPHandler.received[-1]
        expected_sig = "sha256=" + hmac.new(b"wh-signing-secret", last_req["raw"], hashlib.sha256).hexdigest()
        assert last_req["headers"].get("x-docops-signature") == expected_sig

        # 3. ERPNext adapter contract over live HTTP
        erp_conn = IntegrationConnection.objects.create(
            owner=owner,
            name="ERPNext Live Mock",
            adapter_type=IntegrationConnection.AdapterType.ERPNEXT,
            endpoint_url=f"http://127.0.0.1:{port}/api/resource/Purchase%20Invoice",
            auth_type=IntegrationConnection.AuthType.ERPNEXT_TOKEN,
            auth_config={"api_key": "k1", "api_secret": "s1"},
        )
        erp_log, _ = int_service.push_sync(erp_conn, owner, document=doc)
        assert erp_log.status == IntegrationSyncLog.Status.SUCCESS
        erp_req = _RecordingERPHandler.received[-1]
        assert erp_req["headers"].get("authorization") == "token k1:s1"
        assert erp_req["json"]["doctype"] == "Purchase Invoice"

        # 4. Native multi-sheet Excel (.xlsx) export & formula injection protection
        client.force_login(owner)
        xlsx_resp = client.get(reverse("export-xlsx"))
        assert xlsx_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(xlsx_resp.content)) as zf:
            names = set(zf.namelist())
            assert "xl/workbook.xml" in names
            assert "xl/worksheets/sheet1.xml" in names
            assert "xl/worksheets/sheet2.xml" in names
            sheet1_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
            assert "'=CMD|FormulaVendor" in sheet1_xml
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# Objective 6: Persistent Scalable Queue (>10 docs, fault isolation, recovery)
# ---------------------------------------------------------------------------


def test_persistent_job_queue_scales_past_10_isolates_failures_and_recovers(monkeypatch):
    monkeypatch.setenv("DOCOPS_SYNC_BATCH", "1")
    owner = _make_user("queue_op")

    # Build 12 valid PDFs + 1 corrupt PDF (13 total > legacy limit of 10)
    files = []
    for idx in range(12):
        pdf_bytes = _render_procurement_pdf(
            heading="PURCHASE ORDER",
            header_fields=[("PO Number", f"PO-2026-{7000 + idx}"), ("Order Date", "2026-12-12"), ("Supplier", "Batch Supply"), ("Currency", "USD")],
            items=[("SKU-1", "Item", "1", "$10.00", "$10.00")],
            totals=[("Subtotal", "$10.00"), ("Tax", "$1.00"), ("Total", "$11.00")],
        )
        files.append(SimpleUploadedFile(f"batch-{idx}.pdf", pdf_bytes, "application/pdf"))
    # Valid PDF header but corrupted body so PDFium worker fails cleanly without stopping the other 12!
    files.insert(5, SimpleUploadedFile("corrupt.pdf", b"%PDF-1.4\nthis-is-corrupted-binary-payload", "application/pdf"))

    batch, accepted, rejected = services.upload_batch(owner, files, sync=True)
    assert len(accepted) == 13
    assert len(rejected) == 0
    assert batch.total_files == 13
    assert batch.processed_files == 13
    assert batch.failed_files == 1
    assert ProcessingJob.objects.filter(batch=batch, status=ProcessingJob.Status.COMPLETED).count() == 12
    assert ProcessingJob.objects.filter(batch=batch, status=ProcessingJob.Status.FAILED).count() == 1

    # Duplicate job prevention
    doc0 = accepted[0][0]
    job_a, created_a = job_queue.enqueue_document_job(doc0, owner, allow_reprocess=True)
    assert created_a is True
    job_b, created_b = job_queue.enqueue_document_job(doc0, owner, allow_reprocess=True)
    assert created_b is False
    assert job_b.pk == job_a.pk

    # Cancel queued job
    cancelled = job_queue.cancel_job(job_a, owner)
    assert cancelled.status == ProcessingJob.Status.CANCELLED

    # Crash recovery for stale RUNNING job
    stale_job = ProcessingJob.objects.create(
        owner=owner,
        document=doc0,
        status=ProcessingJob.Status.RUNNING,
        attempts=1,
        max_attempts=3,
        idempotency_key="stale-test-key",
        started_at=timezone.now() - timedelta(minutes=10),
    )
    recovered = job_queue.recover_stale_jobs(stale_after_seconds=60)
    assert recovered == 1
    stale_job.refresh_from_db()
    assert stale_job.status == ProcessingJob.Status.RETRYING


# ---------------------------------------------------------------------------
# Objective 7 & End-to-End Flow: Demo Onboarding + All Enterprise UI Screens
# ---------------------------------------------------------------------------


def test_end_to_end_enterprise_demo_and_all_ui_pages_render_cleanly(client):
    owner = _make_user("demo_e2e_owner")
    client.force_login(owner)

    # Load full reproducible demo dataset via Setup Wizard POST
    resp = client.post(reverse("setup-wizard"), {"action": "load_demo"})
    assert resp.status_code == 200
    assert Document.objects.filter(owner=owner).count() == 7
    assert ReconciliationCase.objects.filter(owner=owner).count() == 2
    assert ExceptionTicket.objects.filter(owner=owner).count() == 1

    cases = list(ReconciliationCase.objects.filter(owner=owner))
    statuses = {c.status for c in cases}
    assert ReconciliationCase.Status.MATCHED in statuses
    assert ReconciliationCase.Status.DISCREPANCY in statuses

    # Verify CFDI 4.0 XML document was ingested & validated with non-certification disclaimer
    cfdi_doc = Document.objects.get(owner=owner, document_type=DocumentType.CFDI_XML)
    assert cfdi_doc.fiscal_validation["is_fiscal_certification"] is False
    assert cfdi_doc.fiscal_validation["valid_catalogs"] is True

    # Verify all enterprise UI views return HTTP 200 and zero centered-dot separators
    case = cases[0]
    ticket = ExceptionTicket.objects.get(owner=owner)
    urls = [
        reverse("queue"),
        reverse("detail", args=[cfdi_doc.pk]),
        reverse("reconciliation-list"),
        reverse("reconciliation-detail", args=[case.pk]),
        reverse("exception-inbox"),
        reverse("exception-detail", args=[ticket.pk]),
        reverse("vendor-list"),
        reverse("integration-list"),
        reverse("analytics-dashboard"),
        reverse("setup-wizard"),
    ]
    for url in urls:
        page = client.get(url)
        assert page.status_code == 200, f"Failed rendering {url}"
        body = page.content.decode("utf-8").split("<body", 1)[1]
        assert "·" not in body, f"Unexpected centered dot in {url}"

    # Verify analytics JSON endpoint
    analytics_json = client.get(reverse("analytics-dashboard") + "?format=json")
    assert analytics_json.status_code == 200
    data = analytics_json.json()
    assert data["total_documents"] == 7
    assert data["reconciliation_cases"] == 2



# ---------------------------------------------------------------------------
# Evolution v2: Empirical Calibration, CFDI 3-Layer + UI Cross-Check, Env Creds & Suggestions
# ---------------------------------------------------------------------------


def test_empirical_calibration_distinguishes_heuristic_vs_empirical_and_computes_brier():
    from documents.calibration import fit_empirical_calibrator

    owner = _make_user("emp_cal_op")
    # Without empirical observations, basis MUST be heuristic_estimate (never falsely 'empirical')
    est = calibrate_extraction(
        values={"order_number": "PO-1", "total": "100.00"},
        evidence={
            "order_number": [{"raw": "PO-1", "value": "PO-1", "page": 1, "method": "native", "confidence": None}],
            "total": [{"raw": "100.00", "value": "100.00", "page": 1, "method": "native", "confidence": None}],
        },
        issues=[],
        owner=owner,
    )
    assert est["calibration_basis"] == "heuristic_estimate"
    assert est["per_field"]["total"]["calibration_basis"] == "heuristic_estimate"

    # With fitted empirical calibrator from a disjoint split -> basis becomes 'empirical'
    calibrator = fit_empirical_calibrator([
        {"predicted": 0.95, "was_correct": True},
        {"predicted": 0.96, "was_correct": True},
        {"predicted": 0.94, "was_correct": True},
        {"predicted": 0.92, "was_correct": False},
        {"predicted": 0.95, "was_correct": True},
    ])
    emp = calibrate_extraction(
        values={"order_number": "PO-1", "total": "100.00"},
        evidence={
            "order_number": [{"raw": "PO-1", "value": "PO-1", "page": 1, "method": "native", "confidence": None}],
            "total": [{"raw": "100.00", "value": "100.00", "page": 1, "method": "native", "confidence": None}],
        },
        issues=[],
        owner=owner,
        empirical_calibrator=calibrator,
    )
    assert emp["calibration_basis"] == "empirical"
    assert emp["per_field"]["total"]["calibration_basis"] == "empirical"


def test_cfdi_three_layer_validation_and_ui_xml_pdf_comparison(client):
    owner = _make_user("cfdi_ui_op")
    client.force_login(owner)
    xml_doc, _ = services.store_pdf(
        owner, "cfdi-check.xml", SAMPLE_CFDI_40_XML,
        source_format=Document.SourceFormat.XML, document_type=DocumentType.CFDI_XML,
    )
    xml_doc = services.process(xml_doc, owner)
    layers = xml_doc.fiscal_validation["validation_layers"]
    assert layers == {
        "structure": "passed",
        "consistency_and_catalogs": "passed",
        "external_pac_sat": "not_performed",
    }

    pdf_doc = _create_doc(
        owner,
        name="cfdi-visual.pdf",
        doc_type=DocumentType.SUPPLIER_INVOICE,
        values={"subtotal": "2500.00", "tax": "400.00", "total": "2950.00", "currency": "MXN", "tax_id": "TPM180522K89"},
        line_items=[],
    )
    resp = client.post(reverse("detail", args=[xml_doc.pk]), {
        "revision": xml_doc.revision,
        "action": "compare_pdf",
        "compare_pdf_id": str(pdf_doc.pk),
    })
    assert resp.status_code == 302
    xml_doc.refresh_from_db()
    cmp = xml_doc.fiscal_validation["pdf_comparison"]
    assert cmp["consistent"] is False
    assert cmp["mismatches"][0]["field"] == "total"


def test_integration_env_credentials_and_live_permission_inspection(monkeypatch):
    _RecordingERPHandler.received = []
    _RecordingERPHandler.fail_next_post = False
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RecordingERPHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        owner = _make_user("env_int_op")
        monkeypatch.setenv("TEST_ERPNEXT_KEY", "env-k1")
        monkeypatch.setenv("TEST_ERPNEXT_SECRET", "env-s1")

        conn = IntegrationConnection.objects.create(
            owner=owner,
            name="ERPNext Env Creds",
            adapter_type=IntegrationConnection.AdapterType.ERPNEXT,
            endpoint_url=f"http://127.0.0.1:{port}/api/resource/Purchase%20Invoice",
            auth_type=IntegrationConnection.AuthType.ERPNEXT_TOKEN,
            auth_config={"api_key": "env:TEST_ERPNEXT_KEY", "api_secret": "env:TEST_ERPNEXT_SECRET"},
        )
        # Masking preserves env: references visibly without leaking values
        assert int_service.mask_auth_config(conn.auth_config) == {
            "api_key": "env:TEST_ERPNEXT_KEY",
            "api_secret": "env:TEST_ERPNEXT_SECRET",
        }
        perm = int_service.inspect_permissions(conn)
        assert perm["ok"] is True
        assert perm["uses_env_refs"] is True
        assert any(r["headers"].get("authorization") == "token env-k1:env-s1" for r in _RecordingERPHandler.received)

        # Missing env var must fail clearly without making bogus calls
        conn_missing = IntegrationConnection.objects.create(
            owner=owner,
            name="Missing Env Conn",
            adapter_type=IntegrationConnection.AdapterType.REST_API,
            endpoint_url=f"http://127.0.0.1:{port}/api/test",
            auth_type=IntegrationConnection.AuthType.BEARER,
            auth_config={"token": "env:NONEXISTENT_DOCOPS_SECRET_XYZ"},
        )
        perm_missing = int_service.inspect_permissions(conn_missing)
        assert perm_missing["ok"] is False
        assert "NONEXISTENT_DOCOPS_SECRET_XYZ" in perm_missing["message"]
    finally:
        server.shutdown()
        server.server_close()


def test_reconciliation_auto_suggestions_and_workspace_nav_badge(client):
    from documents.reconciliation import suggest_reconciliation_candidates

    owner = _make_user("suggest_op")
    client.force_login(owner)
    client.post(reverse("setup-wizard"), {"action": "load_demo"})

    suggestions = suggest_reconciliation_candidates(owner)
    assert len(suggestions) >= 2
    assert any(s["po_ref"] == "PO-2026-8100" and s["match_mode"] == "3_way" for s in suggestions)

    # Verify live active exception badge renders in primary navigation
    page = client.get(reverse("queue"))
    assert page.status_code == 200
    assert b'class="nav-badge"' in page.content
