"""Persistent DB-backed processing queue with fault isolation, retries, cancellation, and recovery.

Replaces fire-and-forget batch threads with durable ProcessingJob records so:
- Batches scale beyond 10 PDFs (up to 50 documents per batch).
- Individual document failures never abort other documents in the batch.
- Duplicate jobs are prevented via idempotency keys.
- Stale jobs orphaned by a process restart are safely recovered.
- OCR remains strictly isolated inside the bounded PDFium worker subprocess.
"""

from __future__ import annotations

import logging
import os
from datetime import timedelta
from typing import Any

from django.db import close_old_connections, transaction
from django.utils import timezone

from .models import BatchUpload, Document, ProcessingJob

logger = logging.getLogger(__name__)

TRANSIENT_ERROR_CODES = frozenset({
    "worker_timeout",
    "ocr_timeout",
    "worker_failed",
    "memory_limit",
})


def build_job_idempotency_key(owner_id: int, checksum: str, *, salt: str = "") -> str:
    base = f"docops:job:{owner_id}:{checksum}"
    return f"{base}:{salt}" if salt else base


@transaction.atomic
def enqueue_document_job(
    document: Document,
    actor,
    *,
    batch: BatchUpload | None = None,
    max_attempts: int = 3,
    allow_reprocess: bool = False,
) -> tuple[ProcessingJob, bool]:
    """Create a persistent ProcessingJob unless an active duplicate already exists."""
    key = build_job_idempotency_key(actor.pk, document.checksum)
    existing = (
        ProcessingJob.objects.select_for_update()
        .filter(
            owner=actor,
            idempotency_key=key,
            status__in=(ProcessingJob.Status.QUEUED, ProcessingJob.Status.RUNNING, ProcessingJob.Status.RETRYING),
        )
        .first()
    )
    if existing is not None:
        return existing, False

    if not allow_reprocess and document.status != Document.Status.UPLOADED:
        completed = ProcessingJob.objects.filter(
            owner=actor, document=document, status=ProcessingJob.Status.COMPLETED,
        ).first()
        if completed is not None:
            return completed, False

    job = ProcessingJob.objects.create(
        owner=actor,
        batch=batch,
        document=document,
        status=ProcessingJob.Status.QUEUED,
        max_attempts=max(1, min(int(max_attempts), 5)),
        idempotency_key=key,
    )
    return job, True


@transaction.atomic
def cancel_job(job: ProcessingJob, actor) -> ProcessingJob:
    locked = ProcessingJob.objects.select_for_update().get(pk=job.pk, owner=actor)
    if locked.status not in {ProcessingJob.Status.QUEUED, ProcessingJob.Status.RETRYING}:
        from .services import WorkflowError

        raise WorkflowError("invalid_document_state", 409)
    locked.status = ProcessingJob.Status.CANCELLED
    locked.finished_at = timezone.now()
    locked.save(update_fields=["status", "finished_at", "updated_at"])
    return locked


@transaction.atomic
def retry_job(job: ProcessingJob, actor) -> ProcessingJob:
    locked = ProcessingJob.objects.select_for_update().get(pk=job.pk, owner=actor)
    if locked.status not in {ProcessingJob.Status.FAILED, ProcessingJob.Status.CANCELLED}:
        from .services import WorkflowError

        raise WorkflowError("processing_already_complete", 409)
    locked.status = ProcessingJob.Status.QUEUED
    locked.error_code = ""
    locked.error_detail = ""
    if locked.attempts >= locked.max_attempts:
        locked.max_attempts = locked.attempts + 1
    locked.finished_at = None
    locked.save(update_fields=["status", "error_code", "error_detail", "max_attempts", "finished_at", "updated_at"])
    return locked


@transaction.atomic
def recover_stale_jobs(*, stale_after_seconds: int = 120) -> int:
    """Recover jobs stuck in RUNNING after an unexpected worker crash or server restart."""
    cutoff = timezone.now() - timedelta(seconds=stale_after_seconds)
    stale = list(
        ProcessingJob.objects.select_for_update().filter(
            status=ProcessingJob.Status.RUNNING,
            started_at__lt=cutoff,
        )
    )
    recovered = 0
    for job in stale:
        if job.attempts < job.max_attempts:
            job.status = ProcessingJob.Status.RETRYING
            job.error_code = "worker_restarted"
            job.error_detail = "Recovered after worker interruption; scheduled for retry."
        else:
            job.status = ProcessingJob.Status.FAILED
            job.error_code = "worker_restarted"
            job.error_detail = "Exhausted retry attempts after worker interruption."
            job.finished_at = timezone.now()
        job.worker_id = ""
        job.save(update_fields=["status", "error_code", "error_detail", "worker_id", "finished_at", "updated_at"])
        recovered += 1
    return recovered


