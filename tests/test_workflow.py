import csv
import io
import random

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.urls import reverse

from documents import services
from documents.domain import PDF_LIMIT
from documents.models import ApprovedRecord, Document, ExtractionRun, RejectedUpload
from scripts.generate_documents import expected, make_pdf


@pytest.fixture
def operator(client, django_user_model):
    actor = django_user_model.objects.create_user(username="operator", password="test-only")
    client.force_login(actor)
    return actor


def order(scenario="native"):
    rng = random.Random(12)
    values = expected(1, rng)
    return values, make_pdf(values, 0, scenario, rng)


def upload(client, data, name="order.pdf", content_type="application/pdf"):
    url = reverse("api-documents")
    return client.post(url, {"pdf": SimpleUploadedFile(name, data, content_type)})


def action(client, route, pk, **body):
    return client.post(reverse(route, args=[pk]), body, content_type="application/json")


@pytest.mark.django_db
def test_correction_approval_and_export(client, operator):
    values, content = order("inconsistent")
    response = upload(client, content)
    assert response.status_code == 201
    document = response.json()
    pk, revision = document["id"], document["revision"]
    assert document["status"] == "needs_review"
    assert client.get(reverse("api-export", args=[pk])).status_code == 404
    assert action(client, "api-approve", pk, revision=revision).status_code == 409
    corrected = action(client, "api-correct", pk, revision=revision,
                       corrections={"total": values["total"], "supplier": "=Synthetic()"},
                       reason="Checked the intended amount and supplier against the demo record.")
    assert corrected.status_code == 200
    assert corrected.json()["status"] == "ready"
    assert action(client, "api-approve", pk, revision=revision).status_code == 409
    revision = corrected.json()["revision"]
    response = action(client, "api-approve", pk, revision=revision)
    assert response.json()["status"] == "approved"
    assert action(client, "api-correct", pk, revision=revision + 1,
                  corrections={"total": "10.00"}, reason="Attempt to edit an approved order").status_code == 409
    assert ApprovedRecord.objects.count() == 1
    exported = client.get(reverse("api-export", args=[pk]))
    assert exported.json()["values"]["supplier"] == "=Synthetic()"
    exported = client.get(reverse("api-export", args=[pk]) + "?format=csv")
    assert next(csv.DictReader(io.StringIO(exported.content.decode())))["supplier"] == "'=Synthetic()"
    detail = client.get(reverse("api-document", args=[pk])).json()
    assert [event["action"] for event in detail["history"]] == [
        "uploaded", "extracted", "corrected", "approved",
    ]
    assert all(event["actor"] == operator.username and event["at"] for event in detail["history"])
    assert detail["extraction"]["values"]["total"] != values["total"]
    assert detail["history"][2]["details"]["changes"]["total"]["to"] == values["total"]


@pytest.mark.django_db
def test_invalid_uploads_are_recorded_without_storing_bytes(client, operator):
    for name, content, mime, code, reason in (
        ("wrong.txt", b"plain", "text/plain", 400, "pdf_extension_required"),
        ("wrong.pdf", b"plain", "text/plain", 400, "pdf_media_type_required"),
        ("wrong.pdf", b"plain", "application/pdf", 400, "pdf_signature_required"),
        ("huge.pdf", b"%PDF-1.7\n" + bytes(PDF_LIMIT), "application/pdf", 413, "file_size_limit"),
    ):
        result = upload(client, content, name, mime)
        assert result.status_code == code
        assert result.json()["error"] == reason
    assert Document.objects.count() == 0
    assert RejectedUpload.objects.filter(actor=operator).count() == 4
    assert client.post(reverse("api-documents"), {}, CONTENT_LENGTH=str(PDF_LIMIT + 100_000)).status_code == 413


