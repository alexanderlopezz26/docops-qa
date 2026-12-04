from copy import deepcopy
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from documents import services
from documents.models import ApprovedRecord, DocumentTemplate, TemplateField, UserPreference
from documents.domain import DEFAULT_TEMPLATE_FIELDS, parse
from documents.template_services import ensure_default_template, template_snapshot


PASSWORD = "Lemon-Quasar-74!Harbor"



def _template_payload(fields, *, initial_count=0, name="Template test", is_default=False,
                      delete_indexes=(), add_fields=False):
    data = {
        "name": name,
        "description": "Template with configurable OCR fields",
        "ocr_languages": "spa+eng",
        "date_order": "auto",
        "is_active": "on",
        "fields-TOTAL_FORMS": str(len(fields)),
        "fields-INITIAL_FORMS": str(initial_count),
        "fields-MIN_NUM_FORMS": "0",
        "fields-MAX_NUM_FORMS": "50",
    }
    if is_default:
        data["is_default"] = "on"
    for index, field in enumerate(fields):
        value = field if isinstance(field, dict) else {
            "id": field.pk, "key": field.key, "label": field.label,
            "data_type": field.data_type, "required": field.required,
            "position": field.position, "aliases": field.aliases,
        }
        data[f"fields-{index}-id"] = str(value.get("id") or "")
        data[f"fields-{index}-key"] = value["key"]
        data[f"fields-{index}-label"] = value["label"]
        data[f"fields-{index}-data_type"] = value.get("data_type", "text")
        data[f"fields-{index}-required"] = "on" if value.get("required", True) else ""
        data[f"fields-{index}-position"] = str(value.get("position", index))
        data[f"fields-{index}-aliases_text"] = "\n".join(value.get("aliases", []))
    for index in delete_indexes:
        data[f"fields-{index}-DELETE"] = "on"
    if add_fields:
        data["add_fields"] = "1"
    return data


@pytest.mark.django_db
def test_user_can_choose_spanish_before_registration_and_preference_persists(client):
    switched = client.post(reverse("set-language"), {
        "language": "es",
        "next": reverse("login"),
    })
    assert switched.status_code == 302
    assert client.session["docops_language"] == "es"
    login_page = client.get(reverse("login"), follow=True)
    assert login_page.status_code == 200
    assert login_page.redirect_chain[-1][0] == reverse("register")
    assert b'<html lang="es">' in login_page.content

    response = client.post(reverse("register"), {
        "username": "operador-es",
        "password1": PASSWORD,
        "password2": PASSWORD,
    })
    assert response.status_code == 302
    user = get_user_model().objects.get(username="operador-es")
    assert user.docops_preferences.language == UserPreference.Language.SPANISH
    queue = client.get(reverse("queue"))
    assert b'<html lang="es">' in queue.content

    changed = client.post(reverse("set-language"), {
        "language": "en",
        "next": reverse("queue"),
    })
    assert changed.status_code == 302
    user.docops_preferences.refresh_from_db()
    assert user.docops_preferences.language == UserPreference.Language.ENGLISH
    assert b'<html lang="en">' in client.get(reverse("queue")).content


@pytest.mark.django_db
def test_language_endpoint_rejects_unknown_codes(client, django_user_model):
    user = django_user_model.objects.create_user(username="language-user", password=PASSWORD)
    client.force_login(user)
    response = client.post(reverse("set-language"), {"language": "fr", "next": reverse("queue")})
    assert response.status_code == 400
    preference, _ = UserPreference.objects.get_or_create(user=user)
    assert preference.language == "en"


@pytest.mark.django_db
def test_default_template_is_bilingual_and_document_keeps_immutable_snapshot(django_user_model):
    owner = django_user_model.objects.create_user(username="template-owner")
    template = ensure_default_template(owner)
    assert template.ocr_languages == DocumentTemplate.OCRLanguages.BILINGUAL
    assert template.fields.count() == 7
    assert template.date_order == DocumentTemplate.DateOrder.AUTO
    supplier_field = template.fields.get(key="supplier")
    assert "Proveedor" in supplier_field.aliases
    assert "Supplier" in supplier_field.aliases
    snapshot = template_snapshot(template)

    document, created = services.store_pdf(owner, "template-source.pdf", b"synthetic template source", template=template)
    assert created
    assert document.template_id == template.pk
    assert document.template_snapshot == snapshot

    field = template.fields.get(key="supplier")
    field.label = "Proveedor principal"
    field.aliases = ["Proveedor", "Razón social"]
    field.save(update_fields=["label", "aliases"])
    template.revision += 1
    template.save(update_fields=["revision", "updated_at"])

    document.refresh_from_db()
    assert document.template_snapshot == snapshot
    assert document.template_snapshot["version"] == 1
    assert document.template_snapshot["fields"][1]["label"] == "Supplier"


