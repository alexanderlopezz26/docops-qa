import csv
import hashlib
import io
import os
import random
import shutil
import subprocess

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import Client
from django.urls import reverse

from documents import services
from documents.domain import EXTRACTOR_VERSION, PDF_LIMIT
from documents.models import ApprovedRecord, AuditEvent, Document, ExtractionRun, RejectedUpload
from scripts.evaluate_layout import layout_pdf
from scripts.evaluate_orientation import scanned_order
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


@pytest.fixture
def bilingual_ocr():
    command = os.environ.get("DOCOPS_TESSERACT") or shutil.which("tesseract")
    if not command:
        pytest.skip("Tesseract with English and Spanish language data is required")
    result = subprocess.run([command, "--list-langs"], capture_output=True, text=True, check=True)
    installed = set(result.stdout.splitlines())
    if not {"eng", "spa"}.issubset(installed):
        pytest.skip("The default bilingual template requires eng and spa Tesseract data")


def upload(client, data, name="order.pdf", content_type="application/pdf"):
    url = reverse("api-documents")
    return client.post(url, {"pdf": SimpleUploadedFile(name, data, content_type)})


def action(client, route, pk, **body):
    return client.post(reverse(route, args=[pk]), body, content_type="application/json")


@pytest.mark.django_db
def test_aligned_reference_requires_confirmation_even_when_amounts_balance(client, operator, bilingual_ocr):
    rng = random.Random(630)
    values = expected(14002, rng)
    response = upload(client, layout_pdf(values, 0, "development", "aligned_reference", rng))
    assert response.status_code == 201
    document = response.json()
    run = ExtractionRun.objects.get(document_id=document["id"])
    assert run.evidence["tax"][0]["layout"] == "stacked"
    assert run.values == values
    assert document["status"] == "needs_review"
    assert {"field": "tax", "code": "confirm_stacked_value"} in document["issues"]
    revision = document["revision"]
    assert action(client, "api-approve", document["id"], revision=revision).status_code == 409
    assert client.get(reverse("api-export", args=[document["id"]])).status_code == 404
    assert b"OCR linked separate lines" in client.get(reverse("detail", args=[document["id"]])).content


@pytest.mark.django_db
@pytest.mark.parametrize("scenario", ("rotated", "stacked"))
def test_scan_persists_recovered_evidence_and_exports_only_after_approval(client, operator, scenario, bilingual_ocr):
    rng = random.Random(630)
    values = expected(14002, rng)
    if scenario == "rotated":
        content = scanned_order(values, 0, 90, "scan", rng)
        recovery, expected_recovery = "rotation_degrees", 270
    else:
        content = layout_pdf(values, 0, "development", "stacked", rng)
        recovery, expected_recovery = "layout", "stacked"
    response = upload(client, content)
    assert response.status_code == 201
    document = response.json()
    pk, revision = document["id"], document["revision"]
    assert document["status"] == ("needs_review" if scenario == "stacked" else "ready")
    assert client.get(reverse("api-export", args=[pk])).status_code == 404
    run = ExtractionRun.objects.get(document_id=pk)
    assert run.version == EXTRACTOR_VERSION
    assert run.values == values
    evidence = run.evidence["total"][0]
    assert (evidence["page"], evidence[recovery]) == (1, expected_recovery)
    if scenario == "stacked":
        assert action(client, "api-approve", pk, revision=revision).status_code == 409
        reviewed = action(client, "api-correct", pk, revision=revision,
                          corrections={"total": values["total"]}, reason="Checked the source page").json()
        assert reviewed["status"] == "needs_review"
        assert {"field": "total", "code": "confirm_stacked_value"} not in reviewed["issues"]
        confirmed = {entry["field"]: values[entry["field"]] for entry in reviewed["issues"]}
        reviewed = action(client, "api-correct", pk, revision=reviewed["revision"],
                          corrections=confirmed, reason="Checked the source page").json()
        assert reviewed["status"] == "ready"
        revision = reviewed["revision"]
    assert action(client, "api-approve", pk, revision=revision).json()["status"] == "approved"
    assert client.get(reverse("api-export", args=[pk])).json()["values"] == values


