import uuid

from django.conf import settings
from django.db import models


class Document(models.Model):
    class Status(models.TextChoices):
        UPLOADED = "uploaded", "Uploaded"
        READY = "ready", "Ready for approval"
        REVIEW = "needs_review", "Needs review"
        FAILED = "failed", "Processing failed"
        APPROVED = "approved", "Approved"

    class ReviewState(models.TextChoices):
        PERSONAL = "personal", "Personal"
        PENDING = "pending", "Awaiting independent review"
        RETURNED = "returned", "Returned for correction"
        COMPLETED = "completed", "Independently approved"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    source_name = models.CharField(max_length=200)
    checksum = models.CharField(max_length=64)
    status = models.CharField(max_length=20, choices=Status, default=Status.UPLOADED)
    created_at = models.DateTimeField(auto_now_add=True)
    page_count = models.PositiveSmallIntegerField(default=0)
    revision = models.PositiveIntegerField(default=0)
    values = models.JSONField(default=dict)
    issues = models.JSONField(default=list)
    review_state = models.CharField(max_length=12, choices=ReviewState, default=ReviewState.PERSONAL)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.PROTECT, related_name="assigned_reviews",
    )
    review_assigned_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["reviewer", "review_state", "review_assigned_at"], name="reviewer_queue_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["owner", "checksum"], name="unique_owner_pdf"),
            models.CheckConstraint(
                condition=(
                    models.Q(review_state="personal", reviewer__isnull=True, review_assigned_at__isnull=True)
                    | (
                        models.Q(reviewer__isnull=False, review_assigned_at__isnull=False)
                        & ~models.Q(reviewer=models.F("owner"))
                        & (
                            models.Q(review_state="pending", status="ready")
                            | models.Q(review_state="returned", status__in=["ready", "needs_review"])
                            | models.Q(review_state="completed", status="approved")
                        )
                    )
                ),
                name="valid_document_review",
            ),
        ]


class SourcePDF(models.Model):
    document = models.OneToOneField(Document, on_delete=models.CASCADE, related_name="source")
    content = models.BinaryField()


class RejectedUpload(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    at = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=32)


class ExtractionRun(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="runs")
    created_at = models.DateTimeField(auto_now_add=True)
    version = models.CharField(max_length=20)
    method = models.CharField(max_length=20)
    duration_ms = models.PositiveIntegerField()
    error_code = models.CharField(max_length=32, blank=True)
    ocr_error = models.CharField(max_length=32, blank=True)
    evidence = models.JSONField(default=dict)
    values = models.JSONField(default=dict)
    issues = models.JSONField(default=list)

    class Meta:
        ordering = ["-id"]


class AuditEvent(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    at = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=24)
    details = models.JSONField(default=dict)

    class Meta:
        ordering = ["id"]


class ApprovedRecord(models.Model):
    document = models.OneToOneField(Document, on_delete=models.PROTECT, related_name="record")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    at = models.DateTimeField(auto_now_add=True)
    values = models.JSONField()
