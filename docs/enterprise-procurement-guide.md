# Enterprise Procurement Document Intelligence — Operational Guide

This operational guide documents the enterprise procurement workflow in **DocOps QA**: multi-document ingestion, calibrated confidence & risk policies, 2-way and 3-way reconciliation, exception governance with Segregation of Duties (SoD), isolated Mexican SAT CFDI 4.0 structural validation, enterprise integrations, persistent background processing, and empirical benchmarking.

---

## 1. End-to-End Reproducible Demo Walkthrough

DocOps ships with a deterministic 1-click onboarding dataset so teams can rehearse the full procurement lifecycle without external credentials:

1. Open **Setup** (`/setup/`) and configure your organization profile (company name, base currency, fiscal jurisdiction).
2. Click **Install all procurement templates** to provision reusable bilingual templates for Purchase Orders, Supplier Invoices, Goods Receipts (GRN), Credit Notes, Delivery Notes / Albaranes, and Account Statements.
3. Click **Load enterprise demo dataset**. DocOps ingests and processes 7 documents and executes 2 three-way reconciliations:
   - **Scenario A (Clean 3-way match):** `PO-2026-8100-Northwind.pdf` + `GRN-2026-8100-Northwind.pdf` + `INV-2026-8100-Northwind.pdf` — matches across vendor-specific SKU mappings (`NW-OPT-24 -> SKU-OPT-01`, `NW-RAIL-AL -> SKU-RAIL-02`) and fuzzy product descriptions with line-level evidence.
   - **Scenario B (Discrepant 3-way match + Exception Ticket):** `PO-2026-8200-Aceros.pdf` + `GRN-2026-8200-Partial.pdf` (partial receipt: 10 of 15 units) + `INV-2026-8200-Discrepancy.pdf` (price variance + over-billing vs receipt + unauthorized extra line item) — flags `price_variance`, `qty_mismatch`, and `missing_line_item` and automatically opens a `CRITICAL` ticket in the **Exception workbench** (`/exceptions/`).
   - **Scenario C (Mexican SAT CFDI 4.0 XML):** `CFDI-40-TPM-2026-901.xml` — parses `cfdi:Comprobante`, validates structure, arithmetic, and official SAT catalogs, links PO reference `PO-2026-8300`, and displays the isolated fiscal validation panel.
4. Inspect the discrepancy in `/exceptions/`, assign or escalate to an independent reviewer (Segregation of Duties blocks the preparer from self-approving), approve or reject with an auditable rationale, and export via **Integrations** (`/integrations/`) or native multi-sheet Excel (`/documents/exports/xlsx/`).

---

## 2. Reconciliation Engine (`documents/reconciliation.py`)

- **Modes:** 2-way (`PO <-> Invoice`) and 3-way (`PO <-> Goods Receipt <-> Invoice`).
- **Supported complexity:** many-to-one invoices consolidating multiple POs, multiple partial goods receipts per PO, vendor SKU alias cross-references (`Vendor.sku_mappings`), and fuzzy description matching (weighted token Jaccard + `SequenceMatcher`).
- **Hierarchical tolerances (`TolerancePolicy`):** resolved in strict specificity order: `field_key > document_type > vendor > company default`. Covers unit price percentage & absolute tolerances, quantity tolerances, and arithmetic rounding tolerances.
- **Discrepancy detectors:** `qty_mismatch`, `missing_line_item`, `duplicate_invoice`, `price_variance`, `tax_amount_inconsistency`, `pending_receipt`, `incomplete_document`, `unknown_vendor`, and `currency_mismatch`.
- **Anti-total-shortcut invariant:** DocOps **never** declares documents matched merely because grand totals are numerically equal. Every match requires vendor corroboration, currency alignment, and line-item evidence with similarity scores and tolerance proofs.

---

## 3. Exception Workbench & Segregation of Duties (`documents/exceptions.py`)

