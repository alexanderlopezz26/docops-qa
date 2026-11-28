import csv
import io
import json
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import services
from .domain import FIELDS, LABELS
from .extraction import run_worker
from .models import ApprovedRecord, Document

Status = Document.Status
ISSUE_TEXT = {
    "missing": "Required value is missing",
    "ambiguous": "Conflicting values were found",
    "invalid": "Value does not match a supported format",
    "inconsistent_total": "Total differs from subtotal plus tax by more than one cent",
    "low_ocr_confidence": "Tesseract reported low confidence. Verify against the source",
    "invalid_pdf": "PDF could not be opened",
    "encrypted_pdf": "Encrypted PDF",
    "page_limit": "PDF must have between 1 and 8 pages",
    "dimension_limit": "PDF page dimensions exceed the supported limit",
    "text_limit": "Extracted text exceeds the supported limit",
    "worker_timeout": "PDF processing exceeded its time limit",
    "worker_failed": "PDF processing stopped early",
    "worker_limits_unavailable": "Worker resource limits could not be applied",
    "memory_limit": "PDF processing exceeded its memory limit",
    "ocr_unavailable": "English OCR is unavailable",
    "ocr_timeout": "English OCR timed out",
    "ocr_failed": "English OCR reported an error",
}
ERROR_TEXT = {
    "pdf_extension_required": "Choose a file with the .pdf extension.",
    "pdf_media_type_required": "Choose a PDF upload.",
    "pdf_signature_required": "The file does not have a valid PDF header.",
    "file_size_limit": "Choose a PDF between 1 byte and 8 MiB.",
    "review_reason_required": "Enter a review note between 3 and 400 characters.",
    "invalid_fields": "Select at least one field to save.",
    "invalid_field_value": "Check the format of the selected values.",
    "stale_revision": "Someone saved a newer revision. Review the latest values before saving.",
    "invalid_document_state": "This document cannot be edited or approved in its current state.",
    "unresolved_review_issues": "Resolve the listed issues before approving.",
    "processing_already_complete": "A processing retry is unavailable for this revision.",
}


def owned(request, pk):
    return get_object_or_404(Document, pk=pk, owner=request.user)


def documents_page(request, *, reviews=False):
    documents = Document.objects.filter(owner=request.user)
    if reviews:
        documents = documents.filter(status__in=(Status.READY, Status.REVIEW))
    return Paginator(documents, 25).get_page(request.GET.get("page"))


def as_document(document):
    return {
        "id": str(document.pk), "source_name": document.source_name, "status": document.status,
        "uploaded_at": document.created_at, "page_count": document.page_count,
        "revision": document.revision, "values": document.values, "issues": document.issues,
    }


def run_data(run):
    if run is None:
        return None
    return {
        "version": run.version, "method": run.method, "duration_ms": run.duration_ms,
        "error_code": run.error_code, "ocr_error": run.ocr_error, "at": run.created_at,
        "evidence": run.evidence, "values": run.values, "issues": run.issues,
    }


