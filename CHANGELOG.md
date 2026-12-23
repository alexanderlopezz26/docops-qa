# Changelog

All notable changes to **DocOps QA** are documented in this file. Prebuilt Windows x64 portable archives are published under [GitHub Releases](https://github.com/alexanderlopezz26/docops-qa/releases).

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
