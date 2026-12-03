# DocOps QA

DocOps QA turns synthetic purchase-order PDFs into reviewed records that a purchasing operator can hand off as CSV or JSON. Django and PostgreSQL track the source, field evidence and decisions. PDFium reads native text and renders previews. Tesseract reads scanned pages locally. Operators resolve flagged values, assign an independent reviewer when required, and export an approved snapshot with an audit trail.

[Run the demo](#demo-with-two-accounts) · [OCR results](#evaluation) · [Shared-server plan](docs/shared-server-architecture.md) · [Architecture tour](docs/architecture-tour.html) · [Interview guide in Spanish](PORTFOLIO_GUIDE.md)

## Releases

See [GitHub Releases](https://github.com/alexanderlopezz26/docops-qa/releases) for published versions and the [tag list](https://github.com/alexanderlopezz26/docops-qa/tags). Release history is summarized in [CHANGELOG.md](CHANGELOG.md); the current release notes are [v0.5.0](docs/releases/v0.5.0.md).

## Run locally on Windows

Use CPython **3.15.2** (x64), PowerShell 7, PostgreSQL 18 binaries, and Tesseract 5.5.5 with both English (`eng`) and Spanish (`spa`) language data. The application binds to localhost. The database helper initializes a new PostgreSQL cluster inside `.runtime`, with a separate database, login, and generated credentials. The browser interface is available in English and Spanish; the selected interface language is saved to the operator account.

CPython **3.15.2 on Windows x64** is the recommended, tested setup. Django 6.1.3 sets the declared minimum at **3.12**. The applicable pins have matching wheels for standard CPython **3.12–3.15** on Windows x64 and Linux x86-64 with glibc 2.28 or newer. The other Python series and Linux still need application-level testing. Linux needs a separately configured local PostgreSQL server and Tesseract with the language data selected by each template because the database bootstrap script targets Windows. [Compatibility and extraction evidence](docs/extraction-evidence.md#runtime-and-reproducibility)

For the tested portable OCR setup, download the [MSYS2 x86-64 release archive](https://github.com/msys2/msys2-installer/releases/tag/2026-11-20), verify its published SHA-256, and extract `msys64` into `.runtime`. From the repository root, install the signed engine and model packages.

```powershell
$env:MSYSTEM = "UCRT64"
& .\.runtime\msys64\usr\bin\bash.exe -lc 'pacman -Sy --needed mingw-w64-ucrt-x86_64-tesseract-ocr mingw-w64-ucrt-x86_64-tesseract-data-eng mingw-w64-ucrt-x86_64-tesseract-data-spa'
```

The verified package versions were `tesseract-ocr 5.5.5-1` and `tesseract-data-eng 4.1.0-3`; install the matching Spanish `tesseract-data-spa` package as well. MSYS2 publishes the [engine](https://packages.msys2.org/packages/mingw-w64-ucrt-x86_64-tesseract-ocr), [English model](https://packages.msys2.org/packages/mingw-w64-ucrt-x86_64-tesseract-data-eng), and [Spanish model](https://packages.msys2.org/packages/mingw-w64-ucrt-x86_64-tesseract-data-spa) metadata. If Tesseract is already installed, set `DOCOPS_TESSERACT` to its absolute executable path in the following block.

```powershell
py -3.15 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install --only-binary=:all: -r requirements.txt
& $python -m pip check

.\scripts\start_local_db.ps1
. .\.runtime\local-env.ps1
$env:DOCOPS_TESSERACT = (Resolve-Path ".runtime/msys64/ucrt64/bin/tesseract.exe").Path
& $env:DOCOPS_TESSERACT --list-langs  # Confirm that eng and spa are listed

& $python manage.py migrate
& $python -m scripts.generate_documents
& $python manage.py runserver 127.0.0.1:8000 --noreload
```

Open [the local queue](http://127.0.0.1:8000/). On a new database, DocOps QA opens account creation automatically. Create a local operator account and optionally select **Load synthetic demo orders** to add three fictional purchase orders to that account. The form applies Django's configured password validators and signs you in after registration. The login page also offers account creation later, so you can add another local operator without using a terminal command.

### Interface language and document templates

Choose **English** or **Español** from the language selector in the header, including on the sign-in and registration pages. Before authentication the selection is kept in the session; after sign-in it is saved to the operator's `UserPreference` record and restored on future visits.

Use **Templates** to create or configure document profiles. The date setting can follow day/month/year, month/day/year, year/month/day, or **Detect when unambiguous**. In automatic mode, a numeric date such as `03/04/2026` is deliberately left for human review because it could represent either 3 April or 4 March. Each template defines its OCR language (`eng`, `spa` or `spa+eng`), field keys, labels and alternate labels/synonyms, data types, required fields and export order. The built-in **Purchase order** template is bilingual and includes common Spanish and English labels for supplier, order number, dates, currency, subtotal, tax/IVA and total. Select a template when uploading a PDF. Add your own labels when a supplier uses different wording.

The chosen template and its field definitions are snapshotted on the document and extraction run. Editing a template affects future uploads; it does not reinterpret documents already processed. Extracted values, review changes, audit events and approved snapshots remain in the project's PostgreSQL database. Values are stored under the stable field keys defined by the chosen template, so custom templates can produce different field sets.

Tesseract is called with the language allowlist selected by the template. A scanned PDF requires the corresponding `.traineddata` pack to be installed; if one is missing, DocOps flags the OCR problem for review instead of silently changing languages. Native PDF text extraction does not require OCR language packs. OCR language selection is not a guarantee that an arbitrary form can be understood: configure aliases to match the document, verify extracted evidence against its source page and keep uncertain values in human review.

### Shared-server deployment for teams

The supported setup described above is **Local mode**. A self-hosted shared-server design is being developed for teams: one central Django application and one private PostgreSQL database, with workstation browsers connecting over HTTPS (and an approved VPN where needed). PostgreSQL credentials stay on the server; workstations never connect directly to the database.

The development branch includes an initial, opt-in deployment configuration parser, Django security checks and server-mode rejection of public self-registration. It does **not** yet implement shared workspaces, invitation acceptance, the administrator member panel, workspace-wide document access, or the asynchronous job queue needed for safe multi-worker OCR. Do not set `DOCOPS_DEPLOYMENT_MODE=server` for team operation until those remaining components and the release gates have been implemented and verified.

See the [shared-server architecture](docs/shared-server-architecture.md), [administrator/workstation setup guide](docs/shared-server-runbook.md) and [shared-server UI/UX specification](docs/shared-server-ux.md) for the target topology, database-role separation, invitation model, permissions and rollout checklist. These documents describe the target design, not a currently available production deployment.

Use **Database** in the header for a read-only connection health check. It shows the engine, host, port and database name, but never displays passwords, secret keys or connection strings. The local bootstrap stores random credentials under the ignored `.runtime` directory and gives the application role no database-creation privilege. Do not copy `.runtime/local-env.ps1` or `postgres-admin.txt` into Git or share their contents.
The database helper defaults to PostgreSQL binaries in `C:\Program Files\PostgreSQL\18\bin` and port `56438`. On first use, pass `-PostgresBin` or `-Port` to override them. For a dedicated database you already provisioned, set the shell variables listed in [.env.example](.env.example). To stop the helper's database cluster, run `pg_ctl.exe stop -D .runtime/postgres -m fast` using your PostgreSQL binary path.

## Triage the document queue

Search **Your documents** by order number, supplier, or filename. The status menu shows counts across your matching documents before pagination. Choose **Needs review** to find fields that require attention, **Returned for correction** for reviewer feedback, or **Processing failed** to investigate extraction errors. **Awaiting extraction** includes uploads saved before processing could finish. Open one and choose **Process PDF** to resume it. A recorded processing error offers **Retry extraction** when the order is eligible. Reload the detail page to retry a temporarily unavailable page preview.

In the review form, follow a **Page** link beneath a field to jump to its source preview. Use the **Review fields** link in the page caption to return. If a correction fails field or note validation, the current draft stays in the form so you can fix and resubmit it. A revision conflict displays the latest saved values for a fresh review.

## Demo with two accounts

Use the same settings as the application shell. Existing installs can run `manage.py migrate` before enabling reviewers.

```powershell
& $python manage.py create_operator demo-reviewer
& $python manage.py set_reviewer demo-reviewer
```

1. Sign in with the operator account you created in the browser, upload `data/generated/po-00064.pdf` and change **Total** from `797.07` to `792.07`. Check **Include Total**, write a note and save. The corrected total equals the printed subtotal plus tax.
2. With the reviewer account created by the commands above, enter `demo-reviewer` in **Reviewer username** and click **Send for independent review**. The order awaits a decision and its fields are locked.
3. Sign in as `demo-reviewer` in a second browser profile. Open **Assigned reviews**, inspect the preview and return the order with a reason such as “Please confirm the supplier name against the source.”
4. Sign in again with the original operator account, verify the supplier, record your confirmation with **Save corrections**, and resubmit. As the reviewer, open the assignment again and approve it. As the owner, download CSV and JSON and inspect the two actors in **Audit history**.

An order can use personal approval until its first assignment. From then on it needs independent approval, even if returned. The owner can reassign a pending order to another active reviewer. The assigned reviewer can read the preview, fields and audit while the order is pending or after approving it. The owner downloads the source PDF and approved exports. Run `manage.py set_reviewer USERNAME --revoke` to remove review access for an account.

To demonstrate OCR, upload `po-00028.pdf` and inspect the page and confidence shown next to its extracted values. `po-00064-copy.pdf` exercises byte-for-byte deduplication. `po-00082.pdf` exercises a recorded processing failure.

## Export approved orders in one CSV

Approve two synthetic orders. In **Purchase orders**, open **Export approved orders**, select both and choose **Download selected CSV**. Use the order number, supplier and filename to identify each selection. The file has one header and one row per selected approved snapshot, in reverse approval order. You can select up to 20 orders per page. Downloading again returns the same data and leaves the approvals available.

To find an older approval, enter part of its order number, supplier or filename and choose **Search**. The filter covers all your approved orders and stays active as you move between result pages. Select and download the rows you need on the current page before changing the search or page. Use **Clear search** to return to all approvals.

The batch uses the same seven columns and spreadsheet-safe text handling as the individual CSV. If any selected order is unavailable to the current account or lacks an approved snapshot, the whole request fails. The CSV is a local handoff for a person or a downstream tool. Import rules for a specific ERP depend on its agreed format.

For a browser check, submit without a selection and confirm the error is announced next to the form. Move through the checkboxes with Tab, select with Space, and download with Enter on the button. Check that the downloaded rows match your selection, then reload and repeat the download. Check the same flow in a narrow viewport.

## API

The versioned API uses the same Django session, CSRF token and access rules as the UI. Include `X-CSRFToken` for authenticated writes. Use multipart field `pdf` for upload and JSON for review and retry. Send the current `revision` with each review action to guard against concurrent edits. Document responses expose `review_state`, `reviewer` and `review_assigned_at`.

| Method | Route | Purpose |
| --- | --- | --- |
| GET, POST | `/api/v1/documents/` | List owned documents or process an upload |
| GET | `/api/v1/documents/{id}/` | Read status, extraction and audit history |
| GET | `/api/v1/documents/{id}/fields/` | Read values, issues and field evidence |
| POST | `/api/v1/documents/{id}/process/` | Resume an upload or retry a recorded processing problem |
| GET | `/api/v1/reviews/` | List owned orders awaiting review or approval. Use `?scope=assigned` for your pending assignments |
| POST | `/api/v1/reviews/{id}/assign/` | Send or reassign the order with `revision` and reviewer username in `reviewer` |
| POST | `/api/v1/reviews/{id}/return/` | Return the assigned order with `revision` and `reason` |
| POST | `/api/v1/reviews/{id}/corrections/` | Save `revision`, `corrections` and `reason` |
| POST | `/api/v1/reviews/{id}/approve/` | Approve the snapshot at `revision` |
| GET | `/api/v1/documents/{id}/export/?format=json` | Download approved JSON or select `format=csv` |
| POST | `/api/v1/documents/exports/` | Download CSV for 1–20 distinct UUID strings in a JSON `document_ids` array |

## Evaluation

The v0.1.0 held-out results below provide the historical extraction baseline. See [extraction evidence](docs/extraction-evidence.md) for the held-out orientation and layout comparisons.

The current extractor can recover a sideways or upside-down single-page scan when the first OCR pass finds no supported field evidence. A rotated reading must pass the same checks for all seven fields. The evidence retains the original page number and includes the counterclockwise correction angle in `rotation_degrees`. See the [orientation experiment](docs/extraction-evidence.md#orientation-experiment).

Scanned forms can also place a typed value directly below its label. The extractor uses adjacent Tesseract line bounds and requires two distinct aligned fields on the page before it adopts that layout. Recovered evidence includes `layout: "stacked"`. When a value is supported only by the line association, check the source page, select that field in the review form and save it with a note before approval. [Stacked-layout evidence](docs/extraction-evidence.md#stacked-layout-experiment)

```powershell
& $python -m scripts.generate_documents
& $python -m scripts.evaluate_extraction --partition calibration --calibrate --output data/generated/calibration.json
& $python -m scripts.evaluate_extraction --partition test --output data/generated/evaluation.json
```

Seed `730031` generates 120 files, including 108 unique document families and 12 byte-identical copies across three templates. The final partition contains 24 unique orders and one excluded duplicate. All metrics below use automatic extraction before any human intervention. A field exactly matches if its canonical value equals the manifest value. A document exactly matches only if all seven fields match. An omitted value, unsupported format, or processing failure counts as a miss for each affected field.

Calibration compared Tesseract line-confidence cutoffs of 0, 55, 70 and 85. All deferred every case that needed review on the calibration set. Cutoffs 0 and 55 sent 9/24 records to the review queue, versus 10/24 for 70 and 85. The application uses 55, the highest cutoff tied on those criteria. The final test ran after fixing it.

| Final held-out result | Native text | Native text + OCR |
| --- | ---: | ---: |
| Exact fields, clean supported orders | 48/84 (57.1%) | 84/84 (100%) |
| Exact fields, all orders | 84/168 (50.0%) | 130/168 (77.4%) |
| Exact orders, all orders | 6/24 (25.0%) | 12/24 (50.0%) |
| Deferral precision | 18/18 | 12/12 |
| Deferral recall | 18/18 | 12/12 |
| Known defect deferrals | 10/10 | 10/10 |
| Review queue rate | 16/24 (66.7%) | 10/24 (41.7%) |
| Processing failures | 2/24 | 2/24 |
| Critical extraction errors that reached ready state | 0/24 | 0/24 |
| Extraction latency p50 / p95 | 390 / 533 ms | 530 / 1,187 ms |

A deferral is a review or processing failure. Cases need deferral when the manifest marks a known defect or the automatic result differs from ground truth. Clean supported orders cover six native, four scanned and two mixed orders. Degraded scans matched 10/14 fields with OCR and 0/14 with native text alone. Both corrupt PDFs failed to open by design. The generated JSON includes per-field and scenario breakdowns. Latency includes worker startup, parsing, and applicable OCR. It excludes upload, database operations, and human review. Measured on Windows x64 build 26300 with an AMD Ryzen 5 4600H and about 16 GB RAM.

One separate browser demo order matched 7/7 fields after correction, versus 6/7 before. That measures the demonstrated correction only. The synthetic final set is small and tightly controlled. Generalization to arbitrary layouts, real invoices, additional languages, and a production workload remains unmeasured.

## Tests and design

```powershell
& $python manage.py check
& $python manage.py makemigrations --check --dry-run
$env:DOCOPS_TEST_POSTGRES = "1"
& $python -m pytest -q
```

The PostgreSQL suite creates a separate test database and exercises duplicate uploads, concurrent approvals, and reassignment racing with approval. Without `DOCOPS_TEST_POSTGRES`, pytest uses in-memory SQLite and skips the PostgreSQL row-lock tests. The real OCR tests require the English model.

The Django monolith uses PostgreSQL transactions to keep uploads, edits and approved snapshots consistent. PDFium handles text and raster rendering in a bounded subprocess. Tesseract runs only on pages with insufficient native text. The parser records page-level evidence and checks each amount with `Decimal`. Scope and implementation trade-offs are in [Architecture](ARCHITECTURE.md). See [Project plan](PROJECT_PLAN.md) and [Project status](TASKS.md) for phase history.

Open [the architecture tour](docs/architecture-tour.html) as a local file in your browser to follow a document through the code. For a database backup, restore drill, or update, use the [maintenance guide](docs/maintenance.md).

Django and pytest-django use BSD-3-Clause, pytest uses MIT, psycopg uses LGPL-3.0-only, Pillow uses MIT-CMU, and ReportLab uses BSD terms. The Python 3.12 backport typing-extensions uses PSF-2.0. The pypdfium2 distribution includes BSD-3-Clause, Apache-2.0 and bundled third-party notices. Tesseract and the English model use Apache-2.0. The dataset contains fictional names and values and is generated using PDF standard fonts. The repository includes source and dependency pins.

## Engineering lessons

- A field can have high OCR confidence and still be wrong. Exact matching measures extraction quality, while missing fields, conflicting evidence and arithmetic checks determine whether an operator should inspect a result.
- A row lock serializes review writes. A revision check catches an operator acting on an older view of the order. Storing the approval snapshot in the same transaction as its audit event makes the export traceable.
- Keep related document variants in one partition. Excluding byte-identical copies keeps repeated orders from inflating the reported accuracy.
