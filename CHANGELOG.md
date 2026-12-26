# Changelog

All notable changes to **DocOps QA** are documented in this file. Prebuilt Windows x64 portable archives are published under [GitHub Releases](https://github.com/alexanderlopezz26/docops-qa/releases).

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
