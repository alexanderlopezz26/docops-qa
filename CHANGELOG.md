# Changelog

All notable changes to **DocOps QA** are documented in this file. Prebuilt Windows x64 portable archives are published under [GitHub Releases](https://github.com/alexanderlopezz26/docops-qa/releases).

## v0.9.1 — 2027-01-01

### Fixed
- **Cloudflare Tunnel HTTPS Forwarding, Session Cookie Security & PIN Persistence (`docops_server.py`, `documents/middleware.py`, `config/cloudflare_tunnel.py`, `launcher/Program.cs`, `Dockerfile`)**:
  - Passed `trusted_proxy="127.0.0.1"`, `trusted_proxy_count=1`, and `trusted_proxy_headers={"x-forwarded-proto", "x-forwarded-for"}` to Waitress so local `cloudflared` HTTPS requests satisfy `request.is_secure()` (unblocking `CloudflareAccessGuard` and ensuring `Secure; HttpOnly; SameSite=Strict` on `docops_remote_pin`).
  - Added explicit HTTPS enforcement to `RemotePinGuard`, re-registered active remote host & PIN automatically after server restarts in `DocOps.exe`, added Cloudflare Quick Tunnel HTTP `429` fast-fail diagnostics, and stripped `PSModulePath` / preferred `pwsh` during Windows Authenticode signature checks for `cloudflared.exe`.
  - Added Waitress `--trusted-proxy` flags in `Dockerfile` for reverse-proxy `DOCOPS_HTTPS_ONLY=1` deployments, and initialized server file logging before environment/managed-DB setup.
- **Complete Spanish Python Catalog (`locale/es/LC_MESSAGES/django.po`, `django.mo`)**: translated 93 missing backend `_()` strings (document types, reconciliation/exception statuses, upload/CFDI validation errors, and enterprise actions) and enforced zero missing Python `_()` strings in CI tests.

### Added
- **Supply Chain & Release Integrity (`.github/workflows/release.yml`, `scripts/build_portable_windows.ps1`, `SECURITY.md`)**: added CycloneDX 1.5 SBOM (`DocOps-sbom.cdx.json`) and GitHub Actions build provenance attestation (`actions/attest-build-provenance`), documented Windows SmartScreen & SHA-256 verification in `README-PORTABLE.txt`, and updated supported version in `SECURITY.md`.

## v0.9.0 — 2027-01-02

### Improved — Product UX, Empirical Calibration, Fiscal Cross-Check & Connector Security
- **Honest empirical calibration (`documents/calibration.py`, `/analytics/`):** explicitly distinguishes `empirical` calibration (`>= 5` verified observations or disjoint-split `fit_empirical_calibrator()`) from `heuristic_estimate` (`Est.` in UI), adds **Brier Score**, and renders a CSP-safe native SVG **Reliability Diagram** in `/analytics/`.
- **3-layer SAT CFDI 4.0 validation & UI XML-vs-PDF cross-check (`documents/fiscal_mx.py`, `detail.html`):** explicitly surfaces `1. XML Structure`, `2. Consistency & SAT catalogs`, and `3. External SAT/PAC check (Not performed — offline)` plus an interactive XML-vs-PDF comparison form directly on CFDI documents.
- **Connector credential hygiene & permission inspection (`documents/integrations.py`, `docs/erp-connector-evaluation.md`):** supports `env:VAR_NAME` credential indirection outside the database/source code, adds live `inspect_permissions()` for ERPNext (`get_logged_user` + `Purchase Invoice` read), Odoo (`check_access_rights`), and REST/Webhook endpoints, and documents the ERPNext vs Odoo architectural evaluation.
- **Information Architecture & Reviewer Workstation UX (`base.html`, `_workspace_subnav.html`, `detail.html`, `reconciliation_list.html`, `app.js`, `app.css`):** consolidated primary navigation from 11 flat links to 5 focused areas with a live active-exceptions badge (`workspace_badges`) and contextual Workspace sub-navigation; added sticky PDF/XML split-pane, discoverable PDF zoom controls (`- / 100% / + / Fit`), auto-select-on-edit and 1-click `"Select flagged fields"` microinteractions, tabular numerals, and 1-click **Suggested matches** (`suggest_reconciliation_candidates()`) in Reconciliation.
- **Leakage-free benchmark metrics (`scripts/evaluate_enterprise_benchmark.py`):** added SHA-256 duplicate/leakage audit, disjoint calibration/test split Brier score (`0.0598`), per-vendor accuracy breakdown, validation routing TP/FP/TN/FN (`recall: 1.0`, `0` false accepts), and P50/P95 latency reporting.
- **Cloudflare named tunnel reliability (`config/cloudflare_tunnel.py`):** added `--protocol http2` to named tunnels to avoid UDP/QUIC firewall drops on Windows networks.

## v0.9.0 — 2026-12-27

### Added — Enterprise Procurement Document Intelligence
- **2-Way & 3-Way Document Reconciliation (`documents/reconciliation.py`, `/reconciliation/`):** matches Purchase Orders, Goods Receipts, and Supplier Invoices (including multi-PO invoices and partial receipts) with vendor SKU cross-references, fuzzy product matching, hierarchical tolerances (`field > doc_type > vendor > company`), 8 discrepancy detectors (`qty_mismatch`, `missing_line_item`, `duplicate_invoice`, `price_variance`, `tax_amount_inconsistency`, `pending_receipt`, `incomplete_document`, `unknown_vendor`), and a strict invariant preventing matches based solely on equal totals.
- **Exception & Approval Workbench with Segregation of Duties (`documents/exceptions.py`, `/exceptions/`):** prioritized queue (`critical`/`high`/`medium`/`low`), reviewer assignment, escalation, comments, evidence, optimistic `revision` locking (`409`), and SoD policy enforcement (`403`) blocking preparers/modifiers from self-approving restricted exceptions.
- **Per-Field Calibrated Confidence & Risk Policies (`documents/calibration.py`, `/analytics/`):** replaced global confidence thresholds with per-field/per-document-type calibration, mandatory critical-field checks, unknown-format detection, `auto_approved`/`human_review`/`rejected` policies, and empirical ECE & False-Accept Rate analytics by field and vendor.
- **Multi-Document Coverage & Isolated SAT CFDI 4.0 Validator (`documents/document_types.py`, `documents/fiscal_mx.py`):** added reusable templates and classification for POs, supplier invoices, goods receipts, credit notes, delivery notes, account statements, and XXE-safe Mexican SAT CFDI 4.0 XML validation with Anexo 20 catalogs, XML-vs-PDF cross-checking, and an explicit non-certification legal disclaimer.
- **Enterprise Integrations & Native Excel Export (`documents/integrations.py`, `documents/xlsx_export.py`, `/integrations/`, `/documents/exports/xlsx/`):** added REST API, HMAC-SHA256 Webhook, ERPNext, Odoo, and zero-dependency native `.xlsx` OOXML export adapters with connectivity tests, field mapping, dry-run previews, idempotent deduplication, retries, diagnostics, and credential masking.
- **Scalable Persistent Job Queue (`documents/job_queue.py`, `manage.py run_docops_worker`):** scaled batch uploads to 50 files (`BATCH_MAX_FILES = 50`, `DATA_UPLOAD_MAX_NUMBER_FILES = 50`) backed by durable `ProcessingJob` records with duplicate prevention, cancellation, retries, restart recovery (`recover_stale_jobs`), and strict per-document OCR fault isolation.
- **Enterprise Setup Wizard & 1-Click Onboarding Demo (`/setup/`, `/vendors/`, `documents/onboarding_demo.py`):** guided 4-step setup wizard, vendor & tolerance catalog, reviewer role management, 1-click end-to-end procurement demo dataset, 241 new Spanish translations compiled into `django.mo`, and operational documentation (`docs/enterprise-procurement-guide.md`).
- **Expanded Benchmarks (`scripts/evaluate_enterprise_benchmark.py`):** preserved Northwind (20 POs, 100% detection) and multi-vendor realistic (38 POs, 100% field & line-item accuracy, review F1 1.00) suites while adding a 7-case unseen-vendor stress benchmark with live Tesseract OCR (90.57% overall field accuracy, 0 false accepts under auto-processing).

## v0.8.1 — 2026-12-26

### Security
- Added brute-force rate limiting (`429 Too Many Requests`) with bounded memory pruning on `/login/` (`sign_in`).
- Hardened `RemotePinGuard`: prevented open redirects via `url_has_allowed_host_and_scheme`, enforced `Referer`/`Origin` validation and `SameSite=Strict` cookies, and bounded the `attempts` map.
- Added JWT `exp` / `nbf` timestamp enforcement in `CloudflareAccessGuard._claims_match()`.
- Added `select_for_update()` locking on user templates in `template_editor` to prevent concurrent `is_default` / `revision` race conditions, and replaced fixed `.tmp` filename in `_sync_local_ui_preferences` with atomic `tempfile.mkstemp`.
- Hardened `Dockerfile` (non-root `appuser`, `.dockerignore`, dynamic `${PORT:-8000}`) and required explicit secrets in `docker-compose.yml`.
- Standardized `DOCOPS_HTTPS_ONLY=1` (`SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, HSTS with preload, `RemotePinGuard` secure cookie, `Permissions-Policy`, `Cross-Origin-Opener-Policy`), and added `DATABASE_URL` PostgreSQL parsing with opt-in `DOCOPS_USE_SYSTEM_CA=1` for managed cloud TLS databases.
- Added 1-click realistic B2B sample PDF loader (`/samples/load/`: EN PO, ES PO, and math-discrepancy HITL review sample), Drag & Drop PDF dropzone with loading feedback, skeleton shimmer utilities, Bandit SAST in CI, and optional `.github/workflows/deploy-web.yml`.
- Added color-coded OCR confidence pills, keyboard-shortcut review toolbar, responsive mobile split-pane switcher (`< 900px`) on `detail.html`, 4th EU service invoice sample, and bounded per-user upload rate limiting (`429`).
- Added opt-in 1-click Demo Operator sign-in (`DOCOPS_DEMO_MODE=1`, `/demo-login/` with non-staff `demo_operator` and unusable password), public sandbox privacy notice, and 3-step quick-start guide on `login.html`.
- Redesigned appearance controls with a 3-state segmented control (System / Light / Dark), zero-FOUC `theme-init.js`, and circular `document.startViewTransition()` clip-path reveal with async server persistence; unified PDF dropzone styling and improved mobile header and 2×2 KPI ergonomics.

## v0.8.0 — 2026-12-26

### Security
- Upgraded `Django` from `6.1.3` to `6.1.4` in `requirements.txt` and `requirements-portable.txt`, resolving all 14 open Django Dependabot advisories.
- Removed internal tool references from `docs/shared-server-architecture.md` and `docs/shared-server-runbook.md`.

### Performance
- Added in-memory caching (`(checksum, page)`) plus `ETag` and `Cache-Control: private, max-age=86400, immutable` (`304 Not Modified`) to PDF page previews, avoiding repeated cold Python worker spawns while keeping `Cache-Control: no-store` on error responses.
- Cached `tesseract --list-langs` per binary path via `@lru_cache` to eliminate repeated subprocess probes across pages and rotations.
- Added PostgreSQL `CONN_MAX_AGE=60` + `CONN_HEALTH_CHECKS=True` and composite index `owner_status_created_idx` (`0010_owner_status_created_index.py`).

### Added / Improved
- Bidirectional Document AI review UX: focusing any extracted field automatically highlights and scrolls to its PDF bounding box with a labeled pulse, click-to-zoom preview stage, keyboard reviewer shortcuts (`Alt+J` / `Alt+K`, `Ctrl+Enter`), and cross-document CSS View Transitions.
- Added multi-environment `Dockerfile` (with Tesseract `eng`/`spa`) and `docker-compose.yml` (PostgreSQL 18 + Waitress).

## v0.7.1 — 2026-12-22

### Added
- MIT `LICENSE`, `SECURITY.md`, `.gitattributes`, and Ruff linting configuration in `pyproject.toml`.
- Automated tag-triggered Windows x64 portable release workflow (`.github/workflows/release.yml`).
- Build-time guard in `scripts/build_portable_windows.ps1` ensuring no internal development documents or `.github` metadata are ever packaged into the portable payload.
- Ruff static checks and `pytest-cov` coverage reporting in GitHub Actions CI.

### Improved
- Standardized bilingual `README.md` (Spanish) and `README.en.md` (English) with Mermaid architecture diagram, empirical evaluation metrics, engineering lessons, and dependency license summary.
- Updated `actions/upload-artifact` to `v7` in CI.

## v0.7.0 — 2026-12-21

### Added / Improved
- **Localized HTTP 503 Recovery (PostgreSQL unavailable)**: `DatabaseUnavailableGuard` handles view-level DB errors via `process_exception` and renders `database_unavailable.html` using persisted local `config/ui-preferences.json` (language & theme) while preserving the strict JSON API contract (`{"error": "database_unavailable"}`).
- **Localized Error Pages**: Added `403.html`, `404.html`, and `500.html` with full ES/EN support.
- **Complete Django `django.po`/`django.mo` Catalog**: Removed duplicate `msgid`, added missing Spanish translations, and verified compilation with `msgfmt --check`.
- **Native Windows Launcher & Tray Menu (`DocOps.exe`)**: Localized `PostgresProfileForm`, `CloudflareDialog`, `ShowDiagnostics`, startup/503/tunnel dialogs, OS language auto-detection, expanded tray menu width (`336px`) to prevent Spanish label clipping, and added `--test-menu --lang es|en` verification.

### Verification
- 9/9 i18n & reconnection tests passing, 11/11 Playwright E2E ES/EN states verified with 0 leaks, 6/6 GitHub Actions CI checks passing.

## v0.6.0 — 2026-12-17

### Added / Improved
- **Multi-layout spatial header & line-item extraction**: 5-pass spatial parser for headers and line-item tables with `Decimal` arithmetic validation (`0009_line_items_and_batches`).
- **Visual bounding-box HITL review**: CSP-safe bounding-box overlays on PDF previews and explicit audited alias promotion to template fields.
- **Batch multi-PDF uploads & template dry-run**: bounded asynchronous `BatchUpload`, business duplicate detection, and zero-write template dry-run testing.
- **Portable Windows x64 distribution (`DocOps-Portable-Windows-x64.zip`)**: embedded CPython 3.14.11, native tray launcher with DPAPI-encrypted PostgreSQL profiles, and opt-in Cloudflare Tunnel + 6-digit PIN.

## v0.5.0 — 2026-12-02

### Added
- Local operator account registration and bilingual English/Spanish interface.
- Per-user language preference persistence and bilingual purchase-order template configuration, including OCR language selection (`eng`, `spa`, `spa+eng`).
- Initial opt-in shared-server configuration and Django security-validation foundation (architectural groundwork, not production-ready team deployment).
- GitHub Actions CI for SQLite and PostgreSQL 18 across Python 3.12–3.15, Dependabot monitoring, and PR template.

### Verification
- SQLite / Python 3.15: 131 passed, 2 skipped.
- PostgreSQL 18 / Python 3.12, 3.13, 3.14, 3.15: 133 passed in each matrix job.
