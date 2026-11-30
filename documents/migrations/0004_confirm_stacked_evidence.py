from django.db import migrations
from django.db.models import OuterRef, Subquery


def flag_open_stacked_orders(apps, schema_editor):
    Document = apps.get_model("documents", "Document")
    ExtractionRun = apps.get_model("documents", "ExtractionRun")
    alias = schema_editor.connection.alias
    runs = ExtractionRun.objects.using(alias)
    latest = runs.filter(document_id=OuterRef("pk")).order_by("-id")
    documents = (
        Document.objects.using(alias)
        .filter(status__in=("ready", "needs_review"))
        .annotate(latest_run_id=Subquery(latest.values("id")[:1]))
        .filter(latest_run_id__in=runs.filter(version="3").values("id"))
    )
    for document in documents.iterator(chunk_size=200):
        run = runs.get(pk=document.latest_run_id)
        confirmed = set()
        for details in document.events.using(alias).filter(
            action="corrected", at__gt=run.created_at,
        ).values_list("details", flat=True):
            confirmed.update(details.get("changes", {}))

        additions = []
        for field, value in document.values.items():
            if field in confirmed:
                continue
            matches = [match for match in run.evidence.get(field, ()) if match["value"] == value]
            if any(match.get("layout") == "stacked" for match in matches) and not any(
                match.get("layout") != "stacked"
                and (match.get("confidence") is None or match["confidence"] >= 55)
                for match in matches
            ):
                flag = {"field": field, "code": "confirm_stacked_value"}
                if flag not in document.issues:
                    additions.append(flag)
        if additions:
            document.issues = [*document.issues, *additions]
            # A pending order keeps its assignment until the reviewer returns it.
            if document.review_state != "pending":
                document.status = "needs_review"
            document.revision += 1
            document.save(using=alias, update_fields=["issues", "status", "revision"])


class Migration(migrations.Migration):
    dependencies = [("documents", "0003_independent_review")]
    operations = [migrations.RunPython(flag_open_stacked_orders, migrations.RunPython.noop)]
