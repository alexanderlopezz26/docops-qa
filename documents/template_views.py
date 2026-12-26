from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods
from django.utils.translation import gettext_lazy as _

from . import services
from .domain import DEFAULT_TEMPLATE_FIELDS, schema_fields
from .models import DocumentTemplate
from .template_forms import DocumentTemplateForm, TemplateFieldFormSet, MAX_TEMPLATE_FIELDS
from .template_services import template_snapshot
from .views import ERROR_TEXT, ISSUE_TEXT


@login_required
@never_cache
@require_GET
def template_list(request):
    templates = DocumentTemplate.objects.filter(owner=request.user).prefetch_related("fields")
    return render(request, "documents/template_list.html", {"templates": templates})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def template_editor(request, pk=None):
    if pk is None:
        template = DocumentTemplate(owner=request.user)
        initial = DEFAULT_TEMPLATE_FIELDS
    else:
        template = get_object_or_404(DocumentTemplate, pk=pk, owner=request.user)
        initial = None

    data = request.POST.copy() if request.method == "POST" else None
    if data is not None and "add_fields" in data:
        try:
            current_total = int(data.get("fields-TOTAL_FORMS", ""))
        except (TypeError, ValueError):
            current_total = None
        if current_total is not None and 0 <= current_total < MAX_TEMPLATE_FIELDS:
            data["fields-TOTAL_FORMS"] = str(current_total + 1)

    form = DocumentTemplateForm(data, instance=template)
    formset_class = TemplateFieldFormSet
    if pk is None:
        formset_class = type(
            "InitialTemplateFieldFormSet",
            (TemplateFieldFormSet,),
            {"extra": len(DEFAULT_TEMPLATE_FIELDS)},
        )
    formset = formset_class(data, instance=template, prefix="fields", initial=initial if request.method == "GET" else None)

    if request.method == "POST" and "add_fields" not in request.POST and form.is_valid() and formset.is_valid():
        try:
            with transaction.atomic():
                list(DocumentTemplate.objects.select_for_update().filter(owner=request.user).values_list("pk", flat=True))
                template = form.save(commit=False)
                template.owner = request.user
                template.revision = 1 if not template.pk else template.revision + 1
                if form.cleaned_data["is_default"]:
                    other_templates = DocumentTemplate.objects.filter(owner=request.user)
                    if template.pk:
                        other_templates = other_templates.exclude(pk=template.pk)
                    other_templates.update(is_default=False)
                template.save()
                formset.instance = template
                formset.save()
                if not template.is_active and template.is_default:
                    template.is_default = False
                    template.save(update_fields=["is_default", "updated_at"])
        except Exception:
            form.add_error(None, _("The template could not be saved. Check its name and field labels, then try again."))
        else:
            return redirect("template-list")

    return render(request, "documents/template_editor.html", {
        "form": form,
        "formset": formset,
        "template": template,
        "is_new": pk is None,
        "max_template_fields": MAX_TEMPLATE_FIELDS,
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def template_test(request, pk):
    """Test a template against a sample PDF without persisting any document."""
    template = get_object_or_404(DocumentTemplate, pk=pk, owner=request.user)
    result = None
    error = ""
    extracted_fields = []
    issues = []
    line_items = []
    if request.method == "POST":
        try:
            result = services.test_template_pdf(request.user, template, request.FILES.get("pdf"))
        except services.WorkflowError as failure:
            error = ERROR_TEXT.get(failure.code, failure.code)
        else:
            snapshot = template_snapshot(template)
            defs = schema_fields(snapshot)
            labels = {item["key"]: item.get("label", item["key"]) for item in defs}
            values = result.get("values", {})
            evidence = result.get("evidence", {})
            extracted_fields = [
                {
                    "key": item["key"],
                    "label": item.get("label", item["key"]),
                    "value": values.get(item["key"], ""),
                    "sources": evidence.get(item["key"], []),
                    "required": item.get("required", True),
                }
                for item in defs
            ]
            line_items = result.get("line_items", [])
            issues = [
                dict(entry, label=labels.get(entry.get("field", ""), "Document"),
                     message=ISSUE_TEXT.get(entry["code"], entry["code"]))
                for entry in result.get("issues", [])
            ]
    return render(request, "documents/template_test.html", {
        "template": template,
        "result": result,
        "error": error,
        "extracted_fields": extracted_fields,
        "line_items": line_items,
        "issues": issues,
    })
