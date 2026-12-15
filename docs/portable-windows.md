# DocOps QA Portable for Windows (x64)

## What Is Distributed

The primary Windows distribution is **`DocOps-Portable-Windows-x64.zip`** (plus `DocOps-Portable-Windows-x64.zip.sha256`).
There is no traditional installer (`Setup.exe`, MSI, or NSIS), no registry modification, and no global Python/Node/Git requirement.

Package contents:
- `DocOps.exe`: Lightweight native Windows tray launcher (single-instance mutex, first-run data directory chooser, PostgreSQL profile manager, opt-in Cloudflare Tunnel manager, Waitress process supervisor, graceful shutdown).
- `DocOps-CLI.cmd`: Command-line bridge (`serve`, `doctor`, `profile`, `cloudflare`, `self-test`).
- `runtime\`: Isolated embeddable CPython 3.14.11 x64 + pre-installed Windows x64 wheels (Django, Psycopg, pypdfium2, Pillow, ReportLab, Waitress, WhiteNoise).
- `app\`: DocOps QA Django application, templates, compiled locales, and pre-collected `staticfiles\`.
- `README-PORTABLE.txt`: Quick-start instructions.

## Separation of Application and Persistent Data

On first launch, `DocOps.exe` asks where to store persistent data (defaulting to `<portable>\data` if writable, otherwise `%LOCALAPPDATA%\DocOps\data`).
Upgrading DocOps simply means stopping it from the tray icon and replacing the portable folder — your `data\` folder (DPAPI-encrypted PostgreSQL profiles, local Django secret key, logs) is preserved.

## PostgreSQL Profiles & DPAPI Protection

PostgreSQL is an external service (local PostgreSQL 18+ or a private remote PostgreSQL server with TLS).
- Manage up to 5 saved connection profiles from **Tray → PostgreSQL Profiles…**.
- Passwords are encrypted with Windows DPAPI (`CryptProtectData`), bound to the current Windows user and machine.
- Moving an encrypted `.dpapi` file to another machine or Windows user quarantines it as `.unreadable-<id>` without deleting it and prompts for fresh credentials.
- Passwords and secret keys are never displayed in the browser UI, logs, or repository.

## OCR Requirements

- **Native text PDFs** work out of the box using bundled `pypdfium2` (no Poppler needed).
- **Scanned PDFs (OCR)** require Tesseract OCR (`eng` and `spa` tessdata, Apache 2.0). DocOps automatically discovers Tesseract in `tools\tesseract\tesseract.exe`, `DOCOPS_TESSERACT`, `PATH`, or `C:\Program Files\Tesseract-OCR\tesseract.exe`.

## Optional Remote Access (Cloudflare Tunnel)

Remote access is **disabled by default** and DocOps listens strictly on `127.0.0.1`.
To enable remote access from another device while running locally:
1. Open **Tray → Remote Access (Cloudflare Tunnel)…**.
2. Choose **Named Tunnel (Cloudflare Access recommended)** (requires a Cloudflare account, domain, and Cloudflare Access policy) or **Quick Tunnel** (temporary `https://*.trycloudflare.com` URL protected by mandatory Django login).
3. Place `cloudflared.exe` in `<data_dir>\tools\cloudflared.exe` (or install it on `PATH`).
4. Only the local Django HTTP loopback port is published; PostgreSQL ports are never exposed.
5. Stopping the tunnel or exiting DocOps terminates `cloudflared.exe` cleanly.

## Building Reproducibly

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_portable_windows.ps1
```

Outputs `dist\DocOps-Portable-Windows-x64.zip` and `dist\DocOps-Portable-Windows-x64.zip.sha256`.
