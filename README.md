# DocOps QA — Plataforma Empresarial de Inteligencia Documental de Compras

[![CI](https://github.com/alexanderlopezz26/docops-qa/actions/workflows/ci.yml/badge.svg)](https://github.com/alexanderlopezz26/docops-qa/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/alexanderlopezz26/docops-qa)](https://github.com/alexanderlopezz26/docops-qa/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12–3.15](https://img.shields.io/badge/Python-3.12%E2%80%933.15-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform: Windows x64](https://img.shields.io/badge/Portable-Windows%20x64-0078D6?logo=windows&logoColor=white)](docs/portable-windows.md)

**Idioma / Language:** [Español](README.md) · [English](README.en.md)

**DocOps QA** es una plataforma empresarial *local-first* construida con **Django** y **PostgreSQL** que transforma documentos de compras (**órdenes de compra, facturas de proveedores, comprobantes de recepción, XML CFDI 4.0, notas de crédito, albaranes y estados de cuenta**) en información estructurada, calibrada, conciliada, auditable y lista para integrarse con sistemas ERP o exportarse a **CSV / JSON / Excel (`.xlsx`)**. Conserva la ejecución local y portable para Windows x64, los motores **PDFium + Tesseract** (con adaptador **RapidOCR** opcional), evidencia visual mediante *bounding boxes*, revisión independiente con **segregación de funciones (SoD)** e interfaz bilingüe completa (**Español / English**).

---

## Capacidades principales

| Módulo | Descripción |
| --- | --- |
| **Conciliación documental 2 y 3 vías** | Motor de conciliación (`documents/reconciliation.py`) entre Órdenes de Compra, Recepciones (GRN) y Facturas. Soporta nombres de productos difusos, mapeo de SKUs por proveedor (`Vendor.sku_mappings`), entregas parciales, facturas que agrupan múltiples OC y tolerancias jerárquicas (`campo > tipo documental > proveedor > empresa`). Detecta 8 clases de discrepancias y **nunca** da por conciliados dos documentos solo por coincidir sus totales. |
| **Centro de excepciones y aprobación (SoD)** | Bandeja priorizada (`/exceptions/`) con asignación de revisores, escalamiento, comentarios, evidencias, bloqueo optimista (`revision` → `409`) y **segregación de funciones** (`403` si quien preparó o editó el documento intenta aprobar una excepción restringida). |
| **Confianza calibrada y políticas de riesgo** | Calibración por campo y tipo documental (`documents/calibration.py`) sin umbral global arbitrario, revisión obligatoria de campos críticos, detección de formatos desconocidos (`unknown_format`), políticas `auto_approved` / `human_review` / `rejected` y reportes empíricos de precisión por campo/proveedor, ECE y tasa de falsos aceptados (`/analytics/`). |
| **Cobertura multi-documento y CFDI 4.0 aislado** | Clasificación y plantillas reutilizables para OC, facturas, recepciones, notas de crédito, albaranes y estados de cuenta (`documents/document_types.py`). Validador mexicano **SAT CFDI 4.0** aislado (`documents/fiscal_mx.py`) con protección XXE, verificación estructural, aritmética y de catálogos SAT Anexo 20, cruce XML vs PDF y descargo legal explícito (no certifica validez fiscal ni sustituye timbrado/verificación PAC/SAT). |
| **Integraciones empresariales y Excel nativo** | Consola `/integrations/` con adaptadores **REST API**, **Webhook (HMAC-SHA256)**, **ERPNext**, **Odoo** y **CSV / Excel (`.xlsx` OOXML nativo sin dependencias externas)** con prueba de conexión, mapeo de campos, vista previa *dry-run*, idempotencia sin duplicados, reintentos, diagnóstico y enmascaramiento de secretos. |
| **Cola persistente escalable (hasta 50 archivos)** | Cola persistente `ProcessingJob` (`documents/job_queue.py` + `manage.py run_docops_worker`) con estados individuales por documento, prevención de duplicados, cancelación, reintentos controlados, recuperación ante reinicio (`recover_stale_jobs`) y aislamiento total de fallos OCR/PDF en subprocesos acotados (`512 MiB` / `35 s`). |
| **Onboarding, asistente y experiencia visual** | Asistente de configuración (`/setup/`), catálogo de proveedores (`/vendors/`), carga en 1 clic de dataset demo empresarial completo, selector segmentado de tema con revelado circular, cero FOUC, modo claro/oscuro WCAG 2.2 AA y diseño responsive verificado en Playwright (`360px`–`1440px`, `overflowX === 0`). |

---

## Arquitectura

```mermaid
flowchart LR
    Browser["UI Bilingüe ES/EN + /api/v1/\n(Revisión BBox, Conciliación, Excepciones)"] <--> Django["Django + Waitress\n(Local / Web / Portable)"]
    Launcher["DocOps.exe Tray Launcher\n(Perfiles DPAPI + Túnel opcional)"] --> Django
    Django <--> PG[("PostgreSQL 18\nLocks, Auditoría y ProcessingJob")]
    Django --> Worker["Worker Subproceso Acotado\n(512 MiB / 35 s)"]
    Worker --> PDFium["pypdfium2 + Tesseract\n(RapidOCR opcional)"]
    Django --> CFDI["Validador SAT CFDI 4.0 aislado\n(XML XXE-safe + Catálogos)"]
    PDFium --> Cal["Calibración por campo y Riesgo"]
    CFDI --> Cal
    Cal --> Recon["Conciliación 2 y 3 vías\n(PO <-> GRN <-> Factura)"]
    Recon --> Exc["Centro de Excepciones (SoD)"]
    Exc --> ERP["Integraciones Empresariales\n(REST, Webhook HMAC, ERPNext, Odoo, .xlsx)"]
```

```text
├── config/            # Configuración Django, perfiles PostgreSQL, despliegue, rutas y Cloudflare Tunnel
├── documents/         # Modelos, extracción espacial, OCR, calibración, conciliación, excepciones, CFDI 4.0, cola persistente e integraciones
├── launcher/          # Lanzador de bandeja Windows x64 autocontenido (DocOps.exe)
├── locale/            # Catálogos de traducción compilados (ES / EN)
├── templates/         # Plantillas HTML responsive (cola, revisión BBox/XML, conciliación, excepciones, proveedores, integraciones, analítica, setup)
├── static/            # Design System con tokens semánticos y Vanilla JS bajo CSP estricta
├── scripts/           # Benchmarks preservados y ampliados, evaluación OCR/layout y compilación del portable Windows
├── docs/              # Guía operativa empresarial, evidencia empírica, portable, mantenimiento y CI/CD
├── tests/             # Suite automatizada pytest (dominio, extracción, conciliación, SoD, CFDI 4.0, integraciones HTTP reales, cola persistente, PostgreSQL)
├── manage.py          # CLI estándar de Django (incluye run_docops_worker, create_operator, set_reviewer)
└── docops_server.py   # Punto de entrada WSGI (Waitress) para el entorno portable
```

Consulta [ARCHITECTURE.md](ARCHITECTURE.md) *(en inglés)*, la guía operativa [docs/enterprise-procurement-guide.md](docs/enterprise-procurement-guide.md) *(en inglés)*, la evaluación de conectores ERP [docs/erp-connector-evaluation.md](docs/erp-connector-evaluation.md) *(en inglés)*, el tour offline [docs/architecture-tour.html](docs/architecture-tour.html) *(en inglés)* y la documentación de extracción en [docs/product-rd-features.md](docs/product-rd-features.md) *(en inglés)*.

---

## Uso rápido — Portable para Windows (sin instalación)

1. Descarga **`DocOps-Portable-Windows-x64.zip`** y su archivo `.sha256` desde [GitHub Releases](https://github.com/alexanderlopezz26/docops-qa/releases/latest).
2. Extrae la carpeta completa y ejecuta **`DocOps.exe`**.
3. En el primer inicio elige la carpeta de datos persistentes y configura tu conexión local o remota de PostgreSQL (las credenciales se cifran por usuario con Windows DPAPI).

Consulta [docs/portable-windows.md](docs/portable-windows.md) *(en inglés)* para requisitos de OCR, perfiles PostgreSQL, Cloudflare Tunnel opcional y compilación reproducible (`scripts/build_portable_windows.ps1`).

---

## Inicio rápido para desarrollo (código fuente)

Entorno recomendado en Windows x64: **CPython 3.15** (CI valida la matriz completa **Python 3.12–3.15** contra PostgreSQL 18), **PowerShell 7**, **PostgreSQL 18** y **Tesseract OCR** con paquetes `eng` y `spa`.

```powershell
py -3.15 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install --only-binary=:all: -r requirements.txt
& $python -m pip check

# Inicializa un clúster PostgreSQL local aislado en .runtime/
.\scripts\start_local_db.ps1
. .\.runtime\local-env.ps1

# Opcional: ruta a tesseract.exe si no está en PATH
# $env:DOCOPS_TESSERACT = "C:\Program Files\Tesseract-OCR\tesseract.exe"

& $python manage.py migrate
& $python manage.py runserver 127.0.0.1:8000 --noreload
```

Abre `http://127.0.0.1:8000/`, ingresa a **Configuración (`/setup/`)** y pulsa **Cargar dataset demo empresarial** para ejecutar en 1 clic el flujo completo: recepción → extracción → validación CFDI 4.0 → conciliación 3 vías → ticket de excepción con SoD → aprobación → exportación/integración.

### Worker de cola persistente y roles de revisión independiente

```powershell
# Crear un revisor independiente para probar Segregación de Funciones (SoD)
& $python manage.py create_operator demo-reviewer
& $python manage.py set_reviewer demo-reviewer

# Drenar trabajos persistentes de la cola (una pasada o modo continuo)
& $python manage.py run_docops_worker --once
```

---

## Rutas principales y API REST (`/api/v1/`)

Las rutas web y la API REST usan autenticación por sesión Django con `X-CSRFToken` en escrituras y control de concurrencia optimista mediante `revision`.

| Método | Ruta | Propósito |
| --- | --- | --- |
| `GET`, `POST` | `/reconciliation/`, `/reconciliation/{id}/` | Centro de conciliación 2 y 3 vías con evidencia por partida |
| `GET`, `POST` | `/exceptions/`, `/exceptions/{id}/` | Centro de excepciones con asignación, escalamiento, comentarios y SoD |
| `GET`, `POST` | `/vendors/`, `/integrations/`, `/analytics/`, `/setup/` | Catálogo de proveedores/tolerancias, conectores ERP, analítica/cola y asistente |
| `GET` | `/documents/exports/xlsx/` | Exportación multi-hoja nativa a Excel (`.xlsx`) protegida contra fórmulas |
| `GET`, `POST` | `/api/v1/documents/` | Listar documentos propios o subir un PDF / XML CFDI 4.0 |
| `POST` | `/api/v1/documents/batch/` | Encolar lotes de 1–50 PDFs/XMLs en la cola persistente |
| `GET` | `/api/v1/documents/batch/{id}/` | Consultar progreso y estado individual de un lote |
| `GET` | `/api/v1/documents/{id}/`, `.../fields/` | Consultar estado, valores, alertas, calibración y *bounding boxes* |
| `POST` | `/api/v1/documents/{id}/process/` | Reanudar o reintentar extracción |
| `POST` | `/api/v1/reconciliation/` | Ejecutar conciliación 2 o 3 vías vía JSON |
| `GET` | `/api/v1/exceptions/` | Listar excepciones activas y metadatos de SoD |
| `GET`, `POST` | `/api/v1/reviews/`, `.../assign/`, `.../return/`, `.../corrections/`, `.../approve/` | Flujo completo de revisión independiente y aprobación |
| `GET`, `POST` | `/api/v1/documents/{id}/export/`, `/api/v1/documents/exports/` | Exportación aprobada individual (JSON/CSV) o consolidada (1–20 órdenes) |

---

## Evaluación empírica y benchmarks

Los benchmarks anteriores se conservan intactos para reproducibilidad histórica y se amplían con un conjunto independiente de proveedores no vistos (`scripts/evaluate_enterprise_benchmark.py`, con OCR Tesseract real):

| Conjunto de evaluación | Alcance | Métricas verificadas |
| --- | --- | --- |
| **Northwind POs (Apache-2.0)** | 20 PDFs externos | `100%` detección de orden/fecha/proveedor/partidas; p50 `364 ms`, p95 `405 ms`, `163.0 docs/min` |
| **Multivendor realista (7 layouts)** | 38 PDFs B2B | `100%` exactitud por campo, `100%` partidas e importes, F1 revisión `1.00`, `0` errores críticos sin diferir; p50 `362 ms` |
| **Estrés empresarial (proveedores no vistos)** | 7 casos (OC multipágina fragmentada, factura limpia/discrepante, nota de crédito, CFDI 4.0 XML, escaneo rotado 180°, escaneo ruidoso de baja calidad) | `90.57%` exactitud global (`100%` en nativos/XML/rotado 180°; `28.6%` en escaneo degradado derivado a revisión); `28.6%` elegible auto / `71.4%` revisión humana; **`0` falsos aceptados** |

> Los resultados de estos conjuntos acotados son verificables y reproducibles dentro de su alcance, y **no** deben generalizarse automáticamente a cualquier diseño documental empresarial no evaluado. Ver también la línea base histórica *held-out* (semilla `730031`) en [docs/extraction-evidence.md](docs/extraction-evidence.md) *(en inglés)*.

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe scripts/evaluate_enterprise_benchmark.py --output artifacts/enterprise-benchmark.json
```

---

## Pruebas, CI y licencias

```powershell
& $python manage.py check
& $python manage.py makemigrations --check --dry-run
$env:DOCOPS_TEST_POSTGRES = "1"
& $python -m pytest -q
```

- **CI (`.github/workflows/ci.yml`)**: ejecuta **Ruff**, **Bandit SAST**, `pip check`, compilación Python, chequeos/migraciones de Django, `collectstatic`, `pytest` con cobertura (`pytest-cov`) en matriz **Python 3.12–3.15** contra **PostgreSQL 18** y SQLite, y smoke test del paquete portable Windows x64. Ver [docs/ci-cd.md](docs/ci-cd.md) *(en inglés)* y [docs/maintenance.md](docs/maintenance.md) *(en inglés)*.
- **Licencias**: DocOps QA se distribuye bajo licencia [MIT](LICENSE). Dependencias principales: Django y `pytest-django` (BSD-3-Clause), `pytest` (MIT), `psycopg` (LGPL-3.0-only), Pillow (MIT-CMU), ReportLab (BSD), `pypdfium2` (BSD-3-Clause / Apache-2.0) y Tesseract OCR (Apache-2.0). Consulta [CHANGELOG.md](CHANGELOG.md) y [SECURITY.md](SECURITY.md) *(en inglés)*.
