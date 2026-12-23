# DocOps QA — Extracción Inteligente de Órdenes de Compra con Revisión HITL

**Idioma / Language:** [Español](README.md) · [English](README.en.md)

**DocOps QA** es una plataforma *local-first* construida con **Django** y **PostgreSQL** que transforma PDFs de órdenes de compra (nativos o escaneados) en registros revisados, auditables y exportables a **CSV / JSON**. Combina extracción espacial multi-layout (encabezados y partidas), OCR local acotado (**PDFium** + **Tesseract**, con soporte opcional de **RapidOCR**), resaltado visual de evidencia (*bounding boxes*), revisión independiente con doble control (*Human-in-the-Loop*), **interfaz bilingüe completa (Español / English)** y distribución portable autocontenida para Windows x64.

---

## Capacidades principales

| Módulo | Descripción |
| --- | --- |
| **Extracción espacial y partidas** | Parser espacial de 5 pasadas (texto nativo PDFium + OCR Tesseract `eng`/`spa`/`spa+eng`), recuperación automática de páginas rotadas, extracción de tablas de partidas (`line_items`) y validación aritmética con `Decimal`. |
| **Revisión visual HITL y auditoría** | Resaltado de *bounding boxes* sobre la vista previa del PDF, corrección con control de concurrencia optimista (`revision`), flujo de aprobación independiente con dos cuentas y trazabilidad completa en transacciones PostgreSQL. |
| **Plantillas configurables y dry-run** | Perfiles personalizables con alias/sinónimos, tipos de dato, orden de fechas, idioma OCR, prueba en seco (`/templates/<id>/test/`) sin escribir en BD y promoción explícita de alias desde la revisión. |
| **Carga por lotes y exportación** | Carga multi-PDF asíncrona acotada (`BatchUpload`), deduplicación exacta (SHA-256) y de negocio (`order_number` + proveedor), y exportación individual o por lotes a CSV seguro para hojas de cálculo y JSON. |
| **Interfaz bilingüe (ES / EN) y resiliencia** | Traducción completa en Django (`django.po`/`django.mo`), páginas de error (`403`/`404`/`500`), recuperación localizada HTTP `503` cuando PostgreSQL no está disponible (manteniendo contrato JSON estricto en API) y selector de tema (Claro / Oscuro / Sistema). |
| **API REST versionada (`/api/v1/`)** | Endpoints autenticados con sesión Django + CSRF para carga, lotes, revisión, asignación, devolución, aprobación y exportación. |
| **Portable Windows x64** | Paquete `DocOps-Portable-Windows-x64.zip` con lanzador nativo de bandeja (`DocOps.exe`), CPython 3.14.11 embebido, gestión de hasta 5 perfiles PostgreSQL cifrados con **DPAPI** y acceso remoto opcional vía **Cloudflare Tunnel + PIN de 6 dígitos**. |

---

## Estructura del repositorio

```text
├── config/            # Configuración Django, perfiles PostgreSQL, despliegue, rutas y Cloudflare Tunnel
├── documents/         # Modelos, dominio de extracción espacial, motores OCR, worker acotado, servicios y vistas
├── launcher/          # Lanzador de bandeja Windows x64 autocontenido (DocOps.exe)
├── locale/            # Catálogos de traducción compilados (ES / EN)
├── templates/         # Plantillas HTML (cola, detalle con BBox, lotes, plantillas, errores 403/404/500/503)
├── static/            # Estilos y JavaScript vanilla con CSP estricta
├── scripts/           # Generación de benchmarks, evaluación OCR/layout y construcción del portable Windows
├── docs/              # Arquitectura, evidencia empírica de extracción, guía portable, mantenimiento y CI/CD
├── tests/             # Suite automatizada pytest (dominio, extracción, flujo, acceso, i18n, PostgreSQL)
├── manage.py          # CLI estándar de Django
└── docops_server.py   # Punto de entrada WSGI (Waitress) para el entorno portable
```

Consulta [ARCHITECTURE.md](ARCHITECTURE.md), el tour navegable offline en [docs/architecture-tour.html](docs/architecture-tour.html) y la documentación de I+D y benchmarks en [docs/product-rd-features.md](docs/product-rd-features.md).

---

## Uso rápido — Portable para Windows (sin instalación)

