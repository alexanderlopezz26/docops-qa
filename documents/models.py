from decimal import Decimal
import uuid

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class DocumentType(models.TextChoices):
    PURCHASE_ORDER = "purchase_order", _("Purchase order")
    SUPPLIER_INVOICE = "supplier_invoice", _("Supplier invoice")
    GOODS_RECEIPT = "goods_receipt", _("Goods receipt")
    CREDIT_NOTE = "credit_note", _("Credit note")
    DELIVERY_NOTE = "delivery_note", _("Delivery note")
    CFDI_XML = "cfdi_xml", _("CFDI 4.0 XML")
    ACCOUNT_STATEMENT = "account_statement", _("Account statement")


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
    document_type = models.CharField(max_length=24, choices=DocumentType, default=DocumentType.PURCHASE_ORDER)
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
    DocumentType = DocumentType

    class SourceFormat(models.TextChoices):
        PDF = "pdf", "PDF"
        XML = "xml", "XML"

    class ReconciliationStatus(models.TextChoices):
        UNMATCHED = "unmatched", _("Unmatched")
        MATCHED_2WAY = "matched_2way", _("Matched (2-way)")
        MATCHED_3WAY = "matched_3way", _("Matched (3-way)")
        PARTIAL = "partial", _("Partial match")
        DISCREPANCY = "discrepancy", _("Discrepancy")
        DUPLICATE = "duplicate", _("Duplicate")

    class RiskDecision(models.TextChoices):
        PENDING = "pending", _("Pending evaluation")
        AUTO_APPROVED = "auto_approved", _("Auto-approved")
        HUMAN_REVIEW = "human_review", _("Human review required")
        REJECTED = "rejected", _("Rejected by policy")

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
    vendor = models.ForeignKey("Vendor", null=True, blank=True, on_delete=models.SET_NULL, related_name="documents")
    document_type = models.CharField(max_length=24, choices=DocumentType, default=DocumentType.PURCHASE_ORDER)
    source_format = models.CharField(max_length=8, choices=SourceFormat, default=SourceFormat.PDF)
    reconciliation_status = models.CharField(
        max_length=16, choices=ReconciliationStatus, default=ReconciliationStatus.UNMATCHED,
    )
    risk_decision = models.CharField(
        max_length=16, choices=RiskDecision, default=RiskDecision.PENDING,
    )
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
    confidence_summary = models.JSONField(default=dict, blank=True)
    fiscal_validation = models.JSONField(default=dict, blank=True)
    related_po_numbers = models.JSONField(default=list, blank=True)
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


class Vendor(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="vendors")
    name = models.CharField(max_length=160)
    normalized_name = models.CharField(max_length=160, db_index=True)
    tax_id = models.CharField(max_length=40, blank=True, db_index=True)
    vendor_code = models.CharField(max_length=60, blank=True)
    default_currency = models.CharField(max_length=3, default="USD")
    aliases = models.JSONField(default=list, blank=True)
    sku_mappings = models.JSONField(default=dict, blank=True)
    tolerance_overrides = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["owner", "normalized_name"], name="unique_owner_vendor_norm"),
        ]

    def __str__(self):
        return self.name


class TolerancePolicy(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="tolerance_policies")
    name = models.CharField(max_length=120)
    vendor = models.ForeignKey(Vendor, null=True, blank=True, on_delete=models.CASCADE, related_name="tolerance_policies")
    document_type = models.CharField(max_length=24, choices=DocumentType, blank=True)
    field_key = models.CharField(max_length=40, blank=True)
    price_tolerance_pct = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("2.00"))
    price_tolerance_abs = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("1.00"))
    qty_tolerance_pct = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0.00"))
    qty_tolerance_abs = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    amount_tolerance_abs = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.02"))
    min_confidence_auto = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal("0.92"))
    min_confidence_review = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal("0.70"))
    critical_fields = models.JSONField(default=list, blank=True)
    allow_auto_approve = models.BooleanField(default=False)
    require_segregation_above = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("1000.00"))
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_active", "name", "id"]

    def __str__(self):
        return self.name