@pytest.mark.django_db
def test_duplicate_corrupt_pdf_and_explicit_retry(client, operator):
    data = b"%PDF-1.7\nbroken source"
    response = upload(client, data, name="../corrupt.pdf")
    document = response.json()
    pk = document["id"]
    assert document["source_name"] == "corrupt.pdf"
    assert document["status"] == "failed"
    assert document["issues"] == [{"field": "", "code": "invalid_pdf"}]
    repeated = upload(client, data, name="other.pdf")
    assert repeated.status_code == 200
    assert repeated.json()["id"] == pk
    assert repeated.json()["duplicate"]
    assert ExtractionRun.objects.count() == 1
    retry = action(client, "api-process", pk, revision=document["revision"])
    assert retry.json()["status"] == "failed"
    assert ExtractionRun.objects.count() == 2
    download = client.get(reverse("source", args=[pk]))
    assert download.content == data
    assert download.headers["Content-Type"] == "application/octet-stream"
    assert download.headers["Content-Disposition"] == f'attachment; filename="{pk}.pdf"'
    assert download.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.django_db
def test_auth_ownership_and_csrf(client, operator, django_user_model):
    pk = upload(client, order()[1]).json()["id"]
    paths = [reverse(route, args=[pk]) for route in (
        "detail", "source", "export", "api-document", "api-fields", "api-export",
    )]
    paths += [reverse("preview", args=[pk, 1])]
    other = django_user_model.objects.create_user(username="other")
    client.force_login(other)
    assert all(client.get(path).status_code == 404 for path in paths)
    assert action(client, "api-approve", pk, revision=1).status_code == 404
    duplicate = upload(client, order()[1])
    assert duplicate.status_code == 201 and duplicate.json()["id"] != pk
    anonymous = Client(enforce_csrf_checks=True)
    assert anonymous.get(reverse("source", args=[pk])).status_code == 302
    assert anonymous.get(reverse("api-document", args=[pk])).status_code == 401
    anonymous.force_login(operator)
    assert action(anonymous, "api-approve", pk, revision=1).status_code == 403
    assert anonymous.post(reverse("queue"), {}).status_code == 403
    page = anonymous.get(reverse("detail", args=[pk]))
    assert page.status_code == 200 and b"Review fields" in page.content
    assert "object-src 'none'" in page.headers["Content-Security-Policy"]
    token = anonymous.cookies["csrftoken"].value
    assert anonymous.post(reverse("api-approve", args=[pk]), {"revision": 1},
                          content_type="application/json", HTTP_X_CSRFTOKEN=token).status_code == 200


@pytest.mark.django_db
def test_unrelated_edit_preserves_ambiguous_field(client, operator):
    pk = upload(client, order("ambiguous")[1]).json()["id"]
    result = action(client, "api-correct", pk, revision=1,
                    corrections={"supplier": "Demo Supply"}, reason="Check supplier label").json()
    assert result["issues"] == [{"field": "total", "code": "ambiguous"}]


@pytest.mark.django_db
def test_failed_ocr_can_be_retried_without_losing_audit(client, operator, monkeypatch):
    expected_values, content = order("scan")
    monkeypatch.setenv("DOCOPS_TESSERACT", "/missing/docops-tesseract")
    result = upload(client, content).json()
    assert any(issue["code"] == "ocr_unavailable" for issue in result["issues"])
    monkeypatch.setattr(services, "extract", lambda _: {
        "values": expected_values, "method": "ocr", "duration_ms": 1, "page_count": 1,
    })
    retry = action(client, "api-process", result["id"], revision=1)
    assert retry.json()["status"] == "ready"
    assert ExtractionRun.objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_postgres_serializes_duplicate_processing_and_approval(django_user_model):
    from concurrent.futures import ThreadPoolExecutor

    from django.db import connections

    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    actor = django_user_model.objects.create_user(username="concurrent-operator")
    _, data = order()

    def ingest():
        try:
            document, _ = services.upload(
                actor, SimpleUploadedFile("same.pdf", data, "application/pdf"),
            )
            return services.process(document, actor)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = list(pool.map(lambda _: ingest(), range(2)))
    assert one.pk == two.pk
    assert ExtractionRun.objects.count() == 1

    def approve_once():
        try:
            return services.approve(one, actor, one.revision).status
        except services.WorkflowError as error:
            return error.code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert set(pool.map(lambda _: approve_once(), range(2))) == {"approved", "stale_revision"}
    assert ApprovedRecord.objects.count() == 1
