from django.db import IntegrityError, transaction

from .domain import DEFAULT_TEMPLATE_FIELDS


def template_snapshot(template):
    fields = [
        {
            "key": item.key,
            "label": item.label,
            "aliases": list(item.aliases or []),
            "data_type": item.data_type,
            "required": item.required,
            "position": item.position,
        }
        for item in template.fields.all().order_by("position", "id")
    ]
    return {
        "id": str(template.pk),
        "name": template.name,
        "version": template.revision,
        "ocr_languages": template.ocr_languages,
        "date_order": template.date_order,
        "fields": fields,
    }


def ensure_default_template(owner):
    from .models import DocumentTemplate, TemplateField

    existing = DocumentTemplate.objects.filter(owner=owner, is_default=True, is_active=True).first()
    if existing:
        if not existing.fields.exists():
            TemplateField.objects.bulk_create([
                TemplateField(template=existing, **item) for item in DEFAULT_TEMPLATE_FIELDS
            ])
        return existing

    try:
        with transaction.atomic():
            DocumentTemplate.objects.filter(owner=owner, is_default=True, is_active=False).update(
                is_default=False,
            )
            existing = DocumentTemplate.objects.filter(owner=owner, is_active=True).first()
            if existing:
                DocumentTemplate.objects.filter(owner=owner).update(is_default=False)
                existing.is_default = True
                existing.save(update_fields=["is_default", "updated_at"])
                return existing
            template = DocumentTemplate.objects.create(
                owner=owner,
                name="Purchase order",
                description="Bilingual purchase-order fields with human review for uncertain values.",
                ocr_languages=DocumentTemplate.OCRLanguages.BILINGUAL,
                is_default=True,
            )
            TemplateField.objects.bulk_create([
                TemplateField(template=template, **item) for item in DEFAULT_TEMPLATE_FIELDS
            ])
            return template
    except IntegrityError:
        existing = DocumentTemplate.objects.filter(owner=owner, is_default=True, is_active=True).first()
        if existing is None:
            raise
        return existing


def owned_template(owner, template_id):
    from .models import DocumentTemplate

    if template_id:
        try:
            return DocumentTemplate.objects.filter(owner=owner, pk=template_id, is_active=True).first()
        except (TypeError, ValueError):
            return None
    return ensure_default_template(owner)


def template_field_labels(snapshot):
    return {
        field["key"]: field.get("label", field["key"])
        for field in (snapshot or {}).get("fields", [])
        if isinstance(field, dict) and field.get("key")
    }
