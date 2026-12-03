import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0004_confirm_stacked_evidence"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="UserPreference",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("language", models.CharField(choices=[("en", "English"), ("es", "Español")], default="en", max_length=2)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("user", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="docops_preferences", to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name="DocumentTemplate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=100)),
                ("description", models.CharField(blank=True, max_length=240)),
                ("ocr_languages", models.CharField(choices=[("eng", "English"), ("spa", "Español"), ("spa+eng", "Español e inglés")], default="spa+eng", max_length=7)),
                ("is_default", models.BooleanField(default=False)),
                ("is_active", models.BooleanField(default=True)),
                ("revision", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("owner", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="document_templates", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-is_default", "name", "id"]},
        ),
        migrations.CreateModel(
            name="TemplateField",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.SlugField(max_length=40)),
                ("label", models.CharField(max_length=80)),
                ("aliases", models.JSONField(default=list)),
                ("data_type", models.CharField(choices=[("order_number", "Order number"), ("supplier", "Supplier"), ("date", "Date"), ("currency", "Currency"), ("amount", "Amount"), ("text", "Text"), ("identifier", "Identifier"), ("number", "Number")], default="text", max_length=20)),
                ("required", models.BooleanField(default=True)),
                ("position", models.PositiveSmallIntegerField(default=0)),
                ("template", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="fields", to="documents.documenttemplate")),
            ],
            options={"ordering": ["position", "id"]},
        ),
        migrations.AddField(
            model_name="document",
            name="template",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="documents", to="documents.documenttemplate"),
        ),
        migrations.AddField(
            model_name="document",
            name="template_snapshot",
            field=models.JSONField(default=dict),
        ),
        migrations.AddField(
            model_name="extractionrun",
            name="template_snapshot",
            field=models.JSONField(default=dict),
        ),
        migrations.AddField(
            model_name="approvedrecord",
            name="template_snapshot",
            field=models.JSONField(default=dict),
        ),
        migrations.AddConstraint(
            model_name="documenttemplate",
            constraint=models.UniqueConstraint(fields=("owner", "name"), name="unique_owner_template_name"),
        ),
        migrations.AddConstraint(
            model_name="documenttemplate",
            constraint=models.UniqueConstraint(condition=models.Q(("is_default", True)), fields=("owner",), name="one_default_template_per_owner"),
        ),
        migrations.AddConstraint(
            model_name="templatefield",
            constraint=models.UniqueConstraint(fields=("template", "key"), name="unique_template_field_key"),
        ),
        migrations.AddIndex(
            model_name="document",
            index=models.Index(fields=["owner", "template", "created_at"], name="owner_template_created_idx"),
        ),
    ]
