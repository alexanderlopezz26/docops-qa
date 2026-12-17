# DocOps — Product R&D, Market Benchmark & Feature Documentation

## 1. Market Research & Competitive Positioning

| Dimension | Rossum (Enterprise IDP) | ABBYY Vantage | Nanonets | Docparser | Cloud APIs (Azure / AWS / Google) | **DocOps (Local-First)** |
| --- | --- | --- | --- | --- | --- | --- |
| **Core strength** | Cognitive template-free PO/invoice capture & ergonomic HITL UI | Best-in-class legacy scan OCR & marketplace skills | No-code custom ML models & API-first workflows | Fast rule-based parsing for predictable PDFs | Prebuilt invoice/expense models ($10/1k pages) | **Spatial multi-layout header + line-item extraction, visual BBox HITL, PostgreSQL auditability** |
| **Pricing** | Custom enterprise (high barrier for SMBs) | Custom enterprise annual commitment | From ~$49/mo; scales sharply with volume/models | $39–$159/mo (100–1,000 docs) | ~$10/1k pages (Google rounds to 10-page blocks) | **$0/page local execution** (no mandatory cloud/subscription) |
| **Reported limitations** | Expensive for SMBs; rigid backend routing without services | Steep learning curve & heavy implementation overhead | Cost scaling on multiple layouts; onboarding effort | Breaks when supplier changes layout | Privacy/compliance concerns sending B2B POs to third-party cloud | Local CPU-bound OCR (Tesseract default; optional RapidOCR ONNX) |
| **Sources** | G2 / rossum.ai (2025–2026) | G2 / abbyy.com (2025–2026) | G2 / thecfoclub.com (2025–2026) | G2 / Capterra / docparser.com (2025–2026) | Microsoft / AWS / Google official pricing (2025–2026) | Direct codebase & benchmark evaluation |

## 2. Authorized Public Datasets & Reproducibility

See [`scripts/fetch_public_datasets.py`](../scripts/fetch_public_datasets.py) and [`scripts/generate_realistic_benchmark.py`](../scripts/generate_realistic_benchmark.py). External PDFs are cached under `data/external/` (gitignored) with SHA-256 verification.

| Dataset | Source & URL | License | Commercial Use | Role in DocOps |
| --- | --- | --- | --- | --- |
| **Northwind Purchase Orders** | Hugging Face (`AyoubChLin/northwind_PurchaseOrders`) | **Apache-2.0** | Yes | Unseen external real PO PDFs (20-doc evaluation + E2E) |
| **FATURA / FATURA2** | Zenodo (`10.5281/zenodo.8261508`) / HF (`mathieu1256/FATURA2-invoices`) — Mahmoud Limam, Marwa Dhiaf, Yousri Kessentini | **CC-BY-4.0** | Yes (with attribution) | Layout diversity reference (50 multi-layout invoice templates) |
| **Realistic Multi-Vendor PO Benchmark** | Reproducible generator (`scripts/generate_realistic_benchmark.py`, seed `20261216`) | MIT (repo) | Yes | 38 POs across 7 B2B layouts (ERP 2-column, stacked colon-less, Spanish OC + IVA 16%, European VAT EUR, 2-page 14-item PO, arithmetic defects) |

*Note on non-commercial datasets*: Academic datasets with ambiguous or non-commercial licenses (e.g. FUNSD, XFUND, SROIE mirrors) were evaluated and intentionally **excluded** from product training/redistribution.

## 3. OCR Engine Architecture & Comparison

DocOps implements a pluggable adapter in [`documents/ocr_engines.py`](../documents/ocr_engines.py):
- **`TesseractEngine` (Default, Apache-2.0)**: ~30–40 pages/min on CPU, fits inside the 512 MiB worker Job Object bound, supports `eng`, `spa`, `spa+eng`, zero heavy Python ML framework bloat (compatible with Python 3.12–3.15 and Windows Portable ZIP). Enhanced with adaptive contrast + low-contrast sharpening, normalized `[x0, y0, x1, y1]` bounding boxes from TSV, and automatic `--psm 6` → `--psm 4` multi-column fallback.
- **`RapidOCREngine` (Optional, Apache-2.0)**: ONNX-based PP-OCRv4 adapter activated via `DOCOPS_OCR_ENGINE=rapidocr` (or `auto`) when `rapidocr_onnxruntime` is installed, avoiding single-engine lock-in.
- **Native PDF Spatial Extraction (`pypdfium2`)**: Uses `text_page.count_rects()` / `get_rect()` to preserve exact column segments and normalized `[x0, y0, x1, y1]` bounding boxes without OCR overhead (~180 docs/min).

## 4. Shipped Features (P0 / P1 / P2)

### P0 — Multi-Layout Spatial Header Extractor (`documents/domain.py`, `documents/worker.py`)
- **Problem**: Previous `partition(":")` parser achieved 0% on external Northwind POs and 9.02% field accuracy on multi-vendor B2B POs.
- **How it works**: 5-pass spatial parser supporting (1) per-segment inline colons on multi-column rows, (2) two-cell horizontal `Label | Value` rows with automatic tax-rate stripping (`IVA 16%`, `Sales Tax (8%)`, `VAT 21%`), (3) colon-less prefixes (`PO # PO-2026-0001`, `Order No. ...`), (4) stacked/tabular column headers (`Order ID | Order Date | Customer Name` above values), and (5) unambiguous inline currency inference (`EUR`, `USD`, `MXN`, `€`, `£`).