@pytest.mark.django_db(transaction=True)
def test_upgrade_flags_open_stacked_orders_without_changing_approved_history(client, django_user_model):
    from django.db.migrations.executor import MigrationExecutor
    from django.utils import timezone

    before = [("documents", "0003_independent_review")]
    after = [("documents", "0009_line_items_and_batches")]
    MigrationExecutor(connection).migrate(before)
    try:
        historical_apps = MigrationExecutor(connection).loader.project_state(before).apps
        OldDocument = historical_apps.get_model("documents", "Document")
        OldSourcePDF = historical_apps.get_model("documents", "SourcePDF")
        OldExtractionRun = historical_apps.get_model("documents", "ExtractionRun")
        OldAuditEvent = historical_apps.get_model("documents", "AuditEvent")
        OldApprovedRecord = historical_apps.get_model("documents", "ApprovedRecord")

        owner = django_user_model.objects.create_user(username="preparer")
        assignee = reviewer(django_user_model)
        values, content = order()
        warning = {"field": "tax", "code": "confirm_stacked_value"}
        old_documents = {}

        for name in ("open", "confirmed", "pending", "approved", "inline_corroborated"):
            document_content = content + name.encode()
            options = {}
            status = "approved" if name == "approved" else "ready"
            if name == "pending":
                options.update(
                    review_state="pending",
                    reviewer_id=assignee.pk,
                    review_assigned_at=timezone.now(),
                )
            document = OldDocument.objects.create(
                owner_id=owner.pk,
                source_name=name + ".pdf",
                checksum=hashlib.sha256(document_content).hexdigest(),
                status=status,
                values=values,
                revision=3,
                **options,
            )
            OldSourcePDF.objects.create(document=document, content=document_content)
            evidence = {
                "tax": [{"value": values["tax"], "layout": "stacked", "confidence": 98}],
            }
            if name == "inline_corroborated":
                evidence["tax"].append({"value": values["tax"], "confidence": 90})
            run = OldExtractionRun.objects.create(
                document=document,
                version="3",
                method="ocr",
                duration_ms=1,
                evidence=evidence,
                values=values,
            )
            if name == "confirmed":
                OldAuditEvent.objects.create(
                    document=document,
                    actor_id=owner.pk,
                    action="corrected",
                    details={"changes": {"tax": {"from": values["tax"], "to": values["tax"]}}},
                )
            if name == "approved":
                OldApprovedRecord.objects.create(document=document, actor_id=owner.pk, values=values)
            old_documents[name] = document.pk

        MigrationExecutor(connection).migrate(after)
        documents = {
            name: Document.objects.get(pk=pk)
            for name, pk in old_documents.items()
        }
        assert (documents["open"].status, documents["open"].revision) == ("needs_review", 4)
        assert documents["open"].issues == [warning]
        assert documents["confirmed"].issues == documents["inline_corroborated"].issues == []
        assert documents["confirmed"].revision == 3
        assert documents["approved"].status == "approved"
        assert documents["approved"].record.values == values
        assert documents["approved"].template_snapshot == {}
        pending = documents["pending"]
        assert (pending.status, pending.review_state, pending.issues) == ("ready", "pending", [warning])
        client.force_login(assignee)
        assert action(client, "api-approve", pending.pk, revision=pending.revision).status_code == 409
        returned = action(
            client,
            "api-return",
            pending.pk,
            revision=pending.revision,
            reason="Confirm the tax against the source",
        ).json()
        assert (returned["status"], returned["review_state"]) == ("needs_review", "returned")
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())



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
def test_review_links_evidence_and_keeps_draft_after_validation_error(client, operator):
    values, content = order("mixed")
    pk = upload(client, content).json()["id"]
    url = reverse("detail", args=[pk])
    page = client.get(url)
    assert b'id="source-page-1"' in page.content and b'href="#source-page-1"' in page.content
    assert b'id="source-page-2"' in page.content
    draft = {
        "action": "correct", "revision": "1", "supplier": "Verified Demo Supply",
        "total": "invalid amount", "confirm_total": "on", "confirm_supplier": "on",
        "reason": "Checked both fields",
    }
    rejected = client.post(url, draft)
    assert rejected.status_code == 400
    assert b'value="invalid amount"' in rejected.content
    assert b'name="confirm_supplier" checked' in rejected.content
    assert b'Checked both fields</textarea>' in rejected.content
    assert Document.objects.get(pk=pk).revision == 1
    draft["total"] = values["total"]
    assert client.post(url, draft).status_code == 302
    stale = client.post(url, dict(draft, supplier="Stale draft", total="bad"))
    assert stale.status_code == 409
    assert b'Stale draft' not in stale.content
    assert b'Verified Demo Supply' in stale.content


