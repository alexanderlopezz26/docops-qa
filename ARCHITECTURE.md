# Architecture

```mermaid
flowchart LR
    A["Authenticated Upload\n(PDF or CFDI 4.0 XML, 1-50 batch)"] --> B["Validate, Deduplicate & Enqueue\n(ProcessingJob + Idempotency)"]
    B --> C[("PostgreSQL 18\nTransactions, Row Locks & Audit")]
    C --> D["Bounded PDFium Worker\n(512 MiB / 35s Timeout)"]
    D --> E["Native Text or Local OCR\n(Tesseract / Optional RapidOCR)"]
    B --> FX["Isolated SAT CFDI 4.0 Validator\n(XXE-Safe XML + SAT Catalogs)"]
    E --> F["Multi-Doc Extraction & Calibration\n(Field Thresholds + Risk Policy)"]
    FX --> F
    F --> R["2-Way / 3-Way Reconciliation\n(PO <-> GRN <-> Invoice + Tolerances)"]
    R --> X["Exception & Approval Workbench\n(SoD + Revision Lock + Escalation)"]
    X --> H["Approved Snapshot / Case"]
    H --> I["Enterprise Integrations\n(REST, HMAC Webhook, ERPNext, Odoo, CSV / .xlsx)"]
    F --> C
    R --> C
    X --> C
    I --> C
```

## Responsibility and state

Django templates and the JSON API share the core workflow in `documents/services.py` alongside focused domain modules (`document_types.py`, `fiscal_mx.py`, `calibration.py`, `reconciliation.py`, `exceptions.py`, `job_queue.py`, `integrations.py`, `xlsx_export.py`). Each upload belongs to its uploader. Explicit assignments grant active members of the reviewer group access to raster previews, extracted values, exceptions, and audit history. Source downloads and approved exports remain scoped to the owner.

| Record | Responsibility |
| --- | --- |
| Document | Owner, document type, source format (`pdf`/`xml`), SHA-256, status, revision, values, line items, issues, calibrated confidence summary, isolated fiscal validation, reconciliation status, risk decision, and review assignment |
| SourcePDF | Private PDF/XML bytes stored separately from frequently queried metadata |
| RejectedUpload | Actor and reason for authenticated uploads rejected before storage |
| ExtractionRun | Method, version, duration, normalized values, field evidence (with bounding boxes), line items, and errors |
| AuditEvent | Actor, timestamp, and upload, retry, correction, assignment, return, approval, or exception details |
| ApprovedRecord | Immutable approved snapshot with approver, timestamp, values, and line items |
| Vendor & TolerancePolicy | Approved supplier catalog (tax IDs, aliases, SKU mappings) and hierarchical tolerances (`field > doc_type > vendor > company`) |
| ReconciliationCase & ReconciliationDiscrepancy | 2-way/3-way matching state, participating POs/GRNs/invoices, line-level match evidence, and discrepancy explanations |
| ExceptionTicket & ExceptionComment | Prioritized exception workbench with optimistic `revision` locking, escalation, and Segregation of Duties (SoD) enforcement |
| FieldCalibrationMetric | Predicted calibrated confidence vs human-verified outcomes for ECE, per-field/per-vendor precision, and False-Accept Rate tracking |
| ProcessingJob | Durable job queue records supporting batches up to 50 files, fault isolation, retries, cancellation, and crash recovery |
| IntegrationConnection & IntegrationSyncLog | External ERP/webhook/export connectors with masked credentials, dry-run previews, idempotency keys, retries, and diagnostics |
| OrganizationSetup | Guided setup wizard state and 1-click enterprise demo onboarding tracking |

## Independent review and Segregation of Duties

The review state tracks document responsibility independently of extraction status. Assignments, returns, corrections, and approvals take a PostgreSQL row lock (`select_for_update`) and verify the current `revision`. In the **Exception Workbench**, restricted tickets (duplicates, fiscal findings, or amounts above `TolerancePolicy.require_segregation_above`) enforce **Segregation of Duties**: neither `prepared_by` nor any user who recorded an `uploaded` or `corrected` audit event on the underlying documents can approve the exception (`403 segregation_of_duties_violation`).

## Reconciliation and anti-shortcut invariant

`documents/reconciliation.py` matches Purchase Orders, Goods Receipts, and Supplier Invoices (including consolidated multi-PO invoices and partial receipts) using SKU cross-references (`Vendor.sku_mappings`) and weighted fuzzy product matching (token Jaccard + `SequenceMatcher`). Two documents are **never** marked matched solely because their grand totals match; every match requires vendor corroboration, currency alignment, and line-level evidence.

## Calibrated confidence and fiscal isolation

- `documents/calibration.py` replaces single global OCR thresholds with per-field, per-document-type calibrated thresholds, critical-field review enforcement, unknown-format detection, and opt-in risk routing (`auto_approved` / `human_review` / `rejected`).
- `documents/fiscal_mx.py` isolates Mexican SAT CFDI 4.0 XML parsing and Anexo 20 catalog checks from generic procurement extraction so future fiscal jurisdictions can plug in cleanly. It explicitly reports `is_fiscal_certification: False` and `is_pac_timbrado: False`.

## Defensive parsing and scalable job isolation

Django caps request length and file count (`DATA_UPLOAD_MAX_NUMBER_FILES = 50`, `UploadLimit.BATCH_LIMIT = 100 MiB`). PDFium runs in a short-lived child process with a scoped temporary directory, reduced environment, 512 MiB memory bound (Windows Job Object / POSIX `rlimit`), and 35-second deadline. Each document in a batch executes as an isolated `ProcessingJob` so an OCR or PDF failure never halts sibling items; stale `running` jobs are safely recovered on worker restart via `recover_stale_jobs()` or `manage.py run_docops_worker`.

The browser receives a strict CSP (`script-src 'self'`), CSRF protection covers writes, integration URLs reject non-HTTP(S) schemes and cloud metadata IPs, and both CSV and native `.xlsx` exports neutralize spreadsheet formula prefixes.

See [docs/enterprise-procurement-guide.md](docs/enterprise-procurement-guide.md), the [offline architecture tour](docs/architecture-tour.html), and the [maintenance guide](docs/maintenance.md).
