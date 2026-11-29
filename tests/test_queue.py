import pytest
from django.urls import reverse
from django.utils import timezone

from documents.models import Document

pytestmark = pytest.mark.django_db
Status = Document.Status
Review = Document.ReviewState


def test_queue_filters_owner_work_by_effective_status_and_search(client, django_user_model):
    owner = django_user_model.objects.create_user(username="operator")
    other = django_user_model.objects.create_user(username="reviewer")
    client.force_login(owner)
    for number in range(27):
        Document.objects.create(
            owner=owner, checksum=str(number), source_name=f"source-{number}.pdf",
            status=Status.REVIEW, values={"supplier": "Maple & Pine", "order_number": f"PO-{number:05}"},
        )
    for number, status, review_state in (
        (30, Status.FAILED, Review.PERSONAL),
        (31, Status.REVIEW, Review.RETURNED),
        (32, Status.READY, Review.PENDING),
        (33, Status.UPLOADED, Review.PERSONAL),
    ):
        personal = review_state == Review.PERSONAL
        Document.objects.create(
            owner=owner, checksum=str(number), source_name=f"source-{number}.pdf",
            status=status, review_state=review_state, reviewer=None if personal else other,
            review_assigned_at=None if personal else timezone.now(),
            values={"supplier": "Maple & Pine"},
        )
    Document.objects.create(
        owner=other, checksum="foreign", source_name="foreign.pdf",
        status=Status.REVIEW, values={"supplier": "Maple & Pine"},
    )
    url = reverse("queue")
    response = client.get(url, {"q": "maple & pine", "status": "needs_review"})
    assert response.context["documents"].paginator.count == 27
    assert response.context["queue_counts"]["all"] == 31
    assert response.context["queue_counts"]["returned"] == 1
    assert b"q=maple+%26+pine&amp;status=needs_review&amp;page=2" in response.content
    second = client.get(url, {"q": "maple & pine", "status": "needs_review", "page": 2})
    assert [doc.source_name for doc in second.context["documents"]] == ["source-1.pdf", "source-0.pdf"]
    for status, filename in (
        ("failed", "source-30.pdf"), ("returned", "source-31.pdf"),
        ("pending", "source-32.pdf"), ("uploaded", "source-33.pdf"),
    ):
        assert [doc.source_name for doc in client.get(url, {"status": status}).context["documents"]] == [filename]
    for query in ("SOURCE-1.PDF", "po-00001"):
        assert [doc.source_name for doc in client.get(url, {"q": query}).context["documents"]] == ["source-1.pdf"]
    assert b"No documents match" in client.get(url, {"q": "foreign.pdf"}).content
    assert client.get(url, {"status": "unknown"}).context["documents"].paginator.count == 31
    api = client.get(reverse("api-documents"), {"q": "foreign.pdf", "status": "failed"})
    assert len(api.json()["results"]) == 25
