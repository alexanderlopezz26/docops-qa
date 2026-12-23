# Changelog

Los cambios principales de **DocOps QA** se registran en este archivo. Los binarios portables de Windows x64 están disponibles en [GitHub Releases](https://github.com/alexanderlopezz26/docops-qa/releases).

## v0.7.0 — 2026-12-21

### Agregado / Mejorado
- **Internacionalización completa ES / EN**: páginas de error localizadas (`403`, `404`, `500`), recuperación localizada HTTP `503` (PostgreSQL no disponible) respetando el contrato estricto JSON en API, `RemotePinGuard` localizado y catálogo Django `django.po`/`django.mo` completo.
- **Lanzador Windows (`DocOps.exe`)**: menús de bandeja, diálogos de perfiles PostgreSQL y Cloudflare Tunnel completamente localizados en español e inglés con detección automática de idioma del SO.

## v0.6.0 — 2026-12-17

### Agregado / Mejorado
- **Extracción espacial multi-layout y partidas (line items)**: parser espacial de 5 pasadas para encabezados y tablas de partidas con validación aritmética y migración `0009_line_items_and_batches`.
- **Revisión visual con bounding boxes (HITL)**: resaltado seguro con CSP sobre la vista previa del PDF y promoción explícita de alias a plantillas con auditoría.
- **Carga por lotes (batch) y prueba en seco (dry-run)**: carga asíncrona acotada de múltiples PDFs, detección de duplicados de negocio y simulador de plantillas sin escritura en base de datos.
- **Distribución portable Windows x64 (`DocOps-Portable-Windows-x64.zip`)**: CPython 3.14.11 embebido, lanzador nativo con perfiles PostgreSQL cifrados con DPAPI y soporte opcional de Cloudflare Tunnel + PIN de 6 dígitos.

## v0.5.0 — 2026-12-02

### Agregado / Mejorado
- Registro local de operadores, interfaz bilingüe inicial (inglés/español) y plantillas configurables con selección de idioma OCR (`eng`, `spa`, `spa+eng`).
- Base inicial opt-in de configuración y validaciones de seguridad para modo servidor compartido.
- GitHub Actions CI con matriz Python 3.12–3.15 contra PostgreSQL 18 y SQLite.
