import csv
import io
import random
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from documents.domain import FIELDS
from documents.models import ApprovedRecord, Document
from scripts.generate_documents import expected, make_pdf

pytestmark = pytest.mark.django_db


def place_order(client, number, *, approve=True, supplier=None):
    rng = random.Random(number)
    values = expected(number, rng)
    if supplier is not None:
        values["supplier"] = supplier
    pdf = SimpleUploadedFile(f"order-{number}.pdf", make_pdf(values, 0, "native", rng), "application/pdf")
    upload = client.post(reverse("api-documents"), {"pdf": pdf})
    assert upload.status_code == 201
    order = upload.json()
    if approve:
        result = client.post(reverse("api-approve", args=[order["id"]]),
                             {"revision": order["revision"]}, content_type="application/json")
        assert result.status_code == 200
    return order["id"], values


def test_operator_can_select_approved_orders_and_retry_empty_selection(django_user_model):
    owner = django_user_model.objects.create_user(username="operator")
    client = Client()
    client.force_login(owner)
    url = reverse("export-orders")
    assert b"Approved orders will appear here." in client.get(url).content
    first, first_values = place_order(client, 1)
    second, second_values = place_order(client, 2)
    pending, _ = place_order(client, 3, approve=False)
    assert b"Export approved orders" in client.get(reverse("queue")).content

    browser = Client(enforce_csrf_checks=True)
    browser.force_login(owner)
    page = browser.get(url)
    assert all(str(pk).encode() in page.content for pk in (first, second))
    assert pending.encode() not in page.content
    assert browser.post(url, {"document_ids": [first]}).status_code == 403
    token = browser.cookies["csrftoken"].value
    rejected = browser.post(url, {"csrfmiddlewaretoken": token})
    assert rejected.status_code == 400
    assert b"Select 1 to 20 distinct orders" in rejected.content
    response = browser.post(url, {"csrfmiddlewaretoken": token, "document_ids": [first, second]})
    assert response.status_code == 200
    assert response.headers["Content-Disposition"] == 'attachment; filename="approved-orders.csv"'
    assert "no-store" in response.headers["Cache-Control"]
    rows = csv.DictReader(io.StringIO(response.content.decode()))
    assert rows.fieldnames == list(FIELDS)
    assert list(rows) == [second_values, first_values]
    assert browser.post(url, {"csrfmiddlewaretoken": token, "document_ids": [first, second]}).content == response.content


def test_batch_rejects_pending_foreign_and_missing_orders_without_partial_csv(client, django_user_model):
    assert client.get(reverse("export-orders")).status_code == 302
    assert client.post(reverse("api-export-orders"), {}, content_type="application/json").status_code == 401
    operator = django_user_model.objects.create_user(username="operator")
    other = django_user_model.objects.create_user(username="other")
    client.force_login(other)
    foreign, _ = place_order(client, 4)
    client.force_login(operator)
    mine, _ = place_order(client, 5)
    pending, _ = place_order(client, 6, approve=False)
    url = reverse("api-export-orders")
    for order in (foreign, pending, str(uuid4())):
        response = client.post(url, {"document_ids": [mine, order]}, content_type="application/json")
        assert response.status_code == 404
        assert response.json()["error"] == "export_selection_unavailable"
        assert "Content-Disposition" not in response.headers
    error_page = client.post(reverse("export-orders"), {"document_ids": [mine, foreign]})
    assert error_page.status_code == 404
    assert b"checked" in error_page.content and foreign.encode() not in error_page.content
    for selection in ([], [mine, mine.upper()], [None], ["malformed"], [str(uuid4()) for _ in range(21)]):
        response = client.post(url, {"document_ids": selection}, content_type="application/json")
        assert response.status_code == 400


def test_batch_uses_approved_snapshot_and_same_csv_escaping_as_single_export(client, django_user_model):
    client.force_login(django_user_model.objects.create_user(username="operator"))
    pk, _ = place_order(client, 7, approve=False)
    edit = client.post(reverse("api-correct", args=[pk]),
                       {"revision": 1, "reason": "Synthetic literal", "corrections": {"supplier": "=Synthetic()"}},
                       content_type="application/json")
    assert edit.status_code == 200
    assert client.post(reverse("api-approve", args=[pk]),
                       {"revision": 2}, content_type="application/json").status_code == 200
    batch = client.post(reverse("api-export-orders"), {"document_ids": [pk]}, content_type="application/json")
    single = client.get(reverse("api-export", args=[pk]), {"format": "csv"})
    assert batch.status_code == 200
    assert batch.content == single.content
    assert next(csv.DictReader(io.StringIO(batch.content.decode())))["supplier"] == "'=Synthetic()"


def test_full_export_page_submits_with_csrf_and_leaves_next_page_out(django_user_model):
    owner = django_user_model.objects.create_user(username="operator")
    for number in range(1, 22):
        document = Document.objects.create(owner=owner, checksum=str(number),
                                           source_name=f"order-{number}.pdf", status=Document.Status.APPROVED)
        ApprovedRecord.objects.create(document=document, actor=owner,
                                      values=expected(number, random.Random(number)))
    browser = Client(enforce_csrf_checks=True)
    browser.force_login(owner)
    url = reverse("export-orders")
    page = browser.get(url)
    assert page.context["documents"].paginator.num_pages == 2
    selection = [str(approval.document_id) for approval in page.context["documents"]]
    token = browser.cookies["csrftoken"].value
    response = browser.post(url, {"document_ids": selection, "csrfmiddlewaretoken": token})
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.content.decode())))
    assert [row["order_number"] for row in rows] == [f"PO-{number:05}" for number in range(21, 1, -1)]


