# DocOps QA — Purchase-Order Extraction & Human-in-the-Loop QA Platform

[![CI](https://github.com/alexanderlopezz26/docops-qa/actions/workflows/ci.yml/badge.svg)](https://github.com/alexanderlopezz26/docops-qa/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/alexanderlopezz26/docops-qa)](https://github.com/alexanderlopezz26/docops-qa/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12–3.15](https://img.shields.io/badge/Python-3.12%E2%80%933.15-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform: Windows x64](https://img.shields.io/badge/Portable-Windows%20x64-0078D6?logo=windows&logoColor=white)](docs/portable-windows.md)

**Idioma / Language:** [Español](README.md) · [English](README.en.md)

**DocOps QA** is a local-first **Django** and **PostgreSQL** platform that turns native and scanned purchase-order PDFs into reviewed, auditable records ready for **CSV / JSON** handoff. It combines multi-layout spatial header and line-item extraction, bounded local OCR (**PDFium** + **Tesseract**, with optional **RapidOCR**), visual bounding-box evidence highlighting, independent two-account review (*Human-in-the-Loop*), **full ES / EN internationalization**, and a self-contained Windows x64 portable build.

---

## Key Capabilities

| Module | Description |
| --- | --- |
| **Spatial & Line-Item Extraction** | 5-pass spatial parser (native PDFium text + Tesseract OCR `eng`/`spa`/`spa+eng`), automatic rotated-page recovery, structured `line_items` table extraction, and `Decimal` arithmetic reconciliation. |
| **Visual HITL Review & Audit** | CSP-safe bounding-box overlays on PDF page previews, optimistic concurrency control (`revision`), independent two-account approval workflow, and transactional PostgreSQL audit trails. |
| **Configurable Templates & Dry-Run** | Custom document profiles with field aliases/synonyms, data types, date-order rules (deliberately deferring ambiguous numeric dates such as `03/04/2026` to human review), OCR language allowlists, zero-write template dry-run (`/templates/<id>/test/`), and audited alias promotion during review. |
| **Batch Uploads & Exports** | Bounded asynchronous multi-PDF uploads (`BatchUpload`), exact SHA-256 and business duplicate detection (`order_number` + supplier), and single or multi-order spreadsheet-safe CSV / JSON exports. |
| **Full ES / EN i18n & Resilience** | Complete Django translation catalog (`django.po`/`django.mo`), localized error pages (`403`/`404`/`500`), localized HTTP `503` recovery when PostgreSQL is unavailable (preserving strict JSON API contracts), and Light / Dark / System themes. |
| **Versioned REST API (`/api/v1/`)** | Session + CSRF authenticated endpoints for uploads, batches, review workflows, assignments, returns, approvals, and exports. |
| **Windows x64 Portable Build** | Self-contained `DocOps-Portable-Windows-x64.zip` with native tray launcher (`DocOps.exe`), embedded CPython 3.14.11, up to 5 **DPAPI**-encrypted PostgreSQL profiles, and opt-in **Cloudflare Tunnel + 6-digit PIN** remote access. |

---

## Architecture

```mermaid
flowchart LR
    Browser["Browser / Standalone Window\n(ES/EN + Visual BBox HITL)"] <--> Django["Django + Waitress\n(Local HTTP + /api/v1/)"]
    Launcher["Windows Tray Launcher\n(DocOps.exe + DPAPI Profiles)"] --> Django
    Django <--> PG[("PostgreSQL 18\nTransactions, Locks & Audit")]
    Django --> Worker["Bounded Subprocess Worker\n(512 MiB / Timeout)"]
    Worker --> PDFium["pypdfium2\nNative Text & Raster"]
    Worker --> OCR["Tesseract OCR (eng/spa)\n(Optional RapidOCR)"]
```

```text
├── config/            # Django settings, PostgreSQL profiles, deployment checks, runtime paths, Cloudflare Tunnel
├── documents/         # Models, spatial extraction domain, OCR adapters, bounded worker, services, views
├── launcher/          # Self-contained Windows x64 tray launcher (DocOps.exe)
├── locale/            # Compiled Django message catalogs (ES / EN)
├── templates/         # HTML templates (queue, BBox detail review, batches, templates, 403/404/500/503)
├── static/            # Styles and vanilla JS under strict CSP
├── scripts/           # Benchmark generators, OCR/layout evaluators, and Windows portable build script
├── docs/              # Architecture, empirical extraction evidence, portable guide, maintenance, CI/CD
├── tests/             # Automated pytest suite (domain, extraction, workflow, access, i18n, PostgreSQL)
├── manage.py          # Standard Django management CLI
└── docops_server.py   # WSGI entrypoint (Waitress) for portable execution
```

See [ARCHITECTURE.md](ARCHITECTURE.md), the offline navigable tour in [docs/architecture-tour.html](docs/architecture-tour.html), and extraction / benchmark documentation in [docs/product-rd-features.md](docs/product-rd-features.md).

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
& $python -m scripts.generate_documents
& $python manage.py runserver 127.0.0.1:8000 --noreload
```

Open `http://127.0.0.1:8000/`. On an empty database, DocOps QA opens local operator registration with an option to seed synthetic demo purchase orders.

### Two-Account Independent Review Demo

```powershell
& $python manage.py create_operator demo-reviewer
& $python manage.py set_reviewer demo-reviewer
```

1. Signed in as your operator account, upload `data/generated/po-00064.pdf`, fix **Total** (`797.07` → `792.07`), save with a note, and assign `demo-reviewer`.
2. Sign in as `demo-reviewer` in a second browser profile, open **Assigned reviews**, inspect the highlighted source evidence (*bounding box*), and return or approve the order.
3. Back in the owner account, export the approved **CSV / JSON** snapshot and inspect the full **Audit history**.

---

## REST API (`/api/v1/`)

Authenticated with Django session cookies and `X-CSRFToken` on writes. Review mutations require the current `revision` to guard against concurrent edits.

| Method | Route | Purpose |
| --- | --- | --- |
| `GET`, `POST` | `/api/v1/documents/` | List owned documents or upload a PDF |
| `POST` | `/api/v1/documents/batch/` | Upload a bounded batch of 1–10 PDFs asynchronously |
| `GET` | `/api/v1/documents/batch/{id}/` | Poll batch progress and per-document results |
| `GET` | `/api/v1/documents/{id}/` | Read status, extraction summary, line items, and audit history |
| `GET` | `/api/v1/documents/{id}/fields/` | Read extracted values, issues, and bounding-box evidence |
| `POST` | `/api/v1/documents/{id}/process/` | Resume or retry extraction |
| `GET` | `/api/v1/reviews/` | List pending reviews (`?scope=assigned` for reviewer assignments) |
| `POST` | `/api/v1/reviews/{id}/assign/` | Assign or reassign an independent reviewer |
| `POST` | `/api/v1/reviews/{id}/return/` | Return an order for corrections |
| `POST` | `/api/v1/reviews/{id}/corrections/` | Save field corrections and reason |
| `POST` | `/api/v1/reviews/{id}/approve/` | Approve the snapshot at the current revision |
| `GET` | `/api/v1/documents/{id}/export/?format=json` | Download approved JSON or CSV (`format=csv`) |
| `POST` | `/api/v1/documents/exports/` | Download a consolidated CSV for 1–20 `document_ids` |

---

## Empirical Evaluation & Benchmarks

Reproducible results on the historical held-out baseline (seed `730031`, 24 unique orders with duplicates excluded) are documented in [docs/extraction-evidence.md](docs/extraction-evidence.md):

| Held-out metric (pre-human review) | Native text only | Native text + OCR |
| --- | ---: | ---: |
| Exact fields (clean supported orders) | 48/84 (57.1%) | **84/84 (100%)** |
| Exact fields (all orders) | 84/168 (50.0%) | **130/168 (77.4%)** |
| Deferral precision / recall | 18/18 / 18/18 | **12/12 / 12/12** |
| Critical extraction errors reaching ready state | 0/24 | **0/24** |
| Extraction latency p50 / p95 | 390 / 533 ms | 530 / 1,187 ms |

Run the reproducible multi-vendor benchmark (38 POs across 7 B2B layouts):

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe scripts/evaluate_real_benchmark.py --output artifacts/benchmark.json
```

---

## Engineering Lessons & Scope

- **OCR confidence ≠ correctness**: a field can have high OCR confidence and still be wrong. Exact matching measures extraction quality, while missing fields, conflicting evidence, and arithmetic checks determine whether an operator should inspect a result.
- **Concurrency & auditability**: PostgreSQL row locks serialize review writes, optimistic `revision` checks catch stale views, and storing the approved snapshot in the same transaction as its audit event guarantees traceability.
- **Local mode vs. shared server**: **Local mode** is the supported default. **Do not set `DOCOPS_DEPLOYMENT_MODE=server`** for team operation until workspace isolation, invitations, administrator member management, and a durable multi-worker OCR queue pass release gates (see [docs/shared-server-architecture.md](docs/shared-server-architecture.md) and [docs/shared-server-runbook.md](docs/shared-server-runbook.md)).
- **Web / Docker HTTPS deployment**: behind a TLS reverse proxy (Hugging Face Spaces, Render, AWS ALB, or Nginx), set `DOCOPS_HTTPS_ONLY=1`, `DATABASE_URL=postgresql://...` (with `DOCOPS_USE_SYSTEM_CA=1` on Linux to use the system CA bundle), and `${PORT:-8000}` (defaults to `0` for local runs). Includes 1-click realistic B2B sample loading (`/samples/load/`), Drag & Drop PDF dropzone, Bandit SAST in CI, and optional `.github/workflows/deploy-web.yml`.

---

## Testing, CI & Licenses

```powershell
& $python manage.py check
& $python manage.py makemigrations --check --dry-run
$env:DOCOPS_TEST_POSTGRES = "1"
& $python -m pytest -q
```

- **CI (`.github/workflows/ci.yml`)**: runs **Ruff**, `pip check`, Python compilation, Django system/migration checks, `pytest` with coverage (`pytest-cov`) across **Python 3.12–3.15** against **PostgreSQL 18** and SQLite, plus a Windows x64 portable smoke test. See [docs/ci-cd.md](docs/ci-cd.md) and [docs/maintenance.md](docs/maintenance.md).
- **Licenses**: DocOps QA is released under the [MIT License](LICENSE). Key dependencies: Django and `pytest-django` (BSD-3-Clause), `pytest` (MIT), `psycopg` (LGPL-3.0-only), Pillow (MIT-CMU), ReportLab (BSD), `pypdfium2` (BSD-3-Clause / Apache-2.0), and Tesseract OCR (Apache-2.0). See [CHANGELOG.md](CHANGELOG.md) and [SECURITY.md](SECURITY.md).
