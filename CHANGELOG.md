# Changelog

Notable changes to DocOps QA are recorded here. The detailed release notes include compatibility, verification evidence and known limitations.

## v0.5.0 — 2026-12-02

### Added
- Local operator account registration and bilingual English/Spanish interface.
- Per-user language preference persistence and bilingual purchase-order template configuration, including OCR language selection.
- Initial opt-in shared-server configuration and Django security-validation foundation. This is architectural groundwork, not a production-ready team deployment.
- GitHub Actions CI for SQLite and PostgreSQL, Dependabot update monitoring, and a pull-request template.

### Improved
- CI now verifies the application against PostgreSQL 18 with Python 3.12, 3.13, 3.14 and 3.15, in addition to the SQLite/Python 3.15 job.
- Corrected explicit database-engine configuration in deployment settings and restored execution of OCR workflow tests that require the subprocess module.
- Expanded operational, architecture, server-mode and CI/CD documentation.

### Verification
- SQLite / Python 3.15: 131 passed, 2 skipped.
- PostgreSQL / Python 3.12–3.15: 133 passed in each matrix job.
- GitHub Actions run: [CI #11](https://github.com/alexanderlopezz26/docops-qa/actions/runs/47032186938).

### Known limitations
- Local mode remains the supported default.
- Shared-server mode is not production-ready. Workspace isolation, invitations and membership lifecycle, role enforcement, administrator member management, and a durable multi-worker-safe OCR queue remain incomplete.
- Continuous deployment is intentionally not configured. A production host, deployment identity, protected environment, backup/restore rehearsal and rollback procedure must be established first.