def test_selection_identifies_supplier_when_order_number_and_filename_match(client, django_user_model):
    client.force_login(django_user_model.objects.create_user(username="operator"))
    first, _ = place_order(client, 9, supplier="Cobalt Demo Supply")
    second, second_values = place_order(client, 9, supplier="Maple Demo Supply")
    assert first != second
    url = reverse("export-orders")
    page = client.get(url)
    for supplier in ("Cobalt Demo Supply", "Maple Demo Supply"):
        assert f"<small>{supplier}</small>".encode() in page.content
        label = f'aria-label="Select PO-00009 for {supplier} from order-9.pdf"'
        assert label.encode() in page.content
    response = client.post(url, {"document_ids": [second]})
    assert response.status_code == 200
    assert list(csv.DictReader(io.StringIO(response.content.decode()))) == [second_values]



def test_export_finds_identity_fields_after_first_fifteen_schema_fields(client, django_user_model):
    owner = django_user_model.objects.create_user(username="late-fields-operator")
    client.force_login(owner)

    fields = [
        {"key": f"custom_{index}", "label": f"Custom field {index}", "data_type": "text"}
        for index in range(15)
    ]
    fields.extend([
        {"key": "order_number", "label": "Order reference", "data_type": "order_number"},
        {"key": "supplier", "label": "Vendor", "data_type": "supplier"},
    ])

    snapshot = {"name": "Extended purchase form", "fields": fields}
    values = {f"custom_{index}": f"value-{index}" for index in range(15)}
    values.update({
        "order_number": "PO-LATE-001",
        "supplier": "Late Fields Supply",
    })

    document = Document.objects.create(
        owner=owner,
        checksum=uuid4().hex,
        source_name="late-fields-order.pdf",
        status=Document.Status.APPROVED,
        template_snapshot=snapshot,
        values=values,
    )
    ApprovedRecord.objects.create(
        document=document,
        actor=owner,
        values=values,
        template_snapshot=snapshot,
    )

    response = client.get(reverse("export-orders"))

    assert response.status_code == 200
    assert b"<small>PO-LATE-001</small>" in response.content
    assert b"<small>Late Fields Supply</small>" in response.content
    assert (
        b'aria-label="Select PO-LATE-001 for Late Fields Supply from late-fields-order.pdf"'
        in response.content
    )


def test_export_does_not_invent_missing_order_or_supplier_metadata(client, django_user_model):
    owner = django_user_model.objects.create_user(username="missing-metadata-operator")
    client.force_login(owner)

    snapshot = {
        "name": "Internal workflow template",
        "fields": [
            {"key": "description", "label": "Description", "data_type": "text"},
        ],
    }
    values = {"description": "Parts shipment"}

    document = Document.objects.create(
        owner=owner,
        checksum=uuid4().hex,
        source_name="missing-metadata.pdf",
        status=Document.Status.APPROVED,
        template_snapshot=snapshot,
        values=values,
    )
    ApprovedRecord.objects.create(
        document=document,
        actor=owner,
        values=values,
        template_snapshot=snapshot,
    )

    response = client.get(reverse("export-orders"))

    assert response.status_code == 200
    record = response.context["documents"][0]

    assert record.order_number == ""
    assert record.supplier_name == ""
    assert record.template_name == "Internal workflow template"
    assert str(record.selection_label) == (
        "Select approved document from missing-metadata.pdf"
    )
    assert (
        b'aria-label="Select approved document from missing-metadata.pdf"'
        in response.content
    )

def test_search_approved_snapshots_across_pages(client, django_user_model):
    owner = django_user_model.objects.create_user(username="operator")
    other = django_user_model.objects.create_user(username="other")
    client.force_login(owner)
    for number in range(24):
        document = Document.objects.create(owner=other if number == 23 else owner, checksum=str(number),
                                           source_name=f"batch-{number}.pdf", status=Document.Status.APPROVED)
        values = expected(number, random.Random(number))
        values["supplier"] = "Cobalt & Maple" if number != 22 else "Fir Supply"
        ApprovedRecord.objects.create(document=document, actor=document.owner, values=values)
    url = reverse("export-orders")
    page = client.get(url, {"q": "cobalt & maple"})
    assert page.context["documents"].paginator.count == 22
    assert b"q=cobalt+%26+maple&amp;page=2" in page.content
    page_two = client.get(url, {"q": "cobalt & maple", "page": 2})
    assert len(page_two.context["documents"]) == 2
    for query in ("po-00000", "BATCH-0.PDF"):
        result = client.get(url, {"q": query})
        assert [record.document.source_name for record in result.context["documents"]] == ["batch-0.pdf"]
    filtered_url = f"{url}?q=BATCH-0.PDF"
    rejected = client.post(filtered_url)
    assert rejected.status_code == 400
    assert rejected.context["documents"].paginator.count == 1
    match = rejected.context["documents"][0]
    download = client.post(filtered_url, {"document_ids": [str(match.document_id)]})
    assert list(csv.DictReader(io.StringIO(download.content.decode()))) == [match.values]
    assert b"No approved orders match" in client.get(url, {"q": "batch-23.pdf"}).content