### P0 — Structured Line-Item Table Extraction & Arithmetic Validation (`documents/domain.py`, `documents/models.py`)
- **Problem**: Real POs require line-item capture (`sku`, `description`, `quantity`, `unit_price`, `discount`, `line_total`) and math reconciliation.
- **How it works**: Spatial column-aligned table detector (EN + ES headers, multi-page continuation), automatic computed line totals when omitted, persisted in `Document.line_items`, `ExtractionRun.line_items`, and `ApprovedRecord.line_items` (migration `0009_line_items_and_batches`), exported in JSON, and validated via `inconsistent_line_item` and `inconsistent_subtotal_lines`.

### P1 — Visual Bounding-Box Highlighting in Review UI (`templates/documents/detail.html`, `static/app.js`, `static/app.css`)
- **Problem**: Reviewers had to manually hunt across pages to verify extracted values.
- **How it works**: Normalized `[x0, y0, x1, y1]` coordinates are stored in `ExtractionRun.evidence` and rendered as CSP-safe overlays (`.bbox-highlight`) on the PDF preview when clicking **Highlight** or the page chip.

### P1 — Non-Blocking Batch Multi-PDF Upload & Business Duplicate Detection (`documents/services.py`, `documents/views.py`, `templates/documents/batch_detail.html`)
- **Problem**: Single-file synchronous uploads blocked AP teams; exact SHA-256 missed duplicate POs from different scans.
- **How it works**: `BatchUpload` model + `/documents/batch/` and `/api/v1/documents/batch/` accept 1–10 PDFs (bounded 40 MiB batch limit, 8 MiB per PDF), reject invalid files individually without aborting valid ones, process in a bounded `ThreadPoolExecutor(max_workers=2)` with `close_old_connections()`, and poll status cleanly. `detect_business_duplicate()` flags `duplicate_order_number` when `order_number` + `supplier` match an existing ready/approved PO.

### P1 — Dry-Run Template Testing & Safe HITL Alias Promotion (`documents/template_views.py`, `templates/documents/template_test.html`, `documents/services.py`)
- **Problem**: Users couldn't validate a template on a real vendor PDF without polluting the database, and manual corrections didn't improve future recognition.
- **How it works**: `/templates/<pk>/test/` runs full header + line-item extraction in memory with zero DB writes. During document review, owners can explicitly promote a supplier label to a `TemplateField` alias (`action="promote_alias"`), with collision protection (`409`), revision bump, and `AuditEvent` logging (zero unsafe auto-training).

## 5. Measurable Evaluation Results (Baseline vs v5)

Run reproducibly via:
```powershell
$env:PYTHONPATH="."
.\.venv\Scripts\python.exe scripts/evaluate_real_benchmark.py --output artifacts/v5_benchmark.json
```

| Dataset / Metric | Baseline (v4) | Improved (v5) | Delta |
| --- | ---: | ---: | ---: |
| **Northwind Apache-2.0 POs (20 external PDFs)** — `order_number` | 0.0% | **100.0%** | +100.0 pp |
| **Northwind Apache-2.0 POs** — `issue_date` | 0.0% | **100.0%** | +100.0 pp |
| **Northwind Apache-2.0 POs** — `supplier` | 0.0% | **100.0%** | +100.0 pp |
| **Northwind Apache-2.0 POs** — `line_items` detected | 0.0% | **100.0%** | +100.0 pp |
| **Realistic Multi-Vendor POs (38 PDFs, 7 layouts)** — Field Accuracy | 9.02% | **100.0%** | +90.98 pp |
| **Realistic Multi-Vendor POs** — Exact Document Match | 0.0% | **100.0%** | +100.0 pp |
| **Realistic Multi-Vendor POs** — Line-Item Count & Total Accuracy | 0.0% | **100.0%** | +100.0 pp |
| **Realistic Multi-Vendor POs** — Review F1 / Critical Errors Not Deferred | 1.000 / 0 | **1.000 / 0** | Maintained |
| **Latency (p50 / p95)** | 320 ms / 342 ms | **328 ms / 348 ms** | +8 ms (~182 docs/min) |

## 6. Security & Known Limits

- **Security preserved**: Strict CSP (`script-src 'self'`), CSRF on all writes, owner-scoped queries, bounded 512 MiB Job Object worker & 35s timeout, 8 MiB per-PDF limit (40 MiB batch cap), CSV formula-injection escaping, no external paid APIs or cloud transmission of documents.
- **Known limits**: Scanned PDF OCR tests require local `tesseract` (`eng` + `spa`) on the host (installed automatically in GitHub Actions CI on Ubuntu; skipped locally if Tesseract is not installed on Windows). Line-item extraction currently targets structured tabular layouts; free-form multi-line descriptions spanning multiple rows without column alignment remain routed for human verification.
