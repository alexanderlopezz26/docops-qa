import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from documents.models import Document


PASSWORD = "Lemon-Quasar-74!Harbor"


@pytest.mark.django_db
def test_empty_install_redirects_login_to_registration(client):
    response = client.get(reverse("login"))

    assert response.status_code == 302
    assert response.url == reverse("register")


@pytest.mark.django_db
def test_registration_creates_a_regular_operator_and_signs_them_in(client):
    response = client.post(reverse("register"), {
        "username": "first-operator",
        "password1": PASSWORD,
        "password2": PASSWORD,
    })

    assert response.status_code == 302
    assert response.url == reverse("queue")
    user = get_user_model().objects.get(username="first-operator")
    assert not user.is_staff
    assert not user.is_superuser
    assert user.groups.count() == 0
    assert client.get(reverse("queue")).status_code == 200


@pytest.mark.django_db
def test_existing_login_page_offers_registration(client, django_user_model):
    django_user_model.objects.create_user(username="existing", password=PASSWORD)

    response = client.get(reverse("login"))

    assert response.status_code == 200
    assert b'href="/register/"' in response.content


@pytest.mark.django_db
def test_registration_can_load_owned_synthetic_orders(client):
    response = client.post(reverse("register"), {
        "username": "demo-operator",
        "password1": PASSWORD,
        "password2": PASSWORD,
        "load_demo": "1",
    })

    assert response.status_code == 302
    user = get_user_model().objects.get(username="demo-operator")
    documents = list(Document.objects.filter(owner=user).order_by("source_name"))
    assert len(documents) == 3
    assert {document.status for document in documents} == {
        Document.Status.READY,
        Document.Status.REVIEW,
    }
    assert all(document.source_name.startswith("demo-po-") for document in documents)


@pytest.mark.django_db
def test_registration_rejects_weak_passwords_without_creating_user(client):
    response = client.post(reverse("register"), {
        "username": "weak-password-user",
        "password1": "password",
        "password2": "password",
    })

    assert response.status_code == 200
    assert not get_user_model().objects.filter(username="weak-password-user").exists()



@pytest.mark.django_db
def test_server_mode_disables_public_registration_and_empty_install_setup(client, django_user_model):
    from django.test import override_settings

    with override_settings(DOCOPS_DEPLOYMENT_MODE="server"):
        login_response = client.get(reverse("login"))
        registration_response = client.post(reverse("register"), {
            "username": "uninvited",
            "password1": PASSWORD,
            "password2": PASSWORD,
        })

    assert login_response.status_code == 503
    assert registration_response.status_code == 403
    assert not django_user_model.objects.filter(username="uninvited").exists()
