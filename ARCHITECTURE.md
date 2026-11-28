# Architecture

## Proposed decisions

- Django templates and session authentication serve the operator, with JSON endpoints reusing the same workflow.
- PostgreSQL owns document state, source evidence, audit events and approved snapshots.
- PDFium handles native text and bitmap rendering in an isolated worker process. Tesseract OCR handles pages whose text is insufficient. Store uploads outside static files.
- Scope records to their uploader. Require an explicit approval before exposing an export.
- Evaluate synthetic document families in fixed development, calibration and test partitions.
