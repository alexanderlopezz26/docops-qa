# OCR extraction evidence

This document preserves product-relevant experimental results for the current extraction workflow. The development, calibration and validation datasets described here are synthetic. They do not estimate accuracy on real customer documents.

## Historical held-out baseline

The historical held-out baseline contains **130/168 exact fields** and **12/24 exact orders**, with zero incorrect orders left unreviewed. The seven-field evaluation used seed `730031`, 60 unique development orders and 24 calibration orders. The final historical partition was kept separate from tuning.

The reproducible evaluator is [scripts/evaluate_extraction.py](../scripts/evaluate_extraction.py). It checks input-manifest hashes and excludes duplicate documents.

## Orientation experiment

When the first OCR pass finds no supported field evidence, the candidate retries orthogonal rotations of a single-page scan. It accepts the first reading that satisfies all seven field checks and retains the original page as evidence. The implementation is in [documents/worker.py](../documents/worker.py); the parser records the counterclockwise rotation in [documents/domain.py](../documents/domain.py).

Development and validation each used 21 new document families, seven fields per document, distinct seeds and order identifiers. Baseline and candidate were compared on identical PDF bytes.

| Partition | Exact fields, baseline → candidate | Exact orders, baseline → candidate | Fields recovered / lost | Incorrect orders left ready |
|---|---:|---:|---:|---:|
| Development | 21/147 → 91/147 | 3/21 → 13/21 | 70 / 0 | 0 → 0 |
| Validation | 21/147 → 91/147 | 3/21 → 13/21 | 70 / 0 | 0 → 0 |

In validation, the candidate recovered 9/9 clean rotated orders and 1/3 rotated-and-degraded orders. It preserved 3/3 normally oriented orders. Six of six cases with a missing tax field or inconsistent total remained routed to review. The result applies to three synthetic templates and single-page orthogonal rotations; it does not establish performance on arbitrary layouts or multi-page documents.

Validation p50/p95 latency was 1126/1500 ms for the baseline and 2521/6157 ms for the candidate. These single-pass measurements include worker startup and OCR, so they are descriptive rather than a general throughput claim.

Reproduce with `python -m scripts.evaluate_orientation --partition development` or `--partition validation`, with Tesseract configured.

## Stacked-layout experiment

The stacked-layout candidate associates a value on a line below its label using Tesseract line geometry. It requires corroboration from distinct aligned fields and preserves source-page and layout evidence.

| Partition | Exact fields, baseline → candidate | Exact orders, baseline → candidate | Fields recovered / lost | Incorrect orders left ready |
|---|---:|---:|---:|---:|
| Development | 56/168 → 146/168 | 3/24 → 8/24 | 90 / 0 | 0 / 24 → 0 / 24 |
| Validation | 56/168 → 145/168 | 3/24 → 7/24 | 89 / 0 | 0 / 24 → 0 / 24 |

In validation, clean stacked cases improved from 3/21 to 21/21 exact fields; degraded stacked cases improved from 2/21 to 13/21. Inline layouts retained 21/21 fields. Fifteen deliberately defective controls per partition remained routed to review. The synthetic sample does not estimate accuracy on real orders, dense tables or ambiguous layouts.

The evaluator is [scripts/evaluate_layout.py](../scripts/evaluate_layout.py). The implementation is in [documents/worker.py](../documents/worker.py).

## Human confirmation for uncertain associations

A later regression demonstrated that a nearby, correctly recognized number could be geometrically associated with the wrong label while still agreeing with arithmetic. The candidate keeps the OCR observation and its page evidence but requires an operator to confirm the uncertain association before the order can become ready.

In the synthetic regression, the questionable order in ready state changed from 1/1 to 0/1. Existing approved snapshots remain preserved. Relevant checks are in [tests/test_workflow.py](../tests/test_workflow.py) and [tests/test_domain.py](../tests/test_domain.py); operational explanation is in [docs/maintenance.md](maintenance.md).

## Runtime and reproducibility

The declared minimum is CPython 3.12. The tested application environment for the latest candidate was Windows x64, CPython 3.15.2, PostgreSQL 18.6 and Tesseract 5.5.5 with English data. Dependency wheel availability was checked for CPython 3.12–3.15 on Windows x64 and Linux x86-64 with glibc 2.28 or newer; this is not equivalent to application-level testing on every platform.

The clean-copy verification reported 49 passing tests, zero failures and zero skips, plus `pip check`, migrations, Django system checks and migration-drift checks. A separate offline attempt to install into an empty virtual environment was blocked because the authorized local wheel sources did not contain `asgiref==3.13.0`; this is not evidence of a successful empty-environment installation. Linux and Python 3.12–3.14 application runs remain unverified.

For focused regression checks:

```powershell
python -m pytest -q tests/test_workflow.py -k "aligned_reference or scan_persists_recovered_evidence or upgrade_flags_open"
python -m pytest -q tests/test_domain.py tests/test_extraction.py -k stacked
```

A full run additionally requires the configured local PostgreSQL test database and Tesseract executable described in the [README](../README.md#run-locally-on-windows).

## Interpretation

Field-level exactness, order-level exactness and the rate of incorrect orders left ready are separate measures. Deriving a value arithmetically does not prove that OCR associated it with the correct source label. Ambiguous evidence remains subject to human review. All results in this document are controlled synthetic evaluations, not evidence of real-world customer accuracy.

External technical reference: [Tesseract quality and layout guidance](https://tesseract-ocr.github.io/tessdoc/ImproveQuality.html).

## Bilingual template support (v0.5.0, evaluation pending)

The extraction pipeline now accepts an owner-selected template schema and an allowlisted OCR language setting: `eng`, `spa`, or `spa+eng`. Template aliases are normalized for case, accents and punctuation before being associated with stable field keys. The selected field definitions are snapshotted on the document, extraction run and approved record so later edits to a template do not change the historical meaning of an existing order.

The earlier controlled evaluation in this document used English Tesseract data. It does **not** establish accuracy for Spanish or mixed-language documents. The Spanish language pack is an added runtime requirement for the default bilingual template. A new Spanish/mixed-language evaluation with independent ground truth, field-level exact match, order-level exact match, false-ready rate and latency measurements is required before making accuracy claims. OCR confidence remains a review signal, not a calibrated probability of correctness. Custom templates support configured labels and supported field data types; they do not make arbitrary layouts, handwriting or all supplier formats automatically understood.