@pytest.mark.django_db
def test_new_template_editor_preloads_bilingual_default_fields(client, django_user_model):
    owner = django_user_model.objects.create_user(username="template-author", password=PASSWORD)
    client.force_login(owner)

    response = client.get(reverse("template-create"))

    assert response.status_code == 200
    for index in range(7):
        assert f'id="id_fields-{index}-key"'.encode() in response.content
    assert b"Supplier" in response.content
    assert b"Proveedor" in response.content
    assert b"Raz\xc3\xb3n social" in response.content
    assert b"Day / month / year" in response.content
    assert b"Detect when unambiguous" in response.content


@pytest.mark.django_db
def test_template_list_and_editor_are_scoped_to_owner(client, django_user_model):
    owner = django_user_model.objects.create_user(username="template-owner")
    other = django_user_model.objects.create_user(username="other-template-owner")
    template = ensure_default_template(owner)

    client.force_login(other)
    assert client.get(reverse("template-list")).status_code == 200
    assert client.get(reverse("template-edit", args=[template.pk])).status_code == 404

    client.force_login(owner)
    assert client.get(reverse("template-edit", args=[template.pk])).status_code == 200
    assert client.get(reverse("template-create")).status_code == 200


@pytest.mark.django_db
def test_api_rejects_template_owned_by_another_user(client, django_user_model):
    owner = django_user_model.objects.create_user(username="template-owner")
    attacker = django_user_model.objects.create_user(username="template-attacker")
    template = ensure_default_template(owner)
    client.force_login(attacker)

    response = client.post(
        reverse("api-documents"),
        {"template_id": template.pk},
    )
    assert response.status_code == 404
    assert response.json()["error"] == "invalid_template"


@pytest.mark.django_db
def test_database_status_is_read_only_and_never_displays_credentials(client, django_user_model, settings, monkeypatch):
    user = django_user_model.objects.create_user(username="database-user", password=PASSWORD)
    client.force_login(user)

    database_settings = deepcopy(settings.DATABASES)
    database_settings["default"]["PASSWORD"] = "never-render-this-password"

    with monkeypatch.context() as scoped:
        scoped.setattr(settings, "DATABASES", database_settings)
        response = client.get(reverse("database-settings"))

        assert response.status_code == 200
        assert b"Connection status" in response.content
        assert b"never-render-this-password" not in response.content
        assert b"DOCOPS_SECRET_KEY" not in response.content



@pytest.mark.django_db
def test_shared_server_database_status_hides_internal_endpoint(client, django_user_model, settings, monkeypatch):
    user = django_user_model.objects.create_user(username="database-viewer", password=PASSWORD)
    client.force_login(user)

    database_settings = deepcopy(settings.DATABASES)
    database_settings["default"].update({
        "NAME": "private_company_database",
        "HOST": "postgres.internal.example",
        "PORT": "55432",
        "PASSWORD": "never-render-this-password",
    })

    with monkeypatch.context() as scoped:
        scoped.setattr(settings, "DOCOPS_DEPLOYMENT_MODE", "server")
        scoped.setattr(settings, "DATABASES", database_settings)

        response = client.get(reverse("database-settings"))

        assert response.status_code == 200
        assert b"Private server connection" in response.content
        assert b"Managed by server administrator" in response.content
        assert b"postgres.internal.example" not in response.content
        assert b"55432" not in response.content
        assert b"private_company_database" not in response.content
        assert b"never-render-this-password" not in response.content

@pytest.mark.django_db
def test_template_editor_adds_one_field_and_renders_removal_control_for_new_forms(client, django_user_model):
    owner = django_user_model.objects.create_user(username="one-field-author", password=PASSWORD)
    template = ensure_default_template(owner)
    fields = list(template.fields.all())
    payload = _template_payload(fields, initial_count=len(fields), is_default=True, add_fields=True)
    client.force_login(owner)

    response = client.post(reverse("template-edit", args=[template.pk]), payload)

    assert response.status_code == 200
    assert response.context["formset"].total_form_count() == len(fields) + 1
    assert b"7 / 50" in response.content
    assert b'id="id_fields-7-key"' in response.content
    assert b'id="id_fields-0-DELETE"' in response.content
    assert b'id="id_fields-7-DELETE"' in response.content
    assert b'class="remove-field"' in response.content
    assert b"Add one field" in response.content


