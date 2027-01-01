import csv
import io
import json
import logging
import os
import tempfile
import threading
from collections import deque
from functools import wraps
from pathlib import Path
from time import monotonic
from uuid import UUID

from django.conf import settings
from django.contrib.auth import get_user_model, login as auth_login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import connection, transaction
from django.db.models import CharField, Count, Q
from django.db.models.functions import Cast
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render, reverse
from django.utils import translation
from django.utils.translation import gettext_lazy as _
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import services
from .domain import FIELDS, schema_fields
from .extraction import run_worker
from .models import ApprovedRecord, BatchUpload, Document, DocumentTemplate, UserPreference
from .reviewers import is_reviewer
from .template_services import ensure_default_template, owned_template

Status = Document.Status
ReviewState = Document.ReviewState
OWNER_QUEUE_STATES = {
    "all": (_("All statuses"), Q()),
    ReviewState.RETURNED: (ReviewState.RETURNED.label, Q(review_state=ReviewState.RETURNED)),
    Status.REVIEW: (Status.REVIEW.label, Q(status=Status.REVIEW, review_state=ReviewState.PERSONAL)),
    Status.FAILED: (Status.FAILED.label, Q(status=Status.FAILED)),
    Status.UPLOADED: (_("Awaiting extraction"), Q(status=Status.UPLOADED)),
    Status.READY: (Status.READY.label, Q(status=Status.READY, review_state=ReviewState.PERSONAL)),
    ReviewState.PENDING: (ReviewState.PENDING.label, Q(review_state=ReviewState.PENDING)),
    Status.APPROVED: (Status.APPROVED.label, Q(status=Status.APPROVED)),
}
EXPORT_PAGE_SIZE = 20
EXPORT_ERRORS = {
    "invalid_export_selection": _("Select 1 to 20 distinct orders from this page."),
    "export_selection_unavailable": _("At least one selection is unavailable. Select approved orders from this page."),
}
ISSUE_TEXT = {
    "missing": _("Required value is missing"),
    "ambiguous": _("Conflicting values were found"),
    "invalid": _("Value does not match a supported format"),
    "ambiguous_date": _("Date could mean either day/month/year or month/day/year. Set the template format or correct it manually."),
    "inconsistent_total": _("Total differs from subtotal plus tax by more than one cent"),
    "inconsistent_line_item": _("One or more line items do not match quantity × unit price minus discount"),
    "inconsistent_subtotal_lines": _("Sum of extracted line items differs from the document subtotal"),
    "duplicate_order_number": _("Another document already uses this order number and supplier. Verify before approving"),
    "low_ocr_confidence": _("Tesseract reported low confidence. Verify against the source"),
    "confirm_stacked_value": _("OCR linked separate lines. Check the source and save the confirmed field"),
    "invalid_pdf": _("PDF could not be opened"),
    "encrypted_pdf": _("Encrypted PDF"),
    "page_limit": _("PDF must have between 1 and 8 pages"),
    "dimension_limit": _("PDF page dimensions exceed the supported limit"),
    "text_limit": _("Extracted text exceeds the supported limit"),
    "worker_timeout": _("PDF processing exceeded its time limit"),
    "worker_failed": _("PDF processing stopped early"),
    "worker_limits_unavailable": _("Worker resource limits could not be applied"),
    "memory_limit": _("PDF processing exceeded its memory limit"),
    "ocr_unavailable": _("OCR engine is unavailable"),
    "ocr_timeout": _("OCR exceeded its time limit"),
    "ocr_failed": _("OCR reported an error"),
    "ocr_language_unsupported": _("The selected OCR languages are not supported."),
    "ocr_language_missing": _("Install the language data selected in this template."),
    "xml_malformed": _("XML file could not be parsed"),
    "xml_xxe_rejected": _("XML DOCTYPE/ENTITY declarations are rejected for security"),
    "not_cfdi_comprobante": _("XML root is not a SAT CFDI 4.0 Comprobante"),
    "cfdi_version_unsupported": _("Only CFDI version 4.0 is supported"),
}
ERROR_TEXT = {
    "pdf_extension_required": _("Choose a file with the .pdf or .xml extension."),
    "pdf_media_type_required": _("Choose a PDF or XML upload."),
    "pdf_signature_required": _("The file does not have a valid PDF or XML header."),
    "file_size_limit": _("Choose a file within the allowed size limit (up to 8 MiB PDF / 4 MiB XML)."),
    "review_reason_required": _("Enter a review note between 3 and 400 characters."),
    "invalid_fields": _("Select at least one field to save."),
    "invalid_field_value": _("Check the format of the selected values."),
    "stale_revision": _("Someone saved a newer revision. Review the latest values before saving."),
    "invalid_document_state": _("This document cannot be edited or approved in its current state."),
    "unresolved_review_issues": _("Resolve the listed issues before approving."),
    "processing_already_complete": _("A processing retry is unavailable for this revision."),
    "invalid_reviewer": _("Enter the username of another active operator with the reviewer role."),
    "reviewer_already_assigned": _("This reviewer already has the order."),
    "review_is_pending": _("The assigned reviewer must return the order before you can edit it."),
    "independent_review_required": _("The assigned reviewer must approve this order."),
    "not_found": _("This review action is unavailable."),
    "invalid_template": _("Choose an active template that belongs to your account."),
    "invalid_batch_size": _("Select between 1 and 50 PDF or XML files for a batch upload."),
    "alias_conflict": _("That label is already assigned to another field in this template."),
    "alias_limit_reached": _("This field already has the maximum number of alternate labels (20)."),
}

