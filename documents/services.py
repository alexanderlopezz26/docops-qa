import hashlib
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor

from django.db import close_old_connections, transaction
from django.utils import timezone

from .calibration import calibrate_extraction, record_field_outcomes
from .document_types import classify_document_type, extract_related_po_numbers
from .domain import (
    EXTRACTOR_VERSION, PDF_LIMIT, normalize_label, normalize_value,
    schema_fields, stacked_review_issues, validate,
)
from .extraction import extract
from .fiscal_mx import XML_SIZE_LIMIT, parse_and_validate_cfdi40
from .job_queue import drain_pending_jobs, enqueue_document_job
from .models import (
    ApprovedRecord, AuditEvent, BatchUpload, Document, DocumentType,
    ExtractionRun, RejectedUpload, SourcePDF,
)
from .reconciliation import match_vendor
from .template_services import ensure_default_template, template_snapshot
from .reviewers import eligible_reviewers, is_reviewer

logger = logging.getLogger(__name__)
BATCH_MAX_FILES = 50
_BATCH_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="docops-batch")

Status = Document.Status
ReviewState = Document.ReviewState


class WorkflowError(Exception):
    def __init__(self, code, status=400, issues=None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.issues = issues or []


def event(document, actor, action, **details):
    AuditEvent.objects.create(document=document, actor=actor, action=action, details=details)


def reject_upload(actor, code, status=400):
    RejectedUpload.objects.create(actor=actor, reason=code)
    raise WorkflowError(code, status)


def _validate_document_upload(uploaded_file, *, allow_xml=True):
    if uploaded_file is None:
        raise WorkflowError("pdf_extension_required")
    lower_name = (uploaded_file.name or "").lower()
    is_xml = allow_xml and lower_name.endswith(".xml")
    if is_xml:
        allowed_xml_types = {"application/xml", "text/xml", "application/octet-stream", "text/plain"}
        if uploaded_file.content_type not in allowed_xml_types:
            raise WorkflowError("pdf_media_type_required")
        if not 0 < uploaded_file.size <= XML_SIZE_LIMIT:
            raise WorkflowError("file_size_limit", 413)
        content = uploaded_file.read(XML_SIZE_LIMIT + 1)
        if len(content) > XML_SIZE_LIMIT:
            raise WorkflowError("file_size_limit", 413)
        stripped = content.lstrip()
        if not (stripped.startswith(b"<?xml") or stripped.startswith(b"<")):
            raise WorkflowError("pdf_signature_required")
        name = uploaded_file.name.replace("\\", "/").split("/")[-1]
        name = "".join(character for character in name if character.isprintable())[:200] or "upload.xml"
        return name, content, Document.SourceFormat.XML

    if not lower_name.endswith(".pdf"):
        raise WorkflowError("pdf_extension_required")
    if uploaded_file.content_type not in {"application/pdf", "application/octet-stream"}:
        raise WorkflowError("pdf_media_type_required")
    if not 0 < uploaded_file.size <= PDF_LIMIT:
        raise WorkflowError("file_size_limit", 413)
    content = uploaded_file.read(PDF_LIMIT + 1)
    if len(content) > PDF_LIMIT:
        raise WorkflowError("file_size_limit", 413)
    if not re.match(rb"%PDF-[12]\.[0-9](?:\r|\n)", content[:12]):
        raise WorkflowError("pdf_signature_required")
    name = uploaded_file.name.replace("\\", "/").split("/")[-1]
    name = "".join(character for character in name if character.isprintable())[:200] or "upload.pdf"
    return name, content, Document.SourceFormat.PDF


def upload(actor, pdf, template=None, *, document_type=None):
    try:
        name, content, source_format = _validate_document_upload(pdf, allow_xml=True)
    except WorkflowError as err:
        reject_upload(actor, err.code, err.status)
    template = template or ensure_default_template(actor)
    if template.owner_id != actor.pk or not template.is_active:
        raise WorkflowError("invalid_template", 404)
    inferred_type = document_type or (
        DocumentType.CFDI_XML if source_format == Document.SourceFormat.XML else template.document_type
    )
    return store_pdf(
        actor, name, content, template=template,
        source_format=source_format, document_type=inferred_type,
    )


@transaction.atomic
def store_pdf(actor, name, content, *, template=None, source_format=None, document_type=None):
    fmt = source_format or Document.SourceFormat.PDF
    defaults = {"source_name": name, "source_format": fmt}
    if document_type:
        defaults["document_type"] = document_type
    elif fmt == Document.SourceFormat.XML:
        defaults["document_type"] = DocumentType.CFDI_XML
    if template is not None:
        if template.owner_id != actor.pk or not template.is_active:
            raise WorkflowError("invalid_template", 404)
        defaults.update(template=template, template_snapshot=template_snapshot(template))
        if not document_type and fmt == Document.SourceFormat.PDF:
            defaults["document_type"] = template.document_type
    document, created = Document.objects.get_or_create(
        owner=actor, checksum=hashlib.sha256(content).hexdigest(), defaults=defaults,
    )
    if created:
        SourcePDF.objects.create(document=document, content=content)
        event(document, actor, "uploaded", template_id=str(template.pk) if template else None)
    else:
        event(document, actor, "duplicate_upload")
    return document, created


def locked(document):
    return Document.objects.select_for_update().get(pk=document.pk, owner=document.owner_id)


def require_owner(document, actor):
    if document.owner_id != actor.pk:
        raise WorkflowError("not_found", 404)


def can_decide_review(document, actor):
    return (
        document.review_state == ReviewState.PENDING
        and document.reviewer_id == actor.pk
        and is_reviewer(actor)
    )


def can_retry(document, run):
    if run is None or not (run.error_code or run.ocr_error):
        return False
    if document.status not in {Status.FAILED, Status.REVIEW}:
        return False
    last_edit = document.events.filter(action__in=("extracted", "corrected")).last()
    return last_edit is not None and last_edit.action == "extracted"


def detect_business_duplicate(document, values):
    """Flag another document owned by the same user with the same order_number and supplier."""
    order_number = (values or {}).get("order_number")
    supplier = (values or {}).get("supplier")
    if not order_number or not supplier:
        return None
    exists = Document.objects.filter(
        owner_id=document.owner_id,
        status__in=(Status.READY, Status.APPROVED),
        values__order_number=order_number,
        values__supplier=supplier,
    ).exclude(pk=document.pk).exists()
    if exists:
        return {"field": "order_number", "code": "duplicate_order_number"}
    return None


@transaction.atomic
def process(document, actor, *, retry=False, revision=None):
    document = locked(document)
    require_owner(document, actor)
    if retry:
        check_revision(document, revision)
        if not can_retry(document, document.runs.first()):
            raise WorkflowError("processing_already_complete", 409)
    elif document.status != Status.UPLOADED:
        return document

    schema = document.template_snapshot or None
    if document.source_format == Document.SourceFormat.XML:
        result = parse_and_validate_cfdi40(bytes(document.source.content))
    else:
        result = extract(bytes(document.source.content), template=schema)
    error = result.get("error", "")
    values = result.get("values", {})
    line_items = result.get("line_items", [])
    evidence = result.get("evidence", {})
    fiscal_validation = result.get("fiscal_validation", {})
    issues = [*result.get("issues", []), *stacked_review_issues(values, evidence)]
    if not error:
        dup_issue = detect_business_duplicate(document, values)
        if dup_issue:
            issues.append(dup_issue)
    if error:
        issues = [{"field": "", "code": error}]

    # Classify procurement document type, extract PO references, match vendor catalog, and calibrate confidence.
    raw_lines = result.get("raw_lines") or [
        {"text": f"{k}: {m.get('raw', '')}"}
        for k, ms in (evidence or {}).items()
        for m in ms
    ]
    template_doc_type = (document.template.document_type if document.template_id else "") or document.document_type
    doc_type = classify_document_type(
        raw_lines,
        filename=document.source_name,
        source_format=document.source_format,
        template_doc_type=template_doc_type,
    )
    related_pos = result.get("related_po_numbers") or extract_related_po_numbers(raw_lines, values)
    vendor = match_vendor(document.owner, values.get("supplier", ""), values.get("tax_id", ""))
    cal = calibrate_extraction(
        values=values,
        evidence=evidence,
        issues=issues,
        document_type=doc_type,
        schema=schema,
        vendor=vendor,
        owner=document.owner,
        error_code=error,
    )

    document.page_count = result.get("page_count", 0)
    document.values = values
    document.line_items = line_items
    document.issues = issues
    document.document_type = doc_type
    document.vendor = vendor
    document.related_po_numbers = related_pos
    document.fiscal_validation = fiscal_validation
    document.confidence_summary = cal
    document.risk_decision = cal["risk_decision"]
    document.status = Status.FAILED if error else (Status.REVIEW if issues else Status.READY)
    document.revision += 1
    document.save(update_fields=[
        "page_count", "values", "line_items", "issues", "document_type", "vendor",
        "related_po_numbers", "fiscal_validation", "confidence_summary", "risk_decision",
        "status", "revision",
    ])
    run = ExtractionRun.objects.create(
        document=document, version=EXTRACTOR_VERSION, method=result.get("method", ""),
        duration_ms=result.get("duration_ms", 0), error_code=error, ocr_error=result.get("ocr_error", ""),
        evidence=evidence, values=values, line_items=line_items, issues=issues,
        template_snapshot=schema or {},
    )
    event(document, actor, "extracted", run_id=run.id, status=document.status, retry=retry)
    return document


def check_revision(document, revision):
    if type(revision) is not int or revision != document.revision:
        raise WorkflowError("stale_revision", 409)


def check_review(document, revision):
    check_revision(document, revision)
    if document.status not in {Status.REVIEW, Status.READY}:
        raise WorkflowError("invalid_document_state", 409)


def review_reason(reason):
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 400:
        raise WorkflowError("review_reason_required")
    return reason.strip()


def require_valid_values(document):
    issues = document.issues or validate(document.values, document.template_snapshot or None)
    if issues:
        raise WorkflowError("unresolved_review_issues", 409, issues)


@transaction.atomic
def assign_review(document, actor, revision, username):
    document = locked(document)
    require_owner(document, actor)
    check_review(document, revision)
    require_valid_values(document)
    if not isinstance(username, str) or not 1 <= len(username.strip()) <= 150:
        raise WorkflowError("invalid_reviewer")
    reviewer = eligible_reviewers().exclude(pk=actor.pk).filter(username=username.strip()).first()
    if reviewer is None:
        raise WorkflowError("invalid_reviewer")
    audit = {"reviewer": reviewer.get_username()}
    reassigned = document.review_state == ReviewState.PENDING
    if reassigned:
        if document.reviewer_id == reviewer.pk:
            raise WorkflowError("reviewer_already_assigned", 409)
        audit["previous_reviewer"] = document.reviewer.get_username()
    document.reviewer = reviewer
    document.review_state = ReviewState.PENDING
    document.review_assigned_at = timezone.now()
    document.revision += 1
    document.save(update_fields=["reviewer", "review_state", "review_assigned_at", "revision"])
    event(document, actor, "review_reassigned" if reassigned else "review_assigned", **audit)
    return document


@transaction.atomic
def return_review(document, actor, revision, reason):
    document = locked(document)
    if not can_decide_review(document, actor):
        raise WorkflowError("not_found", 404)
    check_review(document, revision)
    reason = review_reason(reason)
    document.review_state = ReviewState.RETURNED
    if document.issues:
        document.status = Status.REVIEW
    document.revision += 1
    document.save(update_fields=["review_state", "status", "revision"])
    event(document, actor, "review_returned", reason=reason)
    return document


@transaction.atomic
def correct(document, actor, revision, corrections, reason):
    document = locked(document)
    require_owner(document, actor)
    check_review(document, revision)
    if document.review_state == ReviewState.PENDING:
        raise WorkflowError("review_is_pending", 409)
    reason = review_reason(reason)
    field_specs = {item["key"]: item for item in schema_fields(document.template_snapshot or None)}
    if not isinstance(corrections, dict) or not corrections or corrections.keys() - field_specs.keys():
        raise WorkflowError("invalid_fields")
    values = document.values.copy()
    changes = {}
    for field, raw in corrections.items():
        if not isinstance(raw, str) or len(raw) > 200:
            raise WorkflowError("invalid_field_value")
        value = normalize_value(
            field, raw, field_specs[field].get("data_type"),
            date_order=document.template_snapshot.get("date_order", "dmy"),
        )
        if value is None:
            raise WorkflowError("invalid_field_value", issues=[{"field": field, "code": "invalid"}])
        values[field] = value
        changes[field] = {"from": document.values.get(field), "to": value}

    issues = validate(values, document.template_snapshot or None, line_items=document.line_items or None)
    issues.extend(
        entry for entry in document.issues
        if entry["code"] in {
            "low_ocr_confidence", "ambiguous", "ambiguous_date", "invalid",
            "confirm_stacked_value", "duplicate_order_number",
        }
        and entry["field"] not in changes
    )
    unresolved = {entry["field"] for entry in issues if entry["code"] in {"ambiguous", "ambiguous_date", "invalid"}}
    issues = [entry for entry in issues if entry["code"] != "missing" or entry["field"] not in unresolved]
    document.values = values
    document.issues = issues
    document.status = Status.REVIEW if issues else Status.READY
    document.revision += 1
    document.save(update_fields=["values", "issues", "status", "revision"])
    event(document, actor, "corrected", changes=changes, reason=reason)
    return document


@transaction.atomic
def approve(document, actor, revision):
    document = locked(document)
    owner = document.owner_id == actor.pk
    if not owner and not can_decide_review(document, actor):
        raise WorkflowError("not_found", 404)
    check_review(document, revision)
    if owner and document.review_state != ReviewState.PERSONAL:
        raise WorkflowError("independent_review_required", 409)
    require_valid_values(document)
    # Freeze the approved values in the same transaction as the status and audit event.
    ApprovedRecord.objects.create(
        document=document, actor=actor, values=document.values,
        line_items=document.line_items,
        template_snapshot=document.template_snapshot,
    )
    document.status = Status.APPROVED
    if not owner:
        document.review_state = ReviewState.COMPLETED
    document.revision += 1
    document.save(update_fields=["status", "review_state", "revision"])
    record_field_outcomes(
        document,
        document.values,
        was_auto_accepted=(document.risk_decision == Document.RiskDecision.AUTO_APPROVED),
    )
    event(document, actor, "approved")
    return document


def _validate_pdf_upload(pdf):
    if pdf is None or not pdf.name.lower().endswith(".pdf"):
        raise WorkflowError("pdf_extension_required")
    if pdf.content_type not in {"application/pdf", "application/octet-stream"}:
        raise WorkflowError("pdf_media_type_required")
    if not 0 < pdf.size <= PDF_LIMIT:
        raise WorkflowError("file_size_limit", 413)
    content = pdf.read(PDF_LIMIT + 1)
    if len(content) > PDF_LIMIT:
        raise WorkflowError("file_size_limit", 413)
    if not re.match(rb"%PDF-[12]\.[0-9](?:\r|\n)", content[:12]):
        raise WorkflowError("pdf_signature_required")
    name = pdf.name.replace("\\", "/").split("/")[-1]
    name = "".join(character for character in name if character.isprintable())[:200] or "upload.pdf"
    return name, content


def test_template_pdf(actor, template, pdf):
    """Run extraction against a sample PDF without persisting any document."""
    if template is None or template.owner_id != actor.pk:
        raise WorkflowError("invalid_template", 404)
    _, content = _validate_pdf_upload(pdf)
    schema = template_snapshot(template)
    return extract(content, template=schema)


@transaction.atomic
def promote_template_alias(document, actor, field_key, alias_text):
    """Explicitly add a human-verified alias to the document's template field (safe HITL learning)."""
    document = locked(document)
    require_owner(document, actor)
    if not document.template_id:
        raise WorkflowError("invalid_template", 404)
    template = document.template
    if template.owner_id != actor.pk or not template.is_active:
        raise WorkflowError("invalid_template", 404)
    alias = " ".join(str(alias_text or "").split()).strip()
    norm_alias = normalize_label(alias)
    if not norm_alias or len(alias) > 80:
        raise WorkflowError("invalid_field_value")

    target_field = template.fields.filter(key=field_key).first()
    if target_field is None:
        raise WorkflowError("invalid_fields")

    for other in template.fields.all():
        existing_norms = {normalize_label(other.label), *(normalize_label(a) for a in (other.aliases or []))}
        if norm_alias in existing_norms:
            if other.pk == target_field.pk:
                return template, False
            raise WorkflowError("alias_conflict", 409)

    aliases = list(target_field.aliases or [])
    if len(aliases) >= 20:
        raise WorkflowError("alias_limit_reached", 400)
    aliases.append(alias)
    target_field.aliases = aliases
    target_field.save(update_fields=["aliases"])
    template.revision += 1
    template.save(update_fields=["revision", "updated_at"])
    event(document, actor, "alias_promoted", template_id=template.pk, field=field_key, alias=alias)
    return template, True


def _run_batch_worker(batch_id, doc_ids, actor_id, *, manage_connections=True):
    if manage_connections:
        close_old_connections()
    try:
        BatchUpload.objects.filter(pk=batch_id).update(status=BatchUpload.Status.PROCESSING)
        drain_pending_jobs(batch_id=batch_id, limit=max(len(doc_ids) + 5, BATCH_MAX_FILES), manage_connections=False)
    finally:
        if manage_connections:
            close_old_connections()


def upload_batch(actor, files, template=None, *, sync=None):
    """Validate and queue up to BATCH_MAX_FILES PDFs/XMLs via persistent ProcessingJob records."""
    if not files or not 1 <= len(files) <= BATCH_MAX_FILES:
        raise WorkflowError("invalid_batch_size")
    template = template or ensure_default_template(actor)
    if template.owner_id != actor.pk or not template.is_active:
        raise WorkflowError("invalid_template", 404)

    batch = BatchUpload.objects.create(
        owner=actor,
        template=template,
        total_files=len(files),
        status=BatchUpload.Status.QUEUED,
    )
    accepted = []
    rejected = []
    for item in files:
        try:
            name, content, source_format = _validate_document_upload(item, allow_xml=True)
        except WorkflowError as err:
            RejectedUpload.objects.create(actor=actor, reason=err.code)
            rejected.append({"name": getattr(item, "name", "unknown"), "error": err.code})
            continue
        doc, created = store_pdf(actor, name, content, template=template, source_format=source_format)
        if doc.batch_id is None:
            doc.batch = batch
            doc.save(update_fields=["batch"])
        enqueue_document_job(doc, actor, batch=batch)
        accepted.append((doc, created))

    batch.failed_files = len(rejected)
    batch.save(update_fields=["failed_files"])
    doc_ids = [doc.pk for doc, _ in accepted]

    if not doc_ids:
        batch.status = BatchUpload.Status.COMPLETED_WITH_ERRORS
        batch.completed_at = timezone.now()
        batch.save(update_fields=["status", "completed_at"])
        return batch, accepted, rejected

    run_sync = sync if sync is not None else (os.environ.get("DOCOPS_SYNC_BATCH") == "1")
    if run_sync:
        _run_batch_worker(batch.pk, doc_ids, actor.pk, manage_connections=False)
        batch.refresh_from_db()
    else:
        _BATCH_EXECUTOR.submit(_run_batch_worker, batch.pk, doc_ids, actor.pk)
    return batch, accepted, rejected