@pytest.mark.django_db
def test_user_can_create_custom_template_field_and_ocr_alias_maps_to_its_storage_key(client, django_user_model):
    owner = django_user_model.objects.create_user(username="custom-schema-author", password=PASSWORD)
    client.force_login(owner)
    fields = [
        {**item, "aliases": list(item["aliases"])}
        for item in DEFAULT_TEMPLATE_FIELDS
    ]
    fields.append({
        "key": "delivery_address",
        "label": "Delivery address",
        "aliases": ["Ship To", "Delivery location"],
        "data_type": "text",
        "required": False,
        "position": 7,
    })
    response = client.post(
        reverse("template-create"),
        _template_payload(fields, initial_count=0, name="Purchase order plus delivery"),
    )

    assert response.status_code == 302
    template = DocumentTemplate.objects.get(owner=owner, name="Purchase order plus delivery")
    field = template.fields.get(key="delivery_address")
    assert field.label == "Delivery address"
    assert field.aliases == ["Ship To", "Delivery location"]
    assert field.data_type == TemplateField.DataType.TEXT
    assert template.fields.count() == len(DEFAULT_TEMPLATE_FIELDS) + 1
    snapshot = template_snapshot(template)
    assert any(item["key"] == "delivery_address" for item in snapshot["fields"])

    values, evidence, issues = parse(
        [{"text": "Ship To: 42 Harbor Road", "page": 1, "method": "ocr", "confidence": 97}],
        schema={"date_order": "auto", "fields": [{
            "key": "delivery_address", "label": "Delivery address",
            "aliases": ["Ship To", "Delivery location"], "data_type": "text", "required": False,
        }]},
    )
    assert values == {"delivery_address": "42 Harbor Road"}
    assert evidence["delivery_address"][0]["raw"] == "42 Harbor Road"
    assert issues == []


@pytest.mark.django_db
def test_removing_custom_field_deletes_only_template_definition_and_preserves_existing_document_snapshot(
    client, django_user_model,
):
    owner = django_user_model.objects.create_user(username="field-remover", password=PASSWORD)
    template = ensure_default_template(owner)
    custom = TemplateField.objects.create(
        template=template, key="delivery_address", label="Delivery address",
        aliases=["Ship To"], data_type=TemplateField.DataType.TEXT,
        required=False, position=7,
    )
    original_snapshot = template_snapshot(template)
    document, created = services.store_pdf(
        owner, "before-field-removal.pdf", b"synthetic source before field removal", template=template,
    )
    assert created
    assert custom.pk

    client.force_login(owner)
    page = client.get(reverse("template-edit", args=[template.pk]))
    assert page.status_code == 200
    assert b'id="id_fields-7-DELETE"' in page.content

    fields = list(template.fields.order_by("position", "id"))
    payload = _template_payload(
        fields, initial_count=len(fields), is_default=True, delete_indexes=[7],
    )
    response = client.post(reverse("template-edit", args=[template.pk]), payload)

    assert response.status_code == 302
    assert not template.fields.filter(key="delivery_address").exists()
    document.refresh_from_db()
    assert document.template_snapshot == original_snapshot
    assert any(item["key"] == "delivery_address" for item in document.template_snapshot["fields"])


@pytest.mark.django_db
def test_custom_ocr_value_persists_in_document_run_and_approved_record(monkeypatch, django_user_model):
    owner = django_user_model.objects.create_user(username="custom-value-owner")
    template = DocumentTemplate.objects.create(owner=owner, name="Delivery only")
    field = TemplateField.objects.create(
        template=template, key="delivery_address", label="Delivery address",
        aliases=["Ship To"], data_type=TemplateField.DataType.TEXT,
        required=True, position=0,
    )
    document, created = services.store_pdf(
        owner, "delivery-only.pdf", b"synthetic pdf bytes", template=template,
    )
    assert created

    extracted = {
        "values": {"delivery_address": "42 Harbor Road"},
        "evidence": {"delivery_address": [{
            "raw": "42 Harbor Road", "value": "42 Harbor Road", "page": 1,
            "method": "ocr", "confidence": 98,
        }]},
        "issues": [], "method": "ocr", "duration_ms": 12, "page_count": 1,
    }
    monkeypatch.setattr(services, "extract", lambda content, template=None: extracted)
    processed = services.process(document, owner)

    assert processed.values == {"delivery_address": "42 Harbor Road"}
    run = processed.runs.first()
    assert run.values == processed.values
    assert run.template_snapshot["fields"][0]["key"] == field.key

    approved = services.approve(processed, owner, processed.revision)
    record = ApprovedRecord.objects.get(document=approved)
    assert record.values == {"delivery_address": "42 Harbor Road"}
    assert record.template_snapshot["fields"][0]["key"] == "delivery_address"



@pytest.mark.django_db
def test_template_editor_enforces_the_50_field_cap(client, django_user_model):
    owner = django_user_model.objects.create_user(username="field-limit-owner")
    template = ensure_default_template(owner)
    TemplateField.objects.bulk_create([
        TemplateField(
            template=template,
            key=f"custom_field_{index}",
            label=f"Custom field {index}",
            aliases=[],
            data_type=TemplateField.DataType.TEXT,
            required=False,
            position=7 + index,
        )
        for index in range(43)
    ])
    client.force_login(owner)

    response = client.get(reverse("template-edit", args=[template.pk]))

    assert response.status_code == 200
    assert response.context["formset"].total_form_count() == 50
    assert response.context["max_template_fields"] == 50
    assert b"Add one field" not in response.content
    assert b"The template has reached the maximum of 50 fields." in response.content