logger = logging.getLogger(__name__)


@never_cache
@require_GET
def healthz(request):
    """Lightweight liveness/readiness endpoint for local launcher and reverse proxies."""
    db_ok = False
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            db_ok = cursor.fetchone() == (1,)
    except Exception:
        logger.warning("DocOps /healthz database check failed.")
    return JsonResponse(
        {"status": "ok" if db_ok else "degraded", "database": db_ok},
        status=200 if db_ok else 503,
    )


@never_cache
@login_required
@require_GET
def database_status(request):
    import os
    import shutil
    from time import monotonic

    db_settings = connection.settings_dict
    started = monotonic()
    db_version = ""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            connected = cursor.fetchone() == (1,)
            if connected and "postgresql" in db_settings.get("ENGINE", ""):
                cursor.execute("SHOW server_version")
                row = cursor.fetchone()
                if row and row[0]:
                    db_version = str(row[0]).split()[0]
    except Exception:
        # Never expose database exception details or connection credentials in the UI.
        logger.warning("DocOps database health check failed.")
        connected = False
    latency_ms = round((monotonic() - started) * 1000)
    shared_server = settings.DOCOPS_DEPLOYMENT_MODE == "server"
    tesseract_path = os.environ.get("DOCOPS_TESSERACT") or shutil.which("tesseract") or ""
    remote_host = os.environ.get("DOCOPS_REMOTE_HOST", "").strip()
    remote_enabled = os.environ.get("DOCOPS_REMOTE_ENABLED") == "1" and bool(remote_host)
    active_profile = os.environ.get("DOCOPS_ACTIVE_DB_PROFILE", "").strip()
    return render(request, "documents/database_status.html", {
        "connected": connected,
        "latency_ms": latency_ms,
        "shared_server": shared_server,
        "database_name": _("Managed by server administrator") if shared_server else db_settings.get("NAME", ""),
        "database_host": _("Private server connection") if shared_server else db_settings.get("HOST") or "localhost",
        "database_port": _("Hidden") if shared_server else db_settings.get("PORT") or "",
        "database_engine": "PostgreSQL" if "postgresql" in db_settings.get("ENGINE", "") else "Database",
        "database_version": "" if shared_server else db_version,
        "active_profile": "" if shared_server else active_profile,
        "ocr_available": bool(tesseract_path),
        "remote_enabled": remote_enabled,
        "remote_host": remote_host if (remote_enabled and not shared_server) else "",
    })


_LOGIN_LOCK = threading.Lock()
_LOGIN_ATTEMPTS: dict[str, deque] = {}
_LOGIN_MAX_ATTEMPTS = 10
_LOGIN_WINDOW_SECONDS = 300.0


def _login_throttle_key(request) -> str:
    ip = (request.META.get("REMOTE_ADDR") or "unknown").strip()[:64]
    username = (request.POST.get("username") or "").strip().lower()[:64]
    return f"{ip}:{username}"


def _login_is_rate_limited(key: str) -> bool:
    now = monotonic()
    with _LOGIN_LOCK:
        bucket = _LOGIN_ATTEMPTS.get(key)
        if not bucket:
            return False
        while bucket and now - bucket[0] > _LOGIN_WINDOW_SECONDS:
            bucket.popleft()
        if not bucket:
            _LOGIN_ATTEMPTS.pop(key, None)
            return False
        return len(bucket) >= _LOGIN_MAX_ATTEMPTS


def _record_login_failure(key: str) -> None:
    now = monotonic()
    with _LOGIN_LOCK:
        if len(_LOGIN_ATTEMPTS) >= 1024:
            stale = [k for k, v in _LOGIN_ATTEMPTS.items() if not v or now - v[-1] > _LOGIN_WINDOW_SECONDS]
            for k in stale:
                _LOGIN_ATTEMPTS.pop(k, None)
            while len(_LOGIN_ATTEMPTS) >= 1024:
                _LOGIN_ATTEMPTS.pop(next(iter(_LOGIN_ATTEMPTS)))
        bucket = _LOGIN_ATTEMPTS.setdefault(key, deque())
        while bucket and now - bucket[0] > _LOGIN_WINDOW_SECONDS:
            bucket.popleft()
        bucket.append(now)


def _clear_login_failures(key: str) -> None:
    with _LOGIN_LOCK:
        _LOGIN_ATTEMPTS.pop(key, None)


def _ensure_demo_operator():
    user_model = get_user_model()
    user, created = user_model.objects.get_or_create(
        username="demo_operator",
        defaults={"is_active": True, "is_staff": False, "is_superuser": False},
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=["password"])
    ensure_default_template(user)
    return user