def history(document):
    return [
        {"action": item.action, "actor": item.actor.get_username(),
         "at": item.at, "details": item.details}
        for item in document.events.select_related("actor")
    ]


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def queue(request):
    error = None
    if request.method == "POST":
        try:
            document, created = services.upload(request.user, request.FILES.get("pdf"))
            services.process(document, request.user)
            target = redirect("detail", pk=document.pk)
            if not created:
                target["Location"] += "?duplicate=1"
            return target
        except services.WorkflowError as failure:
            error = failure
    return render(request, "documents/queue.html", {
        "documents": documents_page(request),
        "error": ERROR_TEXT.get(error.code, error.code) if error else "",
    }, status=error.status if error else 200)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def detail(request, pk):
    document = owned(request, pk)
    error = None
    if request.method == "POST":
        revision = request.POST.get("revision", "")
        revision = int(revision) if revision.isascii() and revision.isdigit() and len(revision) < 10 else None
        action = request.POST.get("action")
        try:
            if action == "correct":
                fields = {field: request.POST[field] for field in FIELDS
                          if field in request.POST and request.POST.get(f"confirm_{field}")}
                services.correct(document, request.user, revision, fields, request.POST.get("reason"))
            elif action == "approve":
                services.approve(document, request.user, revision)
            elif action == "retry":
                services.process(document, request.user, retry=True, revision=revision)
            elif action == "process":
                services.process(document, request.user)
            else:
                raise services.WorkflowError("invalid_action")
        except services.WorkflowError as failure:
            error = failure
            document.refresh_from_db()
        else:
            return redirect("detail", pk=pk)
    run = document.runs.first()
    fields = [{"key": field, "label": label, "value": document.values.get(field, ""),
               "sources": run.evidence.get(field, []) if run else []}
              for field, label in LABELS.items()]
    issues = [dict(entry, label=LABELS.get(entry["field"], "Document"),
                   message=ISSUE_TEXT.get(entry["code"], entry["code"]))
              for entry in document.issues]
    return render(request, "documents/detail.html", {
        "document": document, "fields": fields, "issues": issues, "run": run,
        "audit": [dict(item, label=item["action"].replace("_", " ").capitalize())
                  for item in history(document)],
        "editable": document.status in {Status.READY, Status.REVIEW},
        "approved": document.status == Status.APPROVED,
        "ready": document.status == Status.READY,
        "retryable": services.can_retry(document, run),
        "error": ERROR_TEXT.get(error.code, error.code) if error else "",
        "duplicate": request.GET.get("duplicate") == "1",
        "pages": range(1, document.page_count + 1),
    }, status=error.status if error else 200)


@login_required
@never_cache
@require_GET
def preview(request, pk, page):
    document = owned(request, pk)
    if not 1 <= page <= document.page_count:
        raise Http404
    result, image = run_worker(bytes(document.source.content), "preview", page=page)
    if image is None:
        return HttpResponse(ISSUE_TEXT.get(result.get("error"), "Preview unavailable"), status=422)
    return HttpResponse(image, content_type="image/png")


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
    document = owned(request, pk)
    record = get_object_or_404(ApprovedRecord, document=document, document__status=Status.APPROVED)
    kind = request.GET.get("format", "json")
    if kind == "json":
        response = JsonResponse({"id": str(pk), "approved_at": record.at, "values": record.values})
    elif kind == "csv":
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(FIELDS)
        writer.writerow([csv_cell(record.values[field]) for field in FIELDS])
        response = HttpResponse(stream.getvalue(), content_type="text/csv; charset=utf-8")
    else:
        return HttpResponse("Choose JSON or CSV.", status=400)
    response["Content-Disposition"] = f'attachment; filename="{pk}.{kind}"'
    return response


export = login_required(never_cache(require_GET(approved_export)))
api_export = api(require_GET(approved_export))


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


def listing(request, *, reviews=False):
    page = documents_page(request, reviews=reviews)
    return JsonResponse({"results": [as_document(doc) for doc in page],
                         "page": page.number, "pages": page.paginator.num_pages})


@api
@require_http_methods(["GET", "POST"])
def api_documents(request):
    if request.method == "GET":
        return listing(request)
    document, created = services.upload(request.user, request.FILES.get("pdf"))
    document = services.process(document, request.user)
    return JsonResponse(dict(as_document(document), duplicate=not created),
                        status=201 if created else 200)


@api
@require_GET
def api_document(request, pk):
    document = owned(request, pk)
    return JsonResponse(dict(as_document(document), extraction=run_data(document.runs.first()),
                             history=history(document)))


@api
@require_GET
def api_fields(request, pk):
    document = owned(request, pk)
    return JsonResponse({"values": document.values, "issues": document.issues,
                         "extraction": run_data(document.runs.first())})


@api
@require_GET
def api_reviews(request):
    return listing(request, reviews=True)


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
    document = services.approve(owned(request, pk), request.user, json_body(request).get("revision"))
    return JsonResponse(as_document(document))
