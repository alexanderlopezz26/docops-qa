import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.utils.translation import gettext_lazy as _


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0005_templates_and_preferences"),
    ]

    operations = [
        migrations.AlterField(
            model_name="userpreference",
            name="language",
            field=models.CharField(
                choices=[("en", _("English")), ("es", _("Español"))],
                default="en",
                max_length=2,
            ),
        ),
        migrations.AlterField(
            model_name="documenttemplate",
            name="ocr_languages",
            field=models.CharField(
                choices=[
                    ("eng", _("English")),
                    ("spa", _("Español")),
                    ("spa+eng", _("Spanish and English")),
                ],
                default="spa+eng",
                max_length=7,
            ),
        ),
        migrations.AlterField(
            model_name="templatefield",
            name="data_type",
            field=models.CharField(
                choices=[
                    ("order_number", _("Order number")),
                    ("supplier", _("Supplier")),
                    ("date", _("Date")),
                    ("currency", _("Currency")),
                    ("amount", _("Amount")),
                    ("text", _("Text")),
                    ("identifier", _("Identifier")),
                    ("number", _("Number")),
                ],
                default="text",
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="document",
            name="status",
            field=models.CharField(
                choices=[
                    ("uploaded", _("Uploaded")),
                    ("ready", _("Ready for approval")),
                    ("needs_review", _("Needs review")),
                    ("failed", _("Processing failed")),
                    ("approved", _("Approved")),
                ],
                default="uploaded",
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="document",
            name="review_state",
            field=models.CharField(
                choices=[
                    ("personal", _("Personal")),
                    ("pending", _("Awaiting independent review")),
                    ("returned", _("Returned for correction")),
                    ("completed", _("Independently approved")),
                ],
                default="personal",
                max_length=12,
            ),
        ),
    ]
