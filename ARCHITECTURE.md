# Architecture

```mermaid
flowchart LR
    A[Authenticated upload] --> B[Validate and deduplicate]
    B --> C[(PostgreSQL)]
    C --> D[Bounded PDFium worker]
    D --> E[Native text or local OCR]
    E --> F[Canonical values and evidence]
    F --> G[Review or ready for approval]
    G --> H[Explicit approval]
    G --> J[Assigned independent reviewer]
    J --> H
    J -->|Return with reason| G
    H --> I[Approved JSON or CSV]
    F --> C
    H --> C
```

## Responsibility and state

Django templates and the JSON API share the workflow in `documents/services.py`. Each upload belongs to its uploader. An explicit assignment grants one active member of the reviewer group access to that order's raster preview, extracted values and audit. Source PDF downloads and approved exports are scoped to the uploader.

| Record | Responsibility |
| --- | --- |
| Document | Owner, display name, SHA-256, extraction status, revision, current values, issues and current review assignment |
| SourcePDF | Private bytes stored separately from frequently queried metadata |
| RejectedUpload | Actor and reason for authenticated uploads rejected before storage |
| ExtractionRun | Method, version, duration, normalized values, field evidence and errors |
| AuditEvent | Actor, timestamp and upload, retry, correction, assignment, return or approval details |
| ApprovedRecord | Immutable snapshot in the application workflow, with approver and timestamp |

The source and its upload event commit together. An exact-byte repeat scoped to the owner reuses the existing record and adds an audit event. The owner/checksum constraint also protects concurrent submissions. Processing starts from `uploaded`, takes a document row lock, and commits the run and state together. If the process or database aborts before commit, the stored `uploaded` document can be resumed. This synchronous design limits operational complexity and holds one row lock during bounded extraction.

`ready` means validation permits approval by the appropriate operator. `needs_review` carries structured extraction or validation reasons. `failed` records a processing error. An explicit retry creates an additional run and requires the current revision. A document with a processing or OCR failure can be retried while its latest values still come from extraction.

## Independent review

The review state tracks responsibility independently of extraction status. Existing orders migrate as `personal`. An owner can assign a valid order, moving it to `pending`. The owner can reassign it, and editing is locked while pending. The active reviewer can return it with a reason or approve it. A return moves it to `returned`, where the owner can edit and resubmit. Independent approval moves it to `completed`. Once assigned, only an independent reviewer can approve the order.

Assignments, returns, corrections and approvals take the same PostgreSQL document row lock and verify the current revision. Reassignment while another user approves therefore yields one state change. The losing operation must reload or has lost access. The reviewer group is managed locally through a Django management command. Revocation removes access to assigned records on subsequent requests. A current reviewer can consult their completed decision via the document URL. The assigned queue lists pending orders oldest first.

Approval rechecks business rules and creates a snapshot and audit event atomically. CSV and JSON read that snapshot. Each assignment event records the reviewer username, and each reassignment records both the old and new reviewer usernames.

The batch CSV selects up to 20 approved snapshots in one owner-scoped query and checks that every requested ID matched before writing the response. Foreign, missing and unapproved IDs share one error. The browser form and JSON API require CSRF for authenticated POSTs. Both CSV paths use the same serializer and spreadsheet prefix handling. Downloads read existing snapshots and can be retried without changing workflow state.

The owner queue filters by filename, current order number or current supplier. The status breakdown is a database aggregate over the owner's matching rows. Pending and returned reviews have their own categories, so a document counts once in the breakdown. The list is paginated after filtering. The export list searches approved snapshot values. The API retains its original listing scope and pagination.

## Field decisions

The three supported label sets are shared with the synthetic generator. Evidence preserves each candidate's raw value, page, method and OCR line confidence where available. Conflicting normalized candidates cause review. Identical normalized candidates can corroborate one another. OCR confidence is the minimum word score in a line and carries no calibrated probability interpretation.

Dates accept `YYYY-MM-DD`, `DD/MM/YYYY` and `YYYY/MM/DD` and normalize to ISO. Order IDs normalize to upper-case `PO-00000` format. Currency normalizes to USD, MXN or EUR. Supplier names retain case and collapse whitespace. Money accepts decimal points, decimal commas with two fractional digits, and common grouped formats. Values are nonnegative, normalized to two decimals using `ROUND_HALF_UP`, and serialized as strings. The monetary rule allows a difference of up to 0.01 between subtotal plus tax and total. Operators acknowledge a questionable field by including it in a correction with a reason. Late approval always uses the current effective values.

## Defensive parsing

Django caps the request length and file count before PDF processing. The upload service checks extension, media type, file size and signature, and logs authenticated rejections without retaining their bytes. A request over the outer body limit receives 413 and an operational warning before the multipart body is decoded.

PDFium runs in a short-lived child process with a scoped temporary directory, a reduced environment, and a 512 MiB memory bound. Windows uses a Job Object that includes OCR child processes. The parent enforces a 35-second deadline. The worker allows up to 8 pages, 1,600 points per dimension and 30,000 characters across a document. OCR is triggered below 35 alphanumeric characters on a page. Rendering uses a fixed scale, OCR has an 8-second per-call deadline and a 24-second shared OCR budget, and TSV output is capped before parsing. If processing limits cannot be established, the request records a failure.

The PDF renderer produces PNG previews on authenticated routes. The application never invokes PDF JavaScript, launches embedded content or serves the original as an inline PDF. Source downloads use a UUID filename and an attachment response. The browser receives a restrictive CSP, Django's CSRF checks cover writes, and CSV quoting and formula-prefix handling protect common spreadsheet imports. Worker isolation constrains resources. It runs under the same operating-system identity, so this MVP is limited to local synthetic data.

The preview endpoint returns a plain 503 on local worker I/O or result-decoding failures. The operator can reload to retry. The preview has no workflow write side effects.

The [offline architecture tour](docs/architecture-tour.html) links the upload, OCR, review, and export stages to their implementations. The [maintenance guide](docs/maintenance.md) covers backing up the database and rehearsing recovery into an empty target.

## Interview notes

- **ES** Justifico el monolito porque la auditoría y el estado aprobado requieren consistencia transaccional. Acepté la latencia de un proceso síncrono para evitar una cola adicional en un MVP local.
- **EN** The review signal has two jobs. Business rules catch contradictions and missing fields. The OCR score flags uncertain text, while a human still controls every approved export.
- **ES** Separé el error de extracción del error que las reglas dejan pasar. El segundo mide el riesgo de presentar un registro incorrecto como listo para aprobar, aunque todas las exportaciones requieran aprobación.
- **ES** El bloqueo de fila y la revisión optimista resuelven una carrera concreta. Si el propietario reasigna mientras el primer revisor intenta aprobar, sólo una operación puede modificar la versión que ambos abrieron.
