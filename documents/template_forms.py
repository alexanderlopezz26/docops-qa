from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory
from django.utils.translation import gettext_lazy as _

from .domain import normalize_label
from .models import DocumentTemplate, TemplateField


MAX_TEMPLATE_FIELDS = 50


class DocumentTemplateForm(forms.ModelForm):
    class Meta:
        model = DocumentTemplate
        fields = ("name", "description", "ocr_languages", "date_order", "is_default", "is_active")
        widgets = {
            "name": forms.TextInput(attrs={"maxlength": 100, "autocomplete": "off"}),
            "description": forms.TextInput(attrs={"maxlength": 240}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["date_order"].help_text = _(
            "Choose how numeric dates such as 03/04/2026 should be interpreted. "
            "Ambiguous dates remain for review in Auto mode."
        )

    def clean_name(self):
        value = self.cleaned_data["name"].strip()
        if not value:
            raise forms.ValidationError(_("Enter a name for this template."))
        return value


class TemplateFieldForm(forms.ModelForm):
    aliases_text = forms.CharField(
        required=False,
        label=_("Other labels the document may use"),
        help_text=_("Separate alternate labels with commas or put one on each line."),
        widget=forms.Textarea(attrs={"rows": 2, "maxlength": 1200}),
    )

    class Meta:
        model = TemplateField
        fields = ("key", "label", "data_type", "required", "position")
        widgets = {
            "key": forms.TextInput(attrs={"maxlength": 40, "autocomplete": "off"}),
            "label": forms.TextInput(attrs={"maxlength": 80}),
            "position": forms.NumberInput(attrs={"min": 0, "max": 99}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["position"].required = False
        if self.instance and self.instance.pk:
            aliases = self.instance.aliases or []
        else:
            aliases = self.initial.get("aliases", [])
        if aliases and not self.initial.get("aliases_text"):
            self.initial["aliases_text"] = "\n".join(aliases)
        self.fields["key"].help_text = _("Stable key used in exports, e.g. order_number or delivery_address.")
        self.fields["data_type"].help_text = _("Choose how the OCR value is normalized. The stable key determines where it is stored.")

    def clean_position(self):
        value = self.cleaned_data.get("position")
        if value in (None, ""):
            try:
                value = int(self.prefix.rsplit("-", 1)[-1])
            except (AttributeError, ValueError):
                value = 0
        if not 0 <= value <= 99:
            raise forms.ValidationError(_("Export order must be between 0 and 99."))
        return value

    def clean_aliases_text(self):
        raw = self.cleaned_data.get("aliases_text", "")
        aliases = []
        for line in raw.replace(",", "\n").splitlines():
            value = line.strip()
            if value and value not in aliases:
                aliases.append(value)
        if len(aliases) > 20 or any(len(value) > 80 for value in aliases):
            raise forms.ValidationError(_("Use no more than 20 alternate labels, each up to 80 characters."))
        return aliases

    def save(self, commit=True):
        self.instance.aliases = self.cleaned_data.get("aliases_text", [])
        return super().save(commit=commit)


class UniqueTemplateFieldsFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        keys = set()
        aliases = {}
        active = 0
        for form in self.forms:
            if not hasattr(form, "cleaned_data") or not form.cleaned_data:
                continue
            if self.can_delete and self._should_delete_form(form):
                continue
            key = form.cleaned_data.get("key", "").strip()
            label = form.cleaned_data.get("label", "").strip()
            if not key and not label:
                continue
            active += 1
            if not key or not label:
                raise forms.ValidationError(_("Each configured field needs both a stable key and a display label."))
            if key in keys:
                raise forms.ValidationError(_("Each field key must be unique within this template."))
            keys.add(key)
            names = [label, *form.cleaned_data.get("aliases_text", [])]
            for name in names:
                normalized = normalize_label(name)
                if not normalized:
                    raise forms.ValidationError(_("Field labels cannot be blank."))
                previous = aliases.get(normalized)
                if previous and previous != key:
                    raise forms.ValidationError(
                        _("The same label cannot point to two different fields. Change one of the aliases.")
                    )
                aliases[normalized] = key
        if active == 0:
            raise forms.ValidationError(_("Add at least one field to the template."))


TemplateFieldFormSet = inlineformset_factory(
    DocumentTemplate,
    TemplateField,
    form=TemplateFieldForm,
    formset=UniqueTemplateFieldsFormSet,
    extra=0,
    can_delete=True,
    max_num=MAX_TEMPLATE_FIELDS,
    absolute_max=MAX_TEMPLATE_FIELDS,
    validate_max=True,
)