@pytest.mark.django_db
def test_failed_ocr_can_be_retried_without_losing_audit(client, operator, monkeypatch):
    expected_values, content = order("scan")
    monkeypatch.setenv("DOCOPS_TESSERACT", "/missing/docops-tesseract")
    result = upload(client, content).json()
    assert any(issue["code"] == "ocr_unavailable" for issue in result["issues"])
    monkeypatch.setattr(services, "extract", lambda _, **kwargs: {
        "values": expected_values, "method": "ocr", "duration_ms": 1, "page_count": 1,
    })
    retry = action(client, "api-process", result["id"], revision=1)
    assert retry.json()["status"] == "ready"
    assert ExtractionRun.objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_recovers_committed_upload_after_interrupted_processing(client, operator, monkeypatch):
    values, content = order()

    def interrupted(_, **kwargs):
        raise RuntimeError("Synthetic interruption")

    with monkeypatch.context() as patch:
        patch.setattr(services, "extract", interrupted)
        with pytest.raises(RuntimeError, match="Synthetic interruption"):
            upload(client, content)
    document = Document.objects.get(owner=operator)
    assert document.status == Document.Status.UPLOADED
    assert document.revision == 0
    assert not document.runs.exists()
    assert bytes(document.source.content) == content
    url = reverse("detail", args=[document.pk])
    assert b"Process PDF" in client.get(url).content
    for _ in range(2):
        assert client.post(url, {"action": "process"}).status_code == 302
    document.refresh_from_db()
    assert document.values == values
    assert document.status == Document.Status.READY
    assert document.revision == 1
    assert list(document.events.values_list("action", flat=True)) == ["uploaded", "extracted"]


@pytest.mark.django_db
def test_preview_reports_worker_io_failure_without_disclosing_details(client, operator, monkeypatch):
    pk = upload(client, order()[1]).json()["id"]
    url = reverse("preview", args=[pk, 1])

    def unavailable(*args, **kwargs):
        raise OSError("Synthetic private work path")

    with monkeypatch.context() as patch:
        patch.setattr("documents.views.run_worker", unavailable)
        failure = client.get(url)
    assert failure.status_code == 503
    assert b"Preview temporarily unavailable" in failure.content
    assert b"Synthetic private work path" not in failure.content
    assert "no-store" in failure.headers["Cache-Control"]
    assert client.get(url).headers["Content-Type"] == "image/png"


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


def reviewer(user_model, name="reviewer"):
    user = user_model.objects.create_user(username=name)
    call_command("set_reviewer", name, stdout=io.StringIO())
    return user


def details(client, pk):
    return client.get(reverse("api-document", args=[pk])).json()


@pytest.mark.django_db
def test_review_handoff_and_return(client, operator, django_user_model):
    approver = reviewer(django_user_model)
    review_client = Client()
    review_client.force_login(approver)
    expected_values, pdf = order()
    pk = upload(client, pdf).json()["id"]
    assert review_client.get(reverse("detail", args=[pk])).status_code == 404

    sent = action(client, "api-assign", pk, revision=1, reviewer=approver.username)
    assert sent.status_code == 200
    assert sent.json()["review_state"] == "pending"
    assert sent.json()["reviewer"] == approver.username
    assert action(client, "api-approve", pk, revision=2).json()["error"] == "independent_review_required"
    assert action(client, "api-correct", pk, revision=2, corrections={"supplier": "Changed"},
                  reason="Attempt during review").json()["error"] == "review_is_pending"
    assignment_list = review_client.get(reverse("api-reviews"), {"scope": "assigned"}).json()
    assert [item["id"] for item in assignment_list["results"]] == [pk]
    assert b"order.pdf" in review_client.get(reverse("assigned-reviews")).content
    assert review_client.get(reverse("preview", args=[pk, 1])).headers["Content-Type"] == "image/png"
    for route in ("source", "api-export"):
        assert review_client.get(reverse(route, args=[pk])).status_code == 404
    for route in ("api-correct", "api-process", "api-assign"):
        assert action(review_client, route, pk, revision=2).status_code == 404
    assert action(review_client, "api-return", pk, revision=2, reason=" ").status_code == 400

    returned = action(review_client, "api-return", pk, revision=2, reason="Check the supplier name.")
    assert returned.status_code == 200
    assert returned.json()["review_state"] == "returned"
    assert review_client.get(reverse("api-fields", args=[pk])).status_code == 404
    assert action(client, "api-approve", pk, revision=3).json()["error"] == "independent_review_required"
    assert client.get(reverse("api-export", args=[pk])).status_code == 404
    corrected = action(client, "api-correct", pk, revision=3,
                       corrections={"supplier": expected_values["supplier"]},
                       reason="Confirmed the name against the original purchase order.")
    assert corrected.json()["revision"] == 4
    assert action(client, "api-assign", pk, revision=4, reviewer=approver.username).status_code == 200
    assert action(review_client, "api-approve", pk, revision=2).status_code == 409
    approved = action(review_client, "api-approve", pk, revision=5)
    assert approved.json()["review_state"] == "completed"
    assert ApprovedRecord.objects.get().actor == approver
    assert client.get(reverse("api-export", args=[pk])).json()["values"] == expected_values
    assert review_client.get(reverse("api-export", args=[pk])).status_code == 404
    assert not review_client.get(reverse("api-reviews"), {"scope": "assigned"}).json()["results"]
    timeline = details(client, pk)["history"]
    assert [event["action"] for event in timeline] == [
        "uploaded", "extracted", "review_assigned", "review_returned",
        "corrected", "review_assigned", "approved",
    ]
    assert timeline[3]["actor"] == approver.username
    assert timeline[3]["details"]["reason"] == "Check the supplier name."


