# DocOps QA — Enterprise Procurement Document Intelligence Platform

[![CI](https://github.com/alexanderlopezz26/docops-qa/actions/workflows/ci.yml/badge.svg)](https://github.com/alexanderlopezz26/docops-qa/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/alexanderlopezz26/docops-qa)](https://github.com/alexanderlopezz26/docops-qa/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12–3.15](https://img.shields.io/badge/Python-3.12%E2%80%933.15-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform: Windows x64](https://img.shields.io/badge/Portable-Windows%20x64-0078D6?logo=windows&logoColor=white)](docs/portable-windows.md)

**Idioma / Language:** [Español](README.md) · [English](README.en.md)

**DocOps QA** is a local-first enterprise **Django** and **PostgreSQL** platform that transforms procurement documents (**purchase orders, supplier invoices, goods receipts, CFDI 4.0 XML, credit notes, delivery notes, and account statements**) into structured, calibrated, reconciled, auditable records ready for ERP integration or **CSV / JSON / Excel (`.xlsx`)** export. It preserves local execution and Windows x64 portability, bounded **PDFium + Tesseract** OCR (with optional **RapidOCR**), visual bounding-box evidence highlighting, independent review with **Segregation of Duties (SoD)**, and full **ES / EN** internationalization.

---

## Key Capabilities

| Module | Description |
| --- | --- |
| **2-Way & 3-Way Reconciliation** | Matching engine (`documents/reconciliation.py`) across Purchase Orders, Goods Receipts (GRN), and Supplier Invoices. Handles fuzzy product descriptions, vendor SKU alias cross-references (`Vendor.sku_mappings`), partial receipts, multi-PO invoices, and hierarchical tolerances (`field > document_type > vendor > company`). Detects 8 discrepancy classes and **never** declares a match solely on equal grand totals. |
| **Exception Workbench & SoD** | Prioritized inbox (`/exceptions/`) with reviewer assignment, escalation, comments, evidence, optimistic `revision` locking (`409`), and **Segregation of Duties** enforcement (`403` when preparers or editors attempt to approve restricted exceptions). |
| **Calibrated Confidence & Risk Policies** | Per-field and per-document-type calibration (`documents/calibration.py`) without arbitrary global thresholds, mandatory review on critical fields, unknown-format detection (`unknown_format`), `auto_approved` / `human_review` / `rejected` routing policies, and empirical per-field/per-vendor precision, ECE, and False-Accept Rate analytics (`/analytics/`). |
| **Multi-Document & Isolated CFDI 4.0** | Classification and reusable templates for POs, invoices, goods receipts, credit notes, delivery notes, and account statements (`documents/document_types.py`). Isolated Mexican **SAT CFDI 4.0** XML validator (`documents/fiscal_mx.py`) with XXE protection, structural/arithmetic/Anexo 20 catalog checks, XML-vs-PDF cross-checking, and an explicit legal disclaimer (does not certify fiscal validity, perform timbrado, or replace PAC/SAT verification). |
| **Enterprise Integrations & Native Excel** | Connectors console (`/integrations/`) for **REST API**, **Webhook (HMAC-SHA256)**, **ERPNext**, **Odoo**, and **CSV / native Excel (`.xlsx` zero-dependency OOXML)** with live connectivity tests, field mapping, dry-run previews, idempotent deduplication, retries, diagnostics, and credential masking. |
| **Scalable Persistent Job Queue (up to 50 files)** | Durable `ProcessingJob` queue (`documents/job_queue.py` + `manage.py run_docops_worker`) with per-document states, duplicate prevention, cancellation, controlled retries, restart recovery (`recover_stale_jobs`), and strict per-document fault isolation inside bounded OCR subprocesses (`512 MiB` / `35 s`). |
| **Setup Wizard, Demo Onboarding & UI/UX** | Guided setup wizard (`/setup/`), vendor catalog (`/vendors/`), 1-click full enterprise demo dataset, 3-state segmented theme selector with circular reveal, zero FOUC, WCAG 2.2 AA light/dark modes, and responsive layouts verified in Playwright (`360px`–`1440px`, `overflowX === 0`). |

---

## Architecture

```mermaid
flowchart LR
    Browser["Bilingual ES/EN UI + /api/v1/\n(BBox Review, Reconciliation, Exceptions)"] <--> Django["Django + Waitress\n(Local / Web / Portable)"]
    Launcher["DocOps.exe Tray Launcher\n(DPAPI Profiles + Opt-in Tunnel)"] --> Django
    Django <--> PG[("PostgreSQL 18\nLocks, Audit & ProcessingJob")]
    Django --> Worker["Bounded Subprocess Worker\n(512 MiB / 35 s)"]
    Worker --> PDFium["pypdfium2 + Tesseract\n(Optional RapidOCR)"]
    Django --> CFDI["Isolated SAT CFDI 4.0 Validator\n(XXE-Safe XML + Catalogs)"]
    PDFium --> Cal["Per-Field Calibration & Risk Policy"]
    CFDI --> Cal
    Cal --> Recon["2-Way / 3-Way Reconciliation\n(PO <-> GRN <-> Invoice)"]
    Recon --> Exc["Exception Workbench (SoD)"]
    Exc --> ERP["Enterprise Integrations\n(REST, HMAC Webhook, ERPNext, Odoo, .xlsx)"]
```

```text
├── config/            # Django settings, PostgreSQL profiles, deployment checks, runtime paths, Cloudflare Tunnel
├── documents/         # Models, spatial extraction, OCR, calibration, reconciliation, exceptions, CFDI 4.0, persistent queue, integrations
├── launcher/          # Self-contained Windows x64 tray launcher (DocOps.exe)
├── locale/            # Compiled Django message catalogs (ES / EN)
├── templates/         # Responsive HTML templates (queue, BBox/XML detail, reconciliation, exceptions, vendors, integrations, analytics, setup)
├── static/            # Semantic token Design System and Vanilla JS under strict CSP
├── scripts/           # Preserved & expanded benchmarks, OCR/layout evaluators, Windows portable build script
├── docs/              # Enterprise operational guide, empirical evidence, portable guide, maintenance, CI/CD
├── tests/             # Automated pytest suite (domain, extraction, reconciliation, SoD, CFDI 4.0, live HTTP integrations, persistent queue, PostgreSQL)
├── manage.py          # Standard Django management CLI (includes run_docops_worker, create_operator, set_reviewer)
└── docops_server.py   # WSGI entrypoint (Waitress) for portable execution
```

See [ARCHITECTURE.md](ARCHITECTURE.md), the operational guide in [docs/enterprise-procurement-guide.md](docs/enterprise-procurement-guide.md), the ERP connector evaluation in [docs/erp-connector-evaluation.md](docs/erp-connector-evaluation.md), the offline tour in [docs/architecture-tour.html](docs/architecture-tour.html), and extraction documentation in [docs/product-rd-features.md](docs/product-rd-features.md).

---

## Quick Start — Windows Portable (No Installation)

1. Download **`DocOps-Portable-Windows-x64.zip`** and its `.sha256` checksum from [GitHub Releases](https://github.com/alexanderlopezz26/docops-qa/releases/latest).
2. Extract the full folder and launch **`DocOps.exe`**.
3. On first launch, choose your persistent data directory and configure a local or remote PostgreSQL profile (credentials are encrypted per-user with Windows DPAPI).

See [docs/portable-windows.md](docs/portable-windows.md) for OCR discovery, PostgreSQL profiles, opt-in Cloudflare Tunnel setup, and reproducible builds (`scripts/build_portable_windows.ps1`).

---

## Quick Start — Development from Source

Recommended Windows x64 setup: **CPython 3.15** (CI verifies the full **Python 3.12–3.15** matrix against PostgreSQL 18), **PowerShell 7**, **PostgreSQL 18**, and **Tesseract OCR** with `eng` and `spa` language packs.

```powershell
py -3.15 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install --only-binary=:all: -r requirements.txt
& $python -m pip check

# Initialize an isolated local PostgreSQL cluster under .runtime/
.\scripts\start_local_db.ps1
. .\.runtime\local-env.ps1

# Optional: point to tesseract.exe if not on PATH
# $env:DOCOPS_TESSERACT = "C:\Program Files\Tesseract-OCR\tesseract.exe"

& $python manage.py migrate
& $python manage.py runserver 127.0.0.1:8000 --noreload
```

Open `http://127.0.0.1:8000/`, open **Setup (`/setup/`)**, and click **Load enterprise demo dataset** to execute a reproducible end-to-end procurement walkthrough: ingestion → extraction → SAT CFDI 4.0 validation → 3-way matching → exception ticket with SoD → independent approval → ERP/Excel export.

### Persistent Job Queue Worker & Independent Reviewer Roles

```powershell
# Create an independent reviewer account to test Segregation of Duties (SoD)
& $python manage.py create_operator demo-reviewer
& $python manage.py set_reviewer demo-reviewer

# Drain persistent processing jobs (one-shot or polling)
& $python manage.py run_docops_worker --once
```

---

## Key UI Routes & REST API (`/api/v1/`)

Authenticated with Django session cookies and `X-CSRFToken` on writes. Mutations enforce optimistic concurrency control via `revision`.

| Method | Route | Purpose |
| --- | --- | --- |
| `GET`, `POST` | `/reconciliation/`, `/reconciliation/{id}/` | 2-way & 3-way matching hub with line-level evidence |
| `GET`, `POST` | `/exceptions/`, `/exceptions/{id}/` | Exception workbench with assignment, escalation, comments, and SoD |
| `GET`, `POST` | `/vendors/`, `/integrations/`, `/analytics/`, `/setup/` | Vendor catalog & tolerances, ERP connectors, analytics/queue, and setup wizard |
| `GET` | `/documents/exports/xlsx/` | Native multi-sheet Excel (`.xlsx`) export with formula neutralization |
| `GET`, `POST` | `/api/v1/documents/` | List owned documents or upload a PDF / CFDI 4.0 XML |
| `POST` | `/api/v1/documents/batch/` | Queue batches of 1–50 PDFs/XMLs on the persistent job queue |
| `GET` | `/api/v1/documents/batch/{id}/` | Poll batch progress and per-document results |
| `GET` | `/api/v1/documents/{id}/`, `.../fields/` | Read status, values, issues, calibrated confidence, and bounding boxes |
| `POST` | `/api/v1/documents/{id}/process/` | Resume or retry extraction |
| `POST` | `/api/v1/reconciliation/` | Execute 2-way or 3-way reconciliation via JSON |
| `GET` | `/api/v1/exceptions/` | List active exceptions and Segregation of Duties flags |
| `GET`, `POST` | `/api/v1/reviews/`, `.../assign/`, `.../return/`, `.../corrections/`, `.../approve/` | Independent review and approval lifecycle |
| `GET`, `POST` | `/api/v1/documents/{id}/export/`, `/api/v1/documents/exports/` | Approved JSON/CSV export (single or 1–20 orders) |

---

## Empirical Evaluation & Benchmarks

Existing benchmarks remain intact and reproducible alongside an expanded unseen-vendor stress suite (`scripts/evaluate_enterprise_benchmark.py`, with live Tesseract OCR):

| Benchmark dataset | Scope | Verified metrics |
| --- | --- | --- |
| **Northwind POs (Apache-2.0)** | 20 external PDFs | `100%` order/date/supplier/line-item detection; p50 `364 ms`, p95 `405 ms`, `163.0 docs/min` |
| **Multi-Vendor Realistic POs (7 layouts)** | 38 B2B PDFs | `100%` field accuracy, `100%` line-item counts & totals, review F1 `1.00`, `0` critical errors not deferred; p50 `362 ms` |
| **Enterprise Unseen Stress Suite** | 7 unseen-vendor cases (2-page fragmented PO, clean & discrepant invoices, credit note, CFDI 4.0 XML, 180° rotated scan, degraded noisy scan) | `90.57%` overall field accuracy (`100%` on native/XML/rotated-180°; `28.6%` on degraded noisy scan safely deferred); `28.6%` auto-eligible / `71.4%` human review; **`0` false accepts** |

> Results on these bounded benchmarks are reproducible within their test scope and must **not** be generalized to arbitrary unseen enterprise document layouts. Historical held-out baseline metrics (seed `730031`) are preserved in [docs/extraction-evidence.md](docs/extraction-evidence.md).

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe scripts/evaluate_enterprise_benchmark.py --output artifacts/enterprise-benchmark.json
```

---

## Testing, CI & Licenses

```powershell
& $python manage.py check
& $python manage.py makemigrations --check --dry-run
$env:DOCOPS_TEST_POSTGRES = "1"
& $python -m pytest -q
```

- **CI (`.github/workflows/ci.yml`)**: runs **Ruff**, **Bandit SAST**, `pip check`, Python compilation, Django system/migration checks, `collectstatic`, `pytest` with coverage (`pytest-cov`) across **Python 3.12–3.15** against **PostgreSQL 18** and SQLite, plus a Windows x64 portable smoke test. See [docs/ci-cd.md](docs/ci-cd.md) and [docs/maintenance.md](docs/maintenance.md).
- **Licenses**: DocOps QA is released under the [MIT License](LICENSE). Key dependencies: Django and `pytest-django` (BSD-3-Clause), `pytest` (MIT), `psycopg` (LGPL-3.0-only), Pillow (MIT-CMU), ReportLab (BSD), `pypdfium2` (BSD-3-Clause / Apache-2.0), and Tesseract OCR (Apache-2.0). See [CHANGELOG.md](CHANGELOG.md) and [SECURITY.md](SECURITY.md).
