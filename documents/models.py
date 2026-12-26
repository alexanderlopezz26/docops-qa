import uuid

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class UserPreference(models.Model):
    class Language(models.TextChoices):
        ENGLISH = "en", _("English")
        SPANISH = "es", _("Español")

    class Theme(models.TextChoices):
        SYSTEM = "system", _("System")
        LIGHT = "light", _("Light")
        DARK = "dark", _("Dark")

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="docops_preferences")
    language = models.CharField(max_length=2, choices=Language, default=Language.ENGLISH)
    theme = models.CharField(max_length=6, choices=Theme, default=Theme.SYSTEM)
    updated_at = models.DateTimeField(auto_now=True)


class DocumentTemplate(models.Model):
    class OCRLanguages(models.TextChoices):
        ENGLISH = "eng", _("English")
        SPANISH = "spa", _("Español")
        BILINGUAL = "spa+eng", _("Spanish and English")

    class DateOrder(models.TextChoices):
        AUTO = "auto", _("Detect when unambiguous")
        DMY = "dmy", _("Day / month / year")
        MDY = "mdy", _("Month / day / year")
        YMD = "ymd", _("Year / month / day")

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="document_templates")
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=240, blank=True)
    ocr_languages = models.CharField(max_length=7, choices=OCRLanguages, default=OCRLanguages.BILINGUAL)
    date_order = models.CharField(max_length=4, choices=DateOrder, default=DateOrder.AUTO)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_default", "name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["owner", "name"], name="unique_owner_template_name"),
            models.UniqueConstraint(fields=["owner"], condition=models.Q(is_default=True), name="one_default_template_per_owner"),
        ]

    def __str__(self):
        return self.name


class TemplateField(models.Model):
    class DataType(models.TextChoices):
        ORDER_NUMBER = "order_number", _("Order number")
        SUPPLIER = "supplier", _("Supplier")
        DATE = "date", _("Date")
        CURRENCY = "currency", _("Currency")
        AMOUNT = "amount", _("Amount")
        TEXT = "text", _("Text")
        IDENTIFIER = "identifier", _("Identifier")
        NUMBER = "number", _("Number")

    template = models.ForeignKey(DocumentTemplate, on_delete=models.CASCADE, related_name="fields")
    key = models.SlugField(max_length=40)
    label = models.CharField(max_length=80)
    aliases = models.JSONField(default=list)
    data_type = models.CharField(max_length=20, choices=DataType, default=DataType.TEXT)
    required = models.BooleanField(default=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(fields=["template", "key"], name="unique_template_field_key"),
        ]

    def __str__(self):
        return f"{self.template.name}: {self.label}"


class BatchUpload(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", _("Queued")
        PROCESSING = "processing", _("Processing")
        COMPLETED = "completed", _("Completed")
        COMPLETED_WITH_ERRORS = "completed_with_errors", _("Completed with issues")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="batch_uploads")
    template = models.ForeignKey(DocumentTemplate, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    total_files = models.PositiveSmallIntegerField(default=0)
    processed_files = models.PositiveSmallIntegerField(default=0)
    failed_files = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=24, choices=Status, default=Status.QUEUED)

    class Meta:
        ordering = ["-created_at", "-id"]


class Document(models.Model):
    class Status(models.TextChoices):
        UPLOADED = "uploaded", _("Uploaded")
        READY = "ready", _("Ready for approval")
        REVIEW = "needs_review", _("Needs review")
        FAILED = "failed", _("Processing failed")
        APPROVED = "approved", _("Approved")

    class ReviewState(models.TextChoices):
        PERSONAL = "personal", _("Personal")
        PENDING = "pending", _("Awaiting independent review")
        RETURNED = "returned", _("Returned for correction")
        COMPLETED = "completed", _("Independently approved")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    template = models.ForeignKey(DocumentTemplate, null=True, blank=True, on_delete=models.SET_NULL, related_name="documents")
    batch = models.ForeignKey(BatchUpload, null=True, blank=True, on_delete=models.SET_NULL, related_name="documents")
    template_snapshot = models.JSONField(default=dict)
    source_name = models.CharField(max_length=200)
    checksum = models.CharField(max_length=64)
    status = models.CharField(max_length=20, choices=Status, default=Status.UPLOADED)
    created_at = models.DateTimeField(auto_now_add=True)
    page_count = models.PositiveSmallIntegerField(default=0)
    revision = models.PositiveIntegerField(default=0)
    values = models.JSONField(default=dict)
    line_items = models.JSONField(default=list, blank=True)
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
            models.Index(fields=["owner", "template", "created_at"], name="owner_template_created_idx"),
            models.Index(fields=["owner", "status", "-created_at"], name="owner_status_created_idx"),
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
    line_items = models.JSONField(default=list, blank=True)
    issues = models.JSONField(default=list)
    template_snapshot = models.JSONField(default=dict)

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
    line_items = models.JSONField(default=list, blank=True)
    template_snapshot = models.JSONField(default=dict)