@never_cache
@require_POST
def demo_sign_in(request):
    if not getattr(settings, "DOCOPS_DEMO_MODE", False):
        return HttpResponse(_("Demo access is disabled."), status=403)
    user = _ensure_demo_operator()
    auth_login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    language = request.session.get("docops_language", "en")
    theme = request.session.get("docops_theme", "system")
    UserPreference.objects.get_or_create(user=user, defaults={"language": language, "theme": theme})
    return redirect("queue")


@never_cache
def sign_in(request):
    demo_mode = bool(getattr(settings, "DOCOPS_DEMO_MODE", False))
    if not get_user_model().objects.exists():
        if demo_mode:
            _ensure_demo_operator()
        elif settings.DOCOPS_DEPLOYMENT_MODE == "server":
            return render(request, "registration/registration_disabled.html", status=503)
        else:
            return redirect("register")
    throttle_key = _login_throttle_key(request) if request.method == "POST" else ""
    if throttle_key and _login_is_rate_limited(throttle_key):
        return HttpResponse(_("Too many failed login attempts. Wait 5 minutes and try again."), status=429)
    response = LoginView.as_view(
        template_name="registration/login.html",
        extra_context={"demo_mode": demo_mode},
    )(request)
    if request.user.is_authenticated:
        if throttle_key:
            _clear_login_failures(throttle_key)
        preference, _created = UserPreference.objects.get_or_create(
            user=request.user,
            defaults={
                "language": request.session.get("docops_language", "en"),
                "theme": request.session.get("docops_theme", "system"),
            },
        )
        request.session["docops_language"] = preference.language
        request.session["docops_theme"] = preference.theme
        translation.activate(preference.language)
        request.LANGUAGE_CODE = preference.language
        request.DOCOPS_THEME = preference.theme
    elif throttle_key and request.method == "POST":
        _record_login_failure(throttle_key)
    return response


@never_cache
@require_http_methods(["GET", "POST"])
def register(request):
    if settings.DOCOPS_DEPLOYMENT_MODE == "server":
        return render(request, "registration/registration_disabled.html", status=403)
    if request.user.is_authenticated:
        return redirect("queue")

    form = UserCreationForm(request.POST or None)
    form.fields["username"].widget.attrs.update({
        "autocomplete": "username",
        "autocapitalize": "none",
        "spellcheck": "false",
    })
    form.fields["password1"].widget.attrs["autocomplete"] = "new-password"
    form.fields["password2"].widget.attrs["autocomplete"] = "new-password"

    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                user = form.save()
                language = request.session.get("docops_language", "en")
                theme = request.session.get("docops_theme", "system")
                UserPreference.objects.get_or_create(
                    user=user, defaults={"language": language, "theme": theme},
                )
                if request.POST.get("load_demo") == "1":
                    from .demo import seed_demo

                    seed_demo(user)
        except Exception:
            logger.exception("DocOps account registration failed.")
            form.add_error(
                None,
                _("The account could not be created. If you selected demo data, try again without it."),
            )
        else:
            auth_login(request, user)
            request.session["docops_language"] = language
            request.session["docops_theme"] = theme
            translation.activate(language)
            request.LANGUAGE_CODE = language
            request.DOCOPS_THEME = theme
            return redirect("queue")

    return render(request, "registration/register.html", {"form": form})