class ReconciliationCase(models.Model):
    class MatchType(models.TextChoices):
        TWO_WAY = "2_way", _("2-way (PO + Invoice)")
        THREE_WAY = "3_way", _("3-way (PO + Receipt + Invoice)")

    class Status(models.TextChoices):
        MATCHED = "matched", _("Matched")
        PARTIAL = "partial", _("Partial match")
        DISCREPANCY = "discrepancy", _("Discrepancy")
        DUPLICATE = "duplicate", _("Duplicate detected")
        INCOMPLETE = "incomplete", _("Incomplete")
        APPROVED = "approved", _("Approved")
        REJECTED = "rejected", _("Rejected")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reconciliation_cases")
    vendor = models.ForeignKey(Vendor, null=True, blank=True, on_delete=models.SET_NULL, related_name="reconciliation_cases")
    match_type = models.CharField(max_length=10, choices=MatchType, default=MatchType.TWO_WAY)
    status = models.CharField(max_length=16, choices=Status, default=Status.INCOMPLETE)
    purchase_orders = models.ManyToManyField(Document, related_name="po_cases", blank=True)
    receipts = models.ManyToManyField(Document, related_name="receipt_cases", blank=True)
    invoices = models.ManyToManyField(Document, related_name="invoice_cases", blank=True)
    confidence_score = models.FloatField(default=0.0)
    summary = models.JSONField(default=dict, blank=True)
    evidence = models.JSONField(default=dict, blank=True)
    revision = models.PositiveIntegerField(default=1)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="approved_cases",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["owner", "status", "-created_at"], name="recon_owner_status_idx"),
        ]


class ReconciliationDiscrepancy(models.Model):
    class Severity(models.TextChoices):
        CRITICAL = "critical", _("Critical")
        HIGH = "high", _("High")
        MEDIUM = "medium", _("Medium")
        LOW = "low", _("Low")

    case = models.ForeignKey(ReconciliationCase, on_delete=models.CASCADE, related_name="discrepancies")
    code = models.CharField(max_length=40)
    severity = models.CharField(max_length=10, choices=Severity, default=Severity.HIGH)
    field_key = models.CharField(max_length=60, blank=True)
    expected_value = models.CharField(max_length=200, blank=True)
    actual_value = models.CharField(max_length=200, blank=True)
    variance = models.CharField(max_length=60, blank=True)
    explanation = models.TextField()
    evidence = models.JSONField(default=dict, blank=True)
    resolved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["resolved", "id"]


class ExceptionTicket(models.Model):
    class Category(models.TextChoices):
        EXTRACTION = "extraction", _("Extraction")
        RECONCILIATION = "reconciliation", _("Reconciliation")
        FISCAL = "fiscal", _("Fiscal validation")
        DUPLICATE = "duplicate", _("Duplicate")
        POLICY = "policy", _("Business policy")

    class Priority(models.TextChoices):
        CRITICAL = "critical", _("Critical")
        HIGH = "high", _("High")
        MEDIUM = "medium", _("Medium")
        LOW = "low", _("Low")

    class Status(models.TextChoices):
        OPEN = "open", _("Open")
        IN_REVIEW = "in_review", _("In review")
        ESCALATED = "escalated", _("Escalated")
        APPROVED = "approved", _("Approved")
        REJECTED = "rejected", _("Rejected")
        RESOLVED = "resolved", _("Resolved")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="owned_exceptions")
    document = models.ForeignKey(Document, null=True, blank=True, on_delete=models.CASCADE, related_name="exceptions")
    reconciliation_case = models.ForeignKey(
        ReconciliationCase, null=True, blank=True, on_delete=models.CASCADE, related_name="exceptions",
    )
    category = models.CharField(max_length=20, choices=Category, default=Category.RECONCILIATION)
    priority = models.CharField(max_length=10, choices=Priority, default=Priority.HIGH)
    status = models.CharField(max_length=16, choices=Status, default=Status.OPEN)
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="prepared_exceptions",
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="assigned_exceptions",
    )
    escalated_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="escalated_exceptions",
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="decided_exceptions",
    )
    requires_segregation = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=1)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    evidence = models.JSONField(default=dict, blank=True)
    resolution_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["owner", "status", "priority"], name="exc_owner_status_prio_idx"),
            models.Index(fields=["assigned_to", "status"], name="exc_assigned_status_idx"),
        ]