@pytest.mark.django_db
def test_assignment_eligibility_reassignment_and_revocation(client, operator, django_user_model):
    first = reviewer(django_user_model, "first")
    second = reviewer(django_user_model, "second")
    outsider = django_user_model.objects.create_user(username="outsider")
    call_command("set_reviewer", operator.username, stdout=io.StringIO())
    missing = upload(client, order("missing")[1]).json()
    assert action(client, "api-assign", missing["id"], revision=1, reviewer=first.username).status_code == 409
    pk = upload(client, order()[1]).json()["id"]
    for invalid in (operator.username, outsider.username, "unknown", ["first"]):
        assert action(client, "api-assign", pk, revision=1, reviewer=invalid).status_code == 400
    first.is_active = False
    first.save(update_fields=["is_active"])
    assert action(client, "api-assign", pk, revision=1, reviewer=first.username).status_code == 400
    first.is_active = True
    first.save(update_fields=["is_active"])
    assert action(client, "api-assign", pk, revision=1, reviewer=first.username).status_code == 200
    alternate = Client()
    alternate.force_login(second)
    assert alternate.get(reverse("api-document", args=[pk])).status_code == 404
    assert action(alternate, "api-return", pk, revision=2, reason="Cannot decide").status_code == 404
    former = Client()
    former.force_login(first)
    assert former.get(reverse("detail", args=[pk])).status_code == 200
    call_command("set_reviewer", first.username, revoke=True, stdout=io.StringIO())
    assert former.get(reverse("api-document", args=[pk])).status_code == 404
    assert action(former, "api-approve", pk, revision=2).status_code == 404
    assert not former.get(reverse("api-reviews"), {"scope": "assigned"}).json()["results"]

    assert action(client, "api-assign", pk, revision=2, reviewer=second.username).status_code == 200
    call_command("set_reviewer", first.username, stdout=io.StringIO())
    assert action(former, "api-approve", pk, revision=3).status_code == 404
    assert action(alternate, "api-approve", pk, revision=3).status_code == 200
    reassigned = details(client, pk)["history"][-2]
    assert reassigned["action"] == "review_reassigned"
    assert reassigned["details"] == {"previous_reviewer": "first", "reviewer": "second"}


@pytest.mark.django_db
def test_handoff_writes_require_csrf(client, operator, django_user_model):
    approver = reviewer(django_user_model)
    pk = upload(client, order()[1]).json()["id"]
    browser = Client(enforce_csrf_checks=True)
    browser.force_login(operator)
    assert action(browser, "api-assign", pk, revision=1, reviewer=approver.username).status_code == 403
    assert action(client, "api-assign", pk, revision=1, reviewer=approver.username).status_code == 200
    browser.force_login(approver)
    assert action(browser, "api-return", pk, revision=2, reason="Check the source").status_code == 403
    assert browser.post(reverse("detail", args=[pk]), {"action": "approve", "revision": 2}).status_code == 403


@pytest.mark.django_db(transaction=True)
def test_postgres_serializes_handoff_against_approval(django_user_model):
    from concurrent.futures import ThreadPoolExecutor

    from django.db import connections

    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    actor = django_user_model.objects.create_user(username="preparer")
    first = reviewer(django_user_model, "first")
    second = reviewer(django_user_model, "second")
    _, content = order()
    document, _ = services.upload(actor, SimpleUploadedFile("order.pdf", content, "application/pdf"))
    document = services.process(document, actor)
    document = services.assign_review(document, actor, document.revision, first.username)
    revision = document.revision

    def compete(operation, *args):
        try:
            return operation(document, *args).review_state
        except services.WorkflowError as error:
            return error.code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assignment = pool.submit(compete, services.assign_review, actor, revision, second.username)
        approval = pool.submit(compete, services.approve, first, revision)
        outcomes = (assignment.result(), approval.result())
    assert outcomes in {("pending", "not_found"), ("stale_revision", "completed")}
    document.refresh_from_db()
    assert document.revision == revision + 1
    assert ApprovedRecord.objects.count() == (1 if document.review_state == "completed" else 0)