def _sync_local_ui_preferences(*, language=None, theme=None):
    """Mirror local UI language/theme to data_dir/config/ui-preferences.json for the tray launcher."""
    data_dir = os.environ.get("DOCOPS_DATA_DIR", "").strip()
    if not data_dir:
        return
    try:
        cfg_dir = Path(data_dir) / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        pref_path = cfg_dir / "ui-preferences.json"
        current = {}
        if pref_path.is_file():
            try:
                current = json.loads(pref_path.read_text(encoding="utf-8"))
                if not isinstance(current, dict):
                    current = {}
            except (OSError, json.JSONDecodeError):
                current = {}
        if language in {"en", "es"}:
            current["language"] = language
        if theme in {"system", "light", "dark"}:
            current["theme"] = theme
        fd, tmp_name = tempfile.mkstemp(prefix=".ui-prefs-", suffix=".tmp", dir=str(cfg_dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(current, handle, ensure_ascii=False, indent=2)
            os.replace(tmp_name, pref_path)
        except OSError:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except OSError:
        pass


@never_cache
@require_POST
def set_language(request):
    language = request.POST.get("language", "")
    if language not in {"en", "es"}:
        return HttpResponse(_("Unsupported language."), status=400)
    if request.user.is_authenticated:
        UserPreference.objects.update_or_create(user=request.user, defaults={"language": language})
    request.session["docops_language"] = language
    request.session.modified = True
    translation.activate(language)
    request.LANGUAGE_CODE = language
    _sync_local_ui_preferences(language=language)
    target = request.POST.get("next") or request.META.get("HTTP_REFERER", "")
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        target = reverse("queue") if request.user.is_authenticated else reverse("login")
    return redirect(target)


@never_cache
@require_POST
def set_theme(request):
    theme = request.POST.get("theme", "")
    if theme not in {"system", "light", "dark"}:
        return HttpResponse(_("Unsupported theme."), status=400)
    if request.user.is_authenticated:
        UserPreference.objects.update_or_create(user=request.user, defaults={"theme": theme})
    request.session["docops_theme"] = theme
    request.session.modified = True
    request.DOCOPS_THEME = theme
    _sync_local_ui_preferences(theme=theme)
    target = request.POST.get("next") or request.META.get("HTTP_REFERER", "")
    if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        target = reverse("queue") if request.user.is_authenticated else reverse("login")
    return redirect(target)


def owned(request, pk):
    return get_object_or_404(Document.objects.select_related("reviewer"), pk=pk, owner=request.user)


def visible(request, pk):
    access = Q(owner=request.user)
    if is_reviewer(request.user):
        access |= Q(reviewer=request.user, review_state__in=(ReviewState.PENDING, ReviewState.COMPLETED))
    return get_object_or_404(Document.objects.select_related("owner", "reviewer"), access, pk=pk)


def assigned_documents(actor):
    if not is_reviewer(actor):
        return Document.objects.none()
    return Document.objects.filter(reviewer=actor, review_state=ReviewState.PENDING).select_related(
        "owner", "reviewer",
    ).order_by("review_assigned_at", "id")


def documents_page(request, *, scope="owned"):
    if scope == "assigned":
        documents = assigned_documents(request.user)
    else:
        documents = Document.objects.filter(owner=request.user).select_related("reviewer")
        if scope == "reviews":
            documents = documents.filter(status__in=(Status.READY, Status.REVIEW))
    return Paginator(documents, 25).get_page(request.GET.get("page"))


def summary_fields_for(snapshot, values, *, limit=2):
    definitions = schema_fields(snapshot if isinstance(snapshot, dict) and snapshot.get("fields") else None)
    return [
        {"key": item.get("key"), "data_type": item.get("data_type", "text"), "label": item.get("label", item.get("key", "")), "value": values.get(item.get("key"))}
        for item in definitions
        if isinstance(item, dict) and item.get("key") and values.get(item.get("key")) not in (None, "")
    ][:limit]

def as_document(document):
    return {
        "id": str(document.pk), "source_name": document.source_name, "status": document.status,
        "uploaded_at": document.created_at, "page_count": document.page_count,
        "revision": document.revision, "values": document.values,
        "line_items": document.line_items, "issues": document.issues,
        "review_state": document.review_state,
        "reviewer": document.reviewer.get_username() if document.reviewer_id else None,
        "review_assigned_at": document.review_assigned_at, "template": document.template_snapshot,
    }


def run_data(run):
    if run is None:
        return None
    return {
        "version": run.version, "method": run.method, "duration_ms": run.duration_ms,
        "error_code": run.error_code, "ocr_error": run.ocr_error, "at": run.created_at,
        "evidence": run.evidence, "values": run.values, "line_items": run.line_items,
        "issues": run.issues, "template": run.template_snapshot,
    }

def history(document):
    return [
        {"action": item.action, "actor": item.actor.get_username(),
         "at": item.at, "details": item.details}
        for item in document.events.select_related("actor")
    ]


_UPLOAD_LOCK = threading.Lock()
_UPLOAD_ATTEMPTS: dict[str, deque[float]] = {}
_UPLOAD_MAX_ATTEMPTS = 40
_UPLOAD_WINDOW_SECONDS = 300.0


def _consume_upload_quota(user_key: str) -> bool:
    now = monotonic()
    with _UPLOAD_LOCK:
        if len(_UPLOAD_ATTEMPTS) >= 1024:
            stale = [k for k, v in _UPLOAD_ATTEMPTS.items() if not v or now - v[-1] > _UPLOAD_WINDOW_SECONDS]
            for k in stale:
                _UPLOAD_ATTEMPTS.pop(k, None)
            while len(_UPLOAD_ATTEMPTS) >= 1024:
                _UPLOAD_ATTEMPTS.pop(next(iter(_UPLOAD_ATTEMPTS)))
        bucket = _UPLOAD_ATTEMPTS.setdefault(user_key, deque())
        while bucket and now - bucket[0] > _UPLOAD_WINDOW_SECONDS:
            bucket.popleft()
        if len(bucket) >= _UPLOAD_MAX_ATTEMPTS:
            return False
        bucket.append(now)
        return True


@login_required
@never_cache
@require_POST
def load_sample(request):
    from .samples import build_sample_pdf

    if not _consume_upload_quota(f"u:{request.user.pk}"):
        return HttpResponse(_("Too many document uploads. Wait a few minutes before trying again."), status=429)
    sample_key = (request.POST.get("sample") or "po_en").strip()
    try:
        filename, content = build_sample_pdf(sample_key)
    except ValueError:
        return redirect("queue")
    template = ensure_default_template(request.user)
    document, created = services.store_pdf(request.user, filename, content, template=template)
    services.process(document, request.user)
    target = redirect("detail", pk=document.pk)
    if not created:
        target["Location"] += "?duplicate=1"
    return target


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def queue(request):
    error = None
    default_template = ensure_default_template(request.user)
    available_templates = DocumentTemplate.objects.filter(owner=request.user, is_active=True)
    selected_template = default_template
    if request.method == "POST":
        try:
            selected_id = request.POST.get("template_id")
            if selected_id:
                selected_template = owned_template(request.user, selected_id)
                if selected_template is None:
                    raise services.WorkflowError("invalid_template", 404)
            document, created = services.upload(
                request.user, request.FILES.get("pdf"), template=selected_template,
            )
            services.process(document, request.user)
            target = redirect("detail", pk=document.pk)
            if not created:
                target["Location"] += "?duplicate=1"
            return target
        except services.WorkflowError as failure:
            error = failure
    documents = Document.objects.filter(owner=request.user).select_related("reviewer").defer("issues")
    query = request.GET.get("q", "").strip()[:100]
    if query:
        documents = documents.annotate(values_search_text=Cast("values", output_field=CharField())).filter(
            Q(source_name__icontains=query) | Q(values_search_text__icontains=query)
        )
    status = request.GET.get("status", "all")
    if status not in OWNER_QUEUE_STATES:
        status = "all"
    counts = documents.aggregate(**{
        key: Count("pk", filter=condition) for key, (_, condition) in OWNER_QUEUE_STATES.items()
    })
    documents = documents.filter(OWNER_QUEUE_STATES[status][1])
    page = Paginator(documents, 25).get_page(request.GET.get("page"))
    for document in page.object_list:
        snapshot = document.template_snapshot if isinstance(document.template_snapshot, dict) else {}
        document.template_name = snapshot.get("name") or _("Standard purchase order")
        document.summary_fields = summary_fields_for(snapshot, document.values)
    attention_count = counts[Status.REVIEW] + counts[Status.FAILED] + counts[ReviewState.RETURNED]
    return render(request, "documents/queue.html", {
        "documents": page,
        "query": query,
        "queue_status": status,
        "queue_counts": counts,
        "attention_count": attention_count,
        "queue_options": [(key, label, counts[key]) for key, (label, _) in OWNER_QUEUE_STATES.items()],
        "error": ERROR_TEXT.get(error.code, error.code) if error else "",
        "templates": available_templates,
        "selected_template": selected_template,
        "default_template": default_template,
    }, status=error.status if error else 200)

@login_required
@never_cache
@require_GET
def assigned_reviews(request):
    return render(request, "documents/assigned_reviews.html", {
        "documents": documents_page(request, scope="assigned"),
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def detail(request, pk):
    document = visible(request, pk)
    error = None
    draft = {}
    field_definitions = schema_fields(document.template_snapshot or None)
    field_keys = [item["key"] for item in field_definitions]
    field_labels = {item["key"]: item.get("label", item["key"]) for item in field_definitions}
    if request.method == "POST":
        revision = request.POST.get("revision", "")
        revision = int(revision) if revision.isascii() and revision.isdigit() and len(revision) < 10 else None
        action = request.POST.get("action")
        try:
            if action == "correct":
                fields = {field: request.POST[field] for field in field_keys
                          if field in request.POST and request.POST.get(f"confirm_{field}")}
                services.correct(document, request.user, revision, fields, request.POST.get("reason"))
            elif action == "approve":
                services.approve(document, request.user, revision)
            elif action == "assign":
                services.assign_review(document, request.user, revision, request.POST.get("reviewer"))
            elif action == "return":
                services.return_review(document, request.user, revision, request.POST.get("reason"))
                return redirect("assigned-reviews")
            elif action == "retry":
                services.process(document, request.user, retry=True, revision=revision)
            elif action == "process":
                services.process(document, request.user)
            elif action == "promote_alias":
                services.promote_template_alias(
                    document, request.user,
                    request.POST.get("alias_field_key"),
                    request.POST.get("alias_label"),
                )
            elif action == "compare_pdf":
                from .fiscal_mx import compare_cfdi_xml_and_pdf

                pdf_id = (request.POST.get("compare_pdf_id") or "").strip()
                pdf_doc = Document.objects.filter(
                    owner=request.user, pk=pdf_id, source_format=Document.SourceFormat.PDF,
                ).first()
                if pdf_doc is None:
                    raise services.WorkflowError("not_found", 404)
                cmp = compare_cfdi_xml_and_pdf(document.values or {}, pdf_doc.values or {})
                fv = dict(document.fiscal_validation or {})
                fv["pdf_comparison"] = {
                    **cmp,
                    "pdf_document_id": str(pdf_doc.pk),
                    "pdf_source_name": pdf_doc.source_name,
                }
                document.fiscal_validation = fv
                document.save(update_fields=["fiscal_validation"])
            else:
                raise services.WorkflowError("invalid_action")
        except services.WorkflowError as failure:
            error = failure
            document = visible(request, pk)
            if (action == "correct" and revision == document.revision
                    and failure.code in {"invalid_fields", "invalid_field_value", "review_reason_required"}):
                draft = request.POST
        else:
            return redirect("detail", pk=pk)
    run = document.runs.first()
    cal_fields = (document.confidence_summary or {}).get("per_field") or {}
    issue_fields = {entry.get("field") for entry in (document.issues or []) if entry.get("field")}
    fields = []
    for item in field_definitions:
        cal_info = cal_fields.get(item["key"]) or {}
        cal_score = cal_info.get("calibrated_confidence")
        fields.append({
            "key": item["key"],
            "label": item.get("label", item["key"]),
            "value": draft.get(item["key"], document.values.get(item["key"], "")),
            "selected": bool(draft.get(f"confirm_{item['key']}")),
            "sources": run.evidence.get(item["key"], []) if run else [],
            "data_type": item.get("data_type", "text"),
            "required": item.get("required", True),
            "calibrated_pct": round(cal_score * 100) if cal_score is not None else None,
            "calibration_basis": cal_info.get("calibration_basis", "heuristic_estimate"),
            "is_critical": bool(cal_info.get("is_critical")),
            "needs_review": bool(cal_info.get("needs_review")) or (item["key"] in issue_fields),
        })
    issues = [dict(entry, label=field_labels.get(entry["field"], entry.get("field") or "Document"),
                   message=entry.get("message") or ISSUE_TEXT.get(entry["code"], entry["code"]))
              for entry in document.issues]
    audit = [dict(item, label=item["action"].replace("_", " ").capitalize())
             for item in history(document)]
    owner = document.owner_id == request.user.pk
    pending = document.review_state == ReviewState.PENDING
    personal = document.review_state == ReviewState.PERSONAL
    returned = document.review_state == ReviewState.RETURNED
    latest_return = next((item for item in reversed(audit) if item["action"] == "review_returned"), None)
    linked_cases = list(
        (document.po_cases.all() | document.receipt_cases.all() | document.invoice_cases.all()).distinct()[:10]
    ) if owner else []
    linked_exceptions = list(document.exceptions.all()[:10]) if owner else []
    source_xml_preview = ""
    candidate_pdfs = []
    if document.source_format == Document.SourceFormat.XML and hasattr(document, "source"):
        source_xml_preview = bytes(document.source.content).decode("utf-8", errors="replace")[:8000]
        if owner:
            candidate_pdfs = list(
                Document.objects.filter(owner=request.user, source_format=Document.SourceFormat.PDF)
                .exclude(pk=document.pk)
                .order_by("-created_at")[:30]
            )
    return render(request, "documents/detail.html", {
        "document": document, "fields": fields, "issues": issues, "run": run,
        "line_items": document.line_items or [],
        "fiscal_validation": document.fiscal_validation or {},
        "confidence_summary": document.confidence_summary or {},
        "linked_cases": linked_cases,
        "linked_exceptions": linked_exceptions,
        "source_xml_preview": source_xml_preview,
        "candidate_pdfs": candidate_pdfs,
        "flagged_fields_count": sum(1 for f in fields if f["needs_review"]),
        "can_promote_alias": owner and bool(document.template_id and document.template and document.template.is_active),
        "draft_reason": draft.get("reason", ""),
        "audit": audit, "owner": owner, "pending": pending, "returned": returned,
        "return_reason": latest_return["details"]["reason"] if returned and latest_return else "",
        "editable": owner and not pending and document.status in {Status.READY, Status.REVIEW},
        "can_export": owner and document.status == Status.APPROVED,
        "can_approve": (document.status == Status.READY and not document.issues
                        and ((owner and personal) or (not owner and pending))),
        "can_assign": owner and document.status == Status.READY and not document.issues,
        "can_return": not owner and pending,
        "retryable": owner and services.can_retry(document, run),
        "error": ERROR_TEXT.get(error.code, error.code) if error else "",
        "duplicate": request.GET.get("duplicate") == "1",
        "pages": range(1, document.page_count + 1),
    }, status=error.status if error else 200)


@login_required
@require_GET
def preview(request, pk, page):
    document = visible(request, pk)
    if not 1 <= page <= document.page_count:
        raise Http404
    etag = f'"{document.checksum}-p{page}"'
    if request.headers.get("If-None-Match") == etag:
        resp = HttpResponse(status=304)
        resp["ETag"] = etag
        resp["Cache-Control"] = "private, max-age=86400, immutable"
        return resp
    cache_key = f"docops:preview:{document.checksum}:{page}"
    image = cache.get(cache_key)
    if image is None:
        content = bytes(document.source.content)
        try:
            result, image = run_worker(content, "preview", page=page)
        except (OSError, ValueError):
            resp = HttpResponse("Preview temporarily unavailable. Reload to retry.", status=503,
                                content_type="text/plain; charset=utf-8")
            resp["Cache-Control"] = "no-store"
            return resp
        if image is None:
            resp = HttpResponse(ISSUE_TEXT.get(result.get("error"), "Preview unavailable"), status=422)
            resp["Cache-Control"] = "no-store"
            return resp
        cache.set(cache_key, image, timeout=86400)
    resp = HttpResponse(image, content_type="image/png")
    resp["ETag"] = etag
    resp["Cache-Control"] = "private, max-age=86400, immutable"
    return resp


@login_required
@never_cache
@require_GET
def source(request, pk):
    document = owned(request, pk)
    response = HttpResponse(bytes(document.source.content), content_type="application/octet-stream")
    response["Content-Disposition"] = f'attachment; filename="{document.pk}.pdf"'
    return response


def csv_cell(value):
    if value and (value[0] in "\t\r\n" or value.lstrip().lstrip("\ufeff").lstrip().startswith(
        ("+", "-", "=", "@", "＋", "－", "＝", "＠")
    )):
        return "'" + value
    return value


def approved_records(actor):
    return ApprovedRecord.objects.filter(document__owner=actor, document__status=Status.APPROVED)


def csv_download(records, filename):
    records = list(records)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    fields = []
    for record in records:
        snapshot = getattr(record, "template_snapshot", None) or {}
        for item in schema_fields(snapshot):
            key = item["key"]
            if key not in fields:
                fields.append(key)
    writer.writerow(fields or list(FIELDS))
    writer.writerows([csv_cell(record.values.get(field, "")) for field in (fields or list(FIELDS))]
                     for record in records)
    response = HttpResponse(stream.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def selected_approvals(actor, selection):
    if not isinstance(selection, list) or not 1 <= len(selection) <= EXPORT_PAGE_SIZE:
        raise services.WorkflowError("invalid_export_selection")
    if any(not isinstance(value, str) or len(value) != 36 for value in selection):
        raise services.WorkflowError("invalid_export_selection")
    try:
        ids = {UUID(value) for value in selection}
    except ValueError:
        raise services.WorkflowError("invalid_export_selection") from None
    if len(ids) != len(selection):
        raise services.WorkflowError("invalid_export_selection")
    records = list(approved_records(actor).filter(document_id__in=ids).order_by("-at", "document_id"))
    if len(records) != len(ids):
        raise services.WorkflowError("export_selection_unavailable", 404)
    return records


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def export_orders(request):
    selection = request.POST.getlist("document_ids")
    failure = None
    if request.method == "POST":
        try:
            return csv_download(selected_approvals(request.user, selection), "approved-orders.csv")
        except services.WorkflowError as error:
            failure = error
    results = approved_records(request.user).select_related("document").order_by("-at", "document_id")
    query = request.GET.get("q", "").strip()[:100]
    if query:
        results = results.annotate(values_search_text=Cast("values", output_field=CharField())).filter(
            Q(values_search_text__icontains=query) | Q(document__source_name__icontains=query)
        )
    page = Paginator(results, EXPORT_PAGE_SIZE).get_page(request.GET.get("page"))
    for record in page.object_list:
        snapshot = record.template_snapshot or getattr(record.document, "template_snapshot", {}) or {}
        record.template_name = snapshot.get("name") or _("Standard purchase order")
        all_fields = summary_fields_for(snapshot, record.values, limit=None)
        order_field = next(
            (field for field in all_fields
             if field["key"] == "order_number" or field["data_type"] == "order_number"),
            None,
        )
        supplier_field = next(
            (field for field in all_fields
             if field["key"] == "supplier" or field["data_type"] == "supplier"),
            None,
        )
        record.order_number = order_field["value"] if order_field else ""
        record.supplier_name = supplier_field["value"] if supplier_field else ""
        identity_keys = {
            field["key"] for field in (order_field, supplier_field) if field
        }
        record.summary_fields = [
            field for field in all_fields if field["key"] not in identity_keys
        ][:2]

        has_order = record.order_number not in (None, "")
        has_supplier = record.supplier_name not in (None, "")
        filename = record.document.source_name

        if has_order and has_supplier:
            record.selection_label = _("Select %(order)s for %(supplier)s from %(filename)s") % {
                "order": record.order_number,
                "supplier": record.supplier_name,
                "filename": filename,
            }
        elif has_order:
            record.selection_label = _("Select order %(order)s from %(filename)s") % {
                "order": record.order_number,
                "filename": filename,
            }
        elif has_supplier:
            record.selection_label = _("Select approved document for %(supplier)s from %(filename)s") % {
                "supplier": record.supplier_name,
                "filename": filename,
            }
        else:
            record.selection_label = _("Select approved document from %(filename)s") % {
                "filename": filename,
            }
    return render(request, "documents/export_orders.html", {
        "documents": page,
        "query": query,
        "selected": set(selection),
        "error": EXPORT_ERRORS[failure.code] if failure else "",
    }, status=failure.status if failure else 200)

def api(view):
    @wraps(view)
    @never_cache
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "authentication_required"}, status=401)
        try:
            return view(request, *args, **kwargs)
        except Http404:
            return JsonResponse({"error": "not_found"}, status=404)
        except services.WorkflowError as error:
            return JsonResponse({"error": error.code, "issues": error.issues}, status=error.status)
    return wrapped


def approved_export(request, pk):
    record = get_object_or_404(approved_records(request.user), document_id=pk)
    kind = request.GET.get("format", "json")
    if kind == "json":
        payload = {"id": str(pk), "approved_at": record.at, "values": record.values}
        if record.line_items:
            payload["line_items"] = record.line_items
        response = JsonResponse(payload)
    elif kind == "csv":
        return csv_download([record], f"{pk}.csv")
    else:
        return HttpResponse("Choose JSON or CSV.", status=400)
    response["Content-Disposition"] = f'attachment; filename="{pk}.{kind}"'
    return response


export = login_required(never_cache(require_GET(approved_export)))
api_export = api(require_GET(approved_export))


@api
@require_POST
def api_export_orders(request):
    selection = json_body(request).get("document_ids")
    return csv_download(selected_approvals(request.user, selection), "approved-orders.csv")


def json_body(request):
    if request.content_type != "application/json":
        raise services.WorkflowError("json_required", 415)
    try:
        data = json.loads(request.body)
    except (ValueError, RecursionError):
        raise services.WorkflowError("invalid_json") from None
    if not isinstance(data, dict):
        raise services.WorkflowError("json_object_required")
    return data


def listing(request, *, scope="owned"):
    page = documents_page(request, scope=scope)
    return JsonResponse({"results": [as_document(doc) for doc in page],
                         "page": page.number, "pages": page.paginator.num_pages})


@api
@require_http_methods(["GET", "POST"])
def api_documents(request):
    if request.method == "GET":
        return listing(request)
    template_id = request.POST.get("template_id")
    template = owned_template(request.user, template_id) if template_id else ensure_default_template(request.user)
    if template is None:
        raise services.WorkflowError("invalid_template", 404)
    document, created = services.upload(request.user, request.FILES.get("pdf"), template=template)
    document = services.process(document, request.user)
    return JsonResponse(dict(as_document(document), duplicate=not created),
                        status=201 if created else 200)

@api
@require_GET
def api_document(request, pk):
    document = visible(request, pk)
    return JsonResponse(dict(as_document(document), extraction=run_data(document.runs.first()),
                             history=history(document)))


@api
@require_GET
def api_fields(request, pk):
    document = visible(request, pk)
    return JsonResponse({"values": document.values, "issues": document.issues,
                         "extraction": run_data(document.runs.first())})


@api
@require_GET
def api_reviews(request):
    scope = request.GET.get("scope", "owned")
    if scope not in {"owned", "assigned"}:
        raise services.WorkflowError("invalid_review_scope")
    return listing(request, scope="assigned" if scope == "assigned" else "reviews")


@api
@require_POST
def api_process(request, pk):
    document = owned(request, pk)
    if document.status == Status.UPLOADED:
        document = services.process(document, request.user)
    else:
        document = services.process(document, request.user, retry=True,
                                    revision=json_body(request).get("revision"))
    return JsonResponse(as_document(document))


@api
@require_POST
def api_correct(request, pk):
    document = owned(request, pk)
    body = json_body(request)
    document = services.correct(document, request.user, body.get("revision"),
                                body.get("corrections"), body.get("reason"))
    return JsonResponse(as_document(document))


@api
@require_POST
def api_approve(request, pk):
    document = services.approve(visible(request, pk), request.user, json_body(request).get("revision"))
    return JsonResponse(as_document(document))


@api
@require_POST
def api_assign(request, pk):
    document = owned(request, pk)
    body = json_body(request)
    document = services.assign_review(document, request.user, body.get("revision"), body.get("reviewer"))
    return JsonResponse(as_document(document))


@api
@require_POST
def api_return(request, pk):
    document = visible(request, pk)
    body = json_body(request)
    document = services.return_review(document, request.user, body.get("revision"), body.get("reason"))
    return JsonResponse(as_document(document))


def _as_batch(batch):
    docs = list(batch.documents.order_by("created_at", "id"))
    return {
        "id": str(batch.pk),
        "status": batch.status,
        "total_files": batch.total_files,
        "processed_files": batch.processed_files,
        "failed_files": batch.failed_files,
        "created_at": batch.created_at,
        "completed_at": batch.completed_at,
        "documents": [as_document(doc) for doc in docs],
    }


@login_required
@never_cache
@require_POST
def batch_upload(request):
    selected_id = request.POST.get("template_id")
    template = owned_template(request.user, selected_id) if selected_id else ensure_default_template(request.user)
    if template is None:
        return HttpResponse(ERROR_TEXT["invalid_template"], status=404)
    files = request.FILES.getlist("pdfs")
    try:
        batch, _, _ = services.upload_batch(request.user, files, template=template)
    except services.WorkflowError as failure:
        return redirect(f"{reverse('queue')}?batch_error={failure.code}")
    return redirect("batch-detail", pk=batch.pk)


@login_required
@never_cache
@require_GET
def batch_detail(request, pk):
    batch = get_object_or_404(BatchUpload, pk=pk, owner=request.user)
    docs = list(batch.documents.order_by("created_at", "id"))
    return render(request, "documents/batch_detail.html", {
        "batch": batch,
        "documents": docs,
        "in_progress": batch.status in {BatchUpload.Status.QUEUED, BatchUpload.Status.PROCESSING},
    })


@api
@require_POST
def api_batch_upload(request):
    template_id = request.POST.get("template_id")
    template = owned_template(request.user, template_id) if template_id else ensure_default_template(request.user)
    if template is None:
        raise services.WorkflowError("invalid_template", 404)
    files = request.FILES.getlist("pdfs")
    batch, _, rejected = services.upload_batch(request.user, files, template=template)
    payload = _as_batch(batch)
    payload["rejected"] = rejected
    return JsonResponse(payload, status=202 if batch.status in {BatchUpload.Status.QUEUED, BatchUpload.Status.PROCESSING} else 201)


@api
@require_GET
def api_batch_detail(request, pk):
    batch = get_object_or_404(BatchUpload, pk=pk, owner=request.user)
    return JsonResponse(_as_batch(batch))