def _sync_batch_progress(batch_id) -> None:
    if not batch_id:
        return
    try:
        batch = BatchUpload.objects.get(pk=batch_id)
    except BatchUpload.DoesNotExist:
        return
    jobs = list(ProcessingJob.objects.filter(batch_id=batch_id))
    if not jobs:
        return
    completed_jobs = sum(1 for j in jobs if j.status == ProcessingJob.Status.COMPLETED)
    failed_jobs = sum(1 for j in jobs if j.status in {ProcessingJob.Status.FAILED, ProcessingJob.Status.CANCELLED})
    in_flight = sum(1 for j in jobs if j.status in {
        ProcessingJob.Status.QUEUED, ProcessingJob.Status.RUNNING, ProcessingJob.Status.RETRYING,
    })
    rejected_count = max(0, batch.total_files - len(jobs))
    processed_count = completed_jobs + failed_jobs
    total_failed = rejected_count + failed_jobs

    if in_flight > 0:
        status = BatchUpload.Status.PROCESSING
        completed_at = None
    elif total_failed > 0:
        status = BatchUpload.Status.COMPLETED_WITH_ERRORS
        completed_at = timezone.now()
    else:
        status = BatchUpload.Status.COMPLETED
        completed_at = timezone.now()

    BatchUpload.objects.filter(pk=batch_id).update(
        processed_files=processed_count,
        failed_files=total_failed,
        status=status,
        completed_at=completed_at,
    )


def execute_job(job_id, *, worker_id: str | None = None) -> ProcessingJob | None:
    """Claim and run a single ProcessingJob with strict fault isolation."""
    from . import services

    worker_label = worker_id or f"pid-{os.getpid()}"
    with transaction.atomic():
        try:
            job = ProcessingJob.objects.select_for_update().select_related("document", "owner").get(pk=job_id)
        except ProcessingJob.DoesNotExist:
            return None
        if job.status not in {ProcessingJob.Status.QUEUED, ProcessingJob.Status.RETRYING}:
            return job
        job.status = ProcessingJob.Status.RUNNING
        job.attempts += 1
        job.worker_id = worker_label[:64]
        job.started_at = timezone.now()
        job.save(update_fields=["status", "attempts", "worker_id", "started_at", "updated_at"])

    doc = job.document
    actor = job.owner
    try:
        if doc.status == Document.Status.UPLOADED:
            doc = services.process(doc, actor)
        elif doc.status in {Document.Status.FAILED, Document.Status.REVIEW} and services.can_retry(doc, doc.runs.first()):
            doc = services.process(doc, actor, retry=True, revision=doc.revision)

        latest_run = doc.runs.first()
        err_code = (latest_run.error_code or latest_run.ocr_error) if latest_run else ""

        if doc.status == Document.Status.FAILED:
            if err_code in TRANSIENT_ERROR_CODES and job.attempts < job.max_attempts:
                job.status = ProcessingJob.Status.RETRYING
                job.error_code = err_code
                job.error_detail = f"Transient extraction error ({err_code}); attempt {job.attempts}/{job.max_attempts}."
            else:
                job.status = ProcessingJob.Status.FAILED
                job.error_code = err_code or "processing_failed"
                job.error_detail = f"Extraction failed ({job.error_code})."
                job.finished_at = timezone.now()
        else:
            job.status = ProcessingJob.Status.COMPLETED
            job.error_code = ""
            job.error_detail = ""
            job.finished_at = timezone.now()
    except Exception as exc:
        logger.exception("ProcessingJob %s encountered an unexpected error", job.pk)
        if job.attempts < job.max_attempts:
            job.status = ProcessingJob.Status.RETRYING
        else:
            job.status = ProcessingJob.Status.FAILED
            job.finished_at = timezone.now()
        job.error_code = "worker_exception"
        job.error_detail = str(exc)[:500]

    job.save(update_fields=["status", "error_code", "error_detail", "finished_at", "updated_at"])
    _sync_batch_progress(job.batch_id)
    return job


def drain_pending_jobs(
    *,
    owner=None,
    batch_id=None,
    limit: int = 50,
    manage_connections: bool = False,
) -> dict[str, Any]:
    """Process queued/retrying jobs up to limit, isolating each failure so batches never stall."""
    if manage_connections:
        close_old_connections()
    try:
        qs = ProcessingJob.objects.filter(
            status__in=(ProcessingJob.Status.QUEUED, ProcessingJob.Status.RETRYING),
        ).order_by("created_at", "id")
        if owner is not None:
            qs = qs.filter(owner=owner)
        if batch_id is not None:
            qs = qs.filter(batch_id=batch_id)
        job_ids = list(qs.values_list("pk", flat=True)[:limit])

        stats = {"processed": 0, "completed": 0, "retrying": 0, "failed": 0}
        for jid in job_ids:
            res = execute_job(jid)
            if res is None:
                continue
            stats["processed"] += 1
            if res.status == ProcessingJob.Status.COMPLETED:
                stats["completed"] += 1
            elif res.status == ProcessingJob.Status.RETRYING:
                stats["retrying"] += 1
            elif res.status == ProcessingJob.Status.FAILED:
                stats["failed"] += 1
        return stats
    finally:
        if manage_connections:
            close_old_connections()
