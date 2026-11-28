import hashlib
import re

from django.db import transaction

from .domain import EXTRACTOR_VERSION, FIELDS, PDF_LIMIT, normalize, validate
from .extraction import extract
from .models import ApprovedRecord, AuditEvent, Document, ExtractionRun, RejectedUpload, SourcePDF

Status = Document.Status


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


def upload(actor, pdf):
    if pdf is None or not pdf.name.lower().endswith(".pdf"):
        reject_upload(actor, "pdf_extension_required")
    if pdf.content_type not in {"application/pdf", "application/octet-stream"}:
        reject_upload(actor, "pdf_media_type_required")
    if not 0 < pdf.size <= PDF_LIMIT:
        reject_upload(actor, "file_size_limit", 413)
    content = pdf.read(PDF_LIMIT + 1)
    if len(content) > PDF_LIMIT:
        reject_upload(actor, "file_size_limit", 413)
    if not re.match(rb"%PDF-[12]\.[0-9](?:\r|\n)", content[:12]):
        reject_upload(actor, "pdf_signature_required")
    name = pdf.name.replace("\\", "/").split("/")[-1]
    name = "".join(character for character in name if character.isprintable())[:200] or "upload.pdf"
    return store_pdf(actor, name, content)


@transaction.atomic
def store_pdf(actor, name, content):
    document, created = Document.objects.get_or_create(
        owner=actor, checksum=hashlib.sha256(content).hexdigest(),
        defaults={"source_name": name},
    )
    if created:
        SourcePDF.objects.create(document=document, content=content)
        event(document, actor, "uploaded")
    else:
        event(document, actor, "duplicate_upload")
    return document, created


def locked(document):
    return Document.objects.select_for_update().get(pk=document.pk, owner=document.owner_id)


def can_retry(document, run):
    if run is None or not (run.error_code or run.ocr_error):
        return False
    if document.status not in {Status.FAILED, Status.REVIEW}:
        return False
    last_edit = document.events.filter(action__in=("extracted", "corrected")).last()
    return last_edit is not None and last_edit.action == "extracted"


@transaction.atomic
def process(document, actor, *, retry=False, revision=None):
    document = locked(document)
    if retry:
        check_revision(document, revision)
        if not can_retry(document, document.runs.first()):
            raise WorkflowError("processing_already_complete", 409)
    elif document.status != Status.UPLOADED:
        return document

    result = extract(bytes(document.source.content))
    error = result.get("error", "")
    values = result.get("values", {})
    issues = result.get("issues", [])
    if error:
        issues = [{"field": "", "code": error}]
    document.page_count = result.get("page_count", 0)
    document.values = values
    document.issues = issues
    document.status = Status.FAILED if error else (Status.REVIEW if issues else Status.READY)
    document.revision += 1
    document.save(update_fields=["page_count", "values", "issues", "status", "revision"])
    run = ExtractionRun.objects.create(
        document=document, version=EXTRACTOR_VERSION, method=result.get("method", ""),
        duration_ms=result["duration_ms"], error_code=error, ocr_error=result.get("ocr_error", ""),
        evidence=result.get("evidence", {}), values=values, issues=issues,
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


@transaction.atomic
def correct(document, actor, revision, corrections, reason):
    document = locked(document)
    check_review(document, revision)
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 400:
        raise WorkflowError("review_reason_required")
    if not isinstance(corrections, dict) or not corrections or corrections.keys() - FIELDS.keys():
        raise WorkflowError("invalid_fields")
    values = document.values.copy()
    changes = {}
    for field, raw in corrections.items():
        if not isinstance(raw, str) or len(raw) > 200:
            raise WorkflowError("invalid_field_value")
        value = normalize(field, raw)
        if value is None:
            raise WorkflowError("invalid_field_value", issues=[{"field": field, "code": "invalid"}])
        values[field] = value
        changes[field] = {"from": document.values.get(field), "to": value}

    issues = validate(values)
    issues.extend(
        entry for entry in document.issues
        if entry["code"] in {"low_ocr_confidence", "ambiguous", "invalid"}
        and entry["field"] not in changes
    )
    unresolved = {entry["field"] for entry in issues if entry["code"] in {"ambiguous", "invalid"}}
    issues = [entry for entry in issues if entry["code"] != "missing" or entry["field"] not in unresolved]
    document.values = values
    document.issues = issues
    document.status = Status.REVIEW if issues else Status.READY
    document.revision += 1
    document.save(update_fields=["values", "issues", "status", "revision"])
    event(document, actor, "corrected", changes=changes, reason=reason.strip())
    return document


@transaction.atomic
def approve(document, actor, revision):
    document = locked(document)
    check_review(document, revision)
    issues = document.issues or validate(document.values)
    if issues:
        raise WorkflowError("unresolved_review_issues", 409, issues)
    ApprovedRecord.objects.create(document=document, actor=actor, values=document.values)
    document.status = Status.APPROVED
    document.revision += 1
    document.save(update_fields=["status", "revision"])
    event(document, actor, "approved")
    return document