- **Routes:** `/exceptions/`, `/exceptions/<uuid>/`, and `/api/v1/exceptions/`.
- **Concurrency protection:** all assignments, escalations, approvals, and rejections acquire a row-level lock (`select_for_update`) and verify `revision`, returning HTTP `409 stale_revision` on concurrent edits.
- **Segregation of Duties (SoD):** when a ticket is subject to SoD (duplicates, fiscal findings, or amounts exceeding `TolerancePolicy.require_segregation_above`), the engine verifies both `ticket.prepared_by` and `AuditEvent` history (`uploaded` / `corrected`) on all underlying documents. Any preparer or modifier attempting approval receives HTTP `403 segregation_of_duties_violation`.

---

## 4. Calibrated Confidence & Risk Policies (`documents/calibration.py`)

- **No single global threshold:** each field (`total`, `subtotal`, `order_number`, `invoice_number`, `supplier`, `tax_id`, `issue_date`, `currency`, etc.) carries its own calibrated auto-approval and review thresholds adjusted by document type and overridable via `TolerancePolicy`.
- **Calibration model:** transforms raw OCR scores (`0–100`) using a monotonic piecewise calibration curve (penalizing stacked layouts and rotated scans, rewarding arithmetic corroboration and known vendor matches, and blending empirical precision once at least 5 human-verified outcomes exist in `FieldCalibrationMetric`).
- **Unknown-format detection:** documents with low required-field coverage (`< 60%`) are flagged `unknown_format: True` and routed to `human_review`.
- **Risk routing:** `auto_approved` (opt-in only, zero discrepancies, known vendor, all critical fields above calibrated floor, within amount ceiling), `human_review`, or `rejected` (corrupt/encrypted/XXE payloads).
- **Analytics (`/analytics/` & `/analytics/?format=json`):** reports empirical accuracy by field and vendor, Expected Calibration Error (ECE), False-Accept Rate (FAR), auto-approval vs human-review percentages, and unknown-format counts.

---

## 5. Multi-Document Coverage & Isolated SAT CFDI 4.0 Validator

- **Generic procurement layer (`documents/document_types.py`):** classifies and extracts Purchase Orders, Supplier Invoices, Goods Receipts (GRN), Credit Notes, Delivery Notes / Albaranes, and Account Statements, including multi-PO reference extraction (`related_po_numbers`).
- **Jurisdiction-isolated Mexican fiscal layer (`documents/fiscal_mx.py`):**
  - Strictly decoupled from generic parsing so other jurisdictions can be added independently.
  - Rejects `<!DOCTYPE` and `<!ENTITY` declarations prior to XML parsing (XXE protection) and enforces a 4 MiB limit.
  - Validates CFDI `Version="4.0"`, RFC formats, postal codes, arithmetic consistency, `MetodoPago="PPD" => FormaPago="99"`, and official SAT Anexo 20 catalog codes (`c_TipoDeComprobante`, `c_MetodoPago`, `c_FormaPago`, `c_Moneda`, `c_Exportacion`, `c_UsoCFDI`, `c_RegimenFiscal`, `c_ObjetoImp`, `c_Impuesto`).
  - Supports XML-to-PDF cross-checking via `compare_cfdi_xml_and_pdf()`.
  - **Legal boundary:** `is_fiscal_certification` and `is_pac_timbrado` are always `False`. DocOps performs structural and catalog checks only and **does not** certify fiscal validity, perform PAC timbrado, or substitute official SAT/PAC verification.

---

## 6. Enterprise Integrations & Verified Live Evidence (`documents/integrations.py`, `documents/xlsx_export.py`)

