from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods
from django.utils.translation import gettext_lazy as _

from .domain import DEFAULT_TEMPLATE_FIELDS
from .models import DocumentTemplate
from .template_forms import DocumentTemplateForm, TemplateFieldFormSet, MAX_TEMPLATE_FIELDS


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