class ExceptionComment(models.Model):
    ticket = models.ForeignKey(ExceptionTicket, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    body = models.TextField()
    event_type = models.CharField(max_length=24, default="comment")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class FieldCalibrationMetric(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="calibration_metrics")
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="calibration_metrics")
    vendor = models.ForeignKey(Vendor, null=True, blank=True, on_delete=models.SET_NULL, related_name="calibration_metrics")
    document_type = models.CharField(max_length=24, choices=DocumentType, default=DocumentType.PURCHASE_ORDER)
    field_key = models.CharField(max_length=40)
    predicted_confidence = models.FloatField()
    raw_ocr_confidence = models.FloatField(null=True, blank=True)
    was_correct = models.BooleanField()
    was_auto_accepted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["owner", "document_type", "field_key"], name="cal_owner_type_field_idx"),
        ]


class ProcessingJob(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", _("Queued")
        RUNNING = "running", _("Running")
        RETRYING = "retrying", _("Retrying")
        COMPLETED = "completed", _("Completed")
        FAILED = "failed", _("Failed")
        CANCELLED = "cancelled", _("Cancelled")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="processing_jobs")
    batch = models.ForeignKey(BatchUpload, null=True, blank=True, on_delete=models.SET_NULL, related_name="jobs")
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="jobs")
    status = models.CharField(max_length=16, choices=Status, default=Status.QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=3)
    idempotency_key = models.CharField(max_length=128, db_index=True)
    error_code = models.CharField(max_length=48, blank=True)
    error_detail = models.TextField(blank=True)
    worker_id = models.CharField(max_length=64, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["owner", "status", "created_at"], name="job_owner_status_idx"),
        ]


class IntegrationConnection(models.Model):
    class AdapterType(models.TextChoices):
        REST_API = "rest_api", _("REST API")
        WEBHOOK = "webhook", _("Webhook (HMAC)")
        CSV_EXCEL = "csv_excel", _("CSV / Excel (.xlsx)")
        ERPNEXT = "erpnext", _("ERPNext")
        ODOO = "odoo", _("Odoo")

    class AuthType(models.TextChoices):
        NONE = "none", _("No auth")
        BEARER = "bearer", _("Bearer token")
        BASIC = "basic", _("HTTP Basic")
        API_KEY = "api_key", _("API key header")
        HMAC_WEBHOOK = "hmac_webhook", _("HMAC-SHA256 signature")
        ERPNEXT_TOKEN = "erpnext_token", _("ERPNext API key/secret")
        ODOO_JSONRPC = "odoo_jsonrpc", _("Odoo JSON-RPC credentials")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="integrations")
    name = models.CharField(max_length=120)
    adapter_type = models.CharField(max_length=20, choices=AdapterType, default=AdapterType.REST_API)
    endpoint_url = models.CharField(max_length=500, blank=True)
    auth_type = models.CharField(max_length=20, choices=AuthType, default=AuthType.NONE)
    auth_config = models.JSONField(default=dict, blank=True)
    field_mapping = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    last_tested_at = models.DateTimeField(null=True, blank=True)
    last_test_ok = models.BooleanField(null=True, blank=True)
    last_test_message = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["owner", "name"], name="unique_owner_integration_name"),
        ]

    def __str__(self):
        return self.name


class IntegrationSyncLog(models.Model):
    class Status(models.TextChoices):
        DRY_RUN = "dry_run", _("Dry-run preview")
        SUCCESS = "success", _("Synced")
        FAILED = "failed", _("Failed")
        RETRYING = "retrying", _("Retrying")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    connection = models.ForeignKey(IntegrationConnection, on_delete=models.CASCADE, related_name="sync_logs")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sync_logs")
    document = models.ForeignKey(Document, null=True, blank=True, on_delete=models.SET_NULL, related_name="sync_logs")
    reconciliation_case = models.ForeignKey(
        ReconciliationCase, null=True, blank=True, on_delete=models.SET_NULL, related_name="sync_logs",
    )
    idempotency_key = models.CharField(max_length=128, db_index=True)
    status = models.CharField(max_length=16, choices=Status, default=Status.DRY_RUN)
    attempt_count = models.PositiveSmallIntegerField(default=1)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    request_payload = models.JSONField(default=dict, blank=True)
    response_excerpt = models.TextField(blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["connection", "idempotency_key", "status"], name="sync_conn_idem_idx"),
        ]


class OrganizationSetup(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="organization_setup")
    company_name = models.CharField(max_length=160, default="Acme Procurement")
    base_currency = models.CharField(max_length=3, default="USD")
    jurisdiction = models.CharField(max_length=8, default="MX")
    wizard_step = models.PositiveSmallIntegerField(default=1)
    wizard_completed = models.BooleanField(default=False)
    demo_dataset_loaded = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)