| Adapter | Auth modes | Capabilities | Verification status |
| --- | --- | --- | --- |
| **REST API** (`rest_api`) | None, Bearer, Basic, API Key | URL validation (SSRF metadata block), connection test, field mapping, dry-run preview, idempotent push (`X-DocOps-Idempotency-Key`), retry on HTTP errors | **Live-tested** against local `ThreadingHTTPServer` in `tests/test_enterprise_procurement.py` (200 probe, dry-run, 503 transient failure -> retry 201, duplicate push deduplicated) |
| **Webhook (HMAC)** (`webhook`) | `X-DocOps-Signature: sha256=...` | Cryptographically signed JSON event delivery + idempotency + retries | **Live-tested** against local HTTP receiver verifying exact HMAC-SHA256 digest |
| **ERPNext** (`erpnext`) | `Authorization: token key:secret` | Maps to ERPNext `Purchase Invoice` / `Purchase Order` schema (`doctype`, `supplier`, `bill_no`, `items`) | **Live-tested** against local HTTP server validating ERPNext auth header & payload contract |
| **Odoo** (`odoo`) | JSON-RPC 2.0 credentials | Builds `account.move` `execute_kw` payload while masking credentials in stored logs | Contract & secret-masking verified |
| **CSV / Excel** (`csv_excel`) | Local export | Zero-dependency native multi-sheet `.xlsx` OOXML workbook (`Documents`, `Line_Items`, `Reconciliation`) + formula-injection neutralization | **Verified** via ZIP/OOXML inspection and formula-prefix assertion (`'=CMD|...`) |

No fictional credentials are used as proof of live external integration; secrets are masked (`••••`) in UI views and never persisted in sync payload logs.

---

## 7. Persistent Job Queue & Scalability (`documents/job_queue.py`)

- Batch capacity scaled from 10 to **50** files (`BATCH_MAX_FILES = 50`, `DATA_UPLOAD_MAX_NUMBER_FILES = 50`, `UploadLimit.BATCH_LIMIT = 100 MiB`).
- Every queued document gets a durable `ProcessingJob` keyed by `idempotency_key` (`docops:job:<owner>:<checksum>`) to prevent duplicate active jobs.
- **Fault isolation:** each job runs inside its own bounded PDFium/OCR subprocess (`512 MiB` memory limit / 35 s timeout). A corrupt PDF or OCR failure marks only that job and document as `failed` without interrupting remaining items in the batch.
- **Operations:** cancel queued jobs, retry failed/cancelled jobs, recover orphaned `running` jobs after restarts (`recover_stale_jobs`), or run a dedicated worker process:

```powershell
python manage.py run_docops_worker --once
# Or continuous polling:
python manage.py run_docops_worker --poll-seconds 2.0 --limit 50 --stale-seconds 120
```

---

## 8. Empirical Benchmark Summary (`scripts/evaluate_enterprise_benchmark.py`)

Run the full preserved + expanded benchmark suite:

```powershell
$env:PYTHONPATH = "."
python scripts/evaluate_enterprise_benchmark.py --output artifacts/enterprise-benchmark.json
```

Verified measurements (Windows x64, Python 3.15, local Tesseract OCR):

| Benchmark dataset | Scope | Verified result | Notes |
| --- | --- | --- | --- |
| **Northwind POs (Apache-2.0)** | 20 external PDFs | `100%` order/date/supplier/line-items detection; p50 `364 ms`, p95 `405 ms`, `163.0 docs/min` | Preserved historical reproducibility |
| **Multi-Vendor Realistic POs** | 38 PDFs across 7 B2B layouts | `100%` field accuracy, `100%` line-item count & totals, review F1 `1.00`, `0` critical errors not deferred; p50 `362 ms` | Preserved historical reproducibility |
| **Enterprise Unseen Stress Suite** | 7 unseen-vendor cases (2-page fragmented PO, clean & discrepant invoices, credit note, CFDI 4.0 XML, 180° rotated scan, noisy low-quality scan) | `90.57%` overall field accuracy (`100%` on multipage/invoice/credit-note/CFDI/rotated-180°; `28.6%` on degraded noisy scan safely deferred); `28.6%` auto-eligible / `71.4%` human review; **`0` false accepts** | Results apply strictly to this benchmark corpus and must not be generalized to all arbitrary enterprise layouts |