1. Descarga **`DocOps-Portable-Windows-x64.zip`** y su archivo `.sha256` desde [GitHub Releases](https://github.com/alexanderlopezz26/docops-qa/releases).
2. Extrae la carpeta completa y ejecuta **`DocOps.exe`**.
3. En el primer inicio elige la carpeta de datos persistentes y configura tu conexión local o remota de PostgreSQL (las credenciales se cifran con Windows DPAPI).

Consulta [docs/portable-windows.md](docs/portable-windows.md) para requisitos de OCR, perfiles PostgreSQL, Cloudflare Tunnel opcional y compilación reproducible (`scripts/build_portable_windows.ps1`).

---

## Inicio rápido para desarrollo (código fuente)

Requisitos recomendados en Windows x64: **CPython 3.12–3.15** (probado con 3.15.2 y 3.14.11), **PowerShell 7**, **PostgreSQL 18** y **Tesseract OCR** con paquetes `eng` y `spa`.

```powershell
py -3.14 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install --only-binary=:all: -r requirements.txt
& $python -m pip check

# Inicializa un clúster PostgreSQL local aislado en .runtime/
.\scripts\start_local_db.ps1
. .\.runtime\local-env.ps1

# Opcional: ruta a tesseract.exe si no está en PATH
# $env:DOCOPS_TESSERACT = "C:\Program Files\Tesseract-OCR\tesseract.exe"

& $python manage.py migrate
& $python -m scripts.generate_documents
& $python manage.py runserver 127.0.0.1:8000 --noreload
```

Abre `http://127.0.0.1:8000/`. En una base nueva, DocOps QA abre el registro inicial de operador con opción para cargar órdenes sintéticas de demostración.

### Demostración de revisión independiente (dos cuentas)

```powershell
& $python manage.py create_operator demo-reviewer
& $python manage.py set_reviewer demo-reviewer
```

1. Con tu cuenta operador, carga `data/generated/po-00064.pdf`, corrige el **Total** (`797.07` → `792.07`), guarda con nota y envía a revisión a `demo-reviewer`.
2. Inicia sesión como `demo-reviewer` en otro perfil del navegador, abre **Revisiones asignadas**, inspecciona la evidencia visual y devuelve o aprueba el documento.
3. Con la cuenta propietaria, exporta el snapshot aprobado en **CSV / JSON** y revisa el historial de auditoría.

---

## API REST (`/api/v1/`)

Autenticada con sesión Django y token `X-CSRFToken` para operaciones de escritura. Las acciones de revisión requieren el campo `revision` para evitar sobrescrituras concurrentes.

| Método | Ruta | Propósito |
| --- | --- | --- |
| `GET`, `POST` | `/api/v1/documents/` | Listar documentos propios o subir un PDF |
| `POST` | `/api/v1/documents/batch/` | Subir un lote de 1–10 PDFs de forma asíncrona |
| `GET` | `/api/v1/documents/{id}/` | Consultar estado, extracción, partidas e historial de auditoría |
| `GET` | `/api/v1/documents/{id}/fields/` | Consultar valores, alertas y evidencia (*bounding boxes*) |
| `POST` | `/api/v1/documents/{id}/process/` | Reanudar o reintentar extracción |
| `GET` | `/api/v1/reviews/` | Listar órdenes pendientes (`?scope=assigned` para asignaciones) |
| `POST` | `/api/v1/reviews/{id}/assign/` | Asignar o reasignar revisor independiente |
| `POST` | `/api/v1/reviews/{id}/return/` | Devolver orden para corrección |
| `POST` | `/api/v1/reviews/{id}/corrections/` | Guardar correcciones y motivo |
| `POST` | `/api/v1/reviews/{id}/approve/` | Aprobar snapshot en la revisión actual |
| `GET` | `/api/v1/documents/{id}/export/?format=json` | Exportar JSON o CSV (`format=csv`) aprobado |
| `POST` | `/api/v1/documents/exports/` | Exportar un CSV consolidado (1–20 `document_ids`) |

---

## Evaluación empírica y benchmarks

Los resultados reproducibles sobre el conjunto *held-out* (semilla `730031`, 24 órdenes únicas sin duplicados) están documentados en [docs/extraction-evidence.md](docs/extraction-evidence.md):

| Métrica (*held-out*, pre-revisión humana) | Solo texto nativo | Texto nativo + OCR |
| --- | ---: | ---: |
| Campos exactos (órdenes limpias soportadas) | 48/84 (57.1%) | **84/84 (100%)** |
| Campos exactos (todas las órdenes) | 84/168 (50.0%) | **130/168 (77.4%)** |
| Precisión / Recall de derivación a revisión | 18/18 / 18/18 | **12/12 / 12/12** |
| Errores críticos liberados sin revisión | 0/24 | **0/24** |
| Latencia de extracción p50 / p95 | 390 / 533 ms | 530 / 1,187 ms |

Para ejecutar el benchmark multi-proveedor reproducible (38 órdenes en 7 layouts B2B):

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe scripts/evaluate_real_benchmark.py --output artifacts/benchmark.json
```

---

## Pruebas, mantenimiento e integración continua

```powershell
& $python manage.py check
& $python manage.py makemigrations --check --dry-run
$env:DOCOPS_TEST_POSTGRES = "1"
& $python -m pytest -q
```

- **CI (`.github/workflows/ci.yml`)**: valida `pip check`, compilación Python, Django checks/migraciones y `pytest` en matriz **Python 3.12–3.15** contra **PostgreSQL 18** y SQLite. Ver [docs/ci-cd.md](docs/ci-cd.md).
- **Mantenimiento y respaldos**: ver [docs/maintenance.md](docs/maintenance.md).
- **Arquitectura de servidor compartido (en diseño)**: ver [docs/shared-server-architecture.md](docs/shared-server-architecture.md) y [docs/shared-server-runbook.md](docs/shared-server-runbook.md) (el modo local es el predeterminado soportado).
- **Historial de versiones**: ver [CHANGELOG.md](CHANGELOG.md).
