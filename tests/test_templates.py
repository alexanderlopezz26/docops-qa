from copy import deepcopy
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from documents import services
from documents.models import DocumentTemplate, UserPreference
from documents.template_services import ensure_default_template, template_snapshot


PASSWORD = "Lemon-Quasar-74!Harbor"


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
