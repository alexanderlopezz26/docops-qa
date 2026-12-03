from django.db import migrations, models
from django.utils.translation import gettext_lazy as _


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0006_localized_choice_labels"),
    ]

    operations = [
        migrations.AddField(
            model_name="documenttemplate",
            name="date_order",
            field=models.CharField(
                choices=[
                    ("auto", _("Detect when unambiguous")),
                    ("dmy", _("Day / month / year")),
                    ("mdy", _("Month / day / year")),
                    ("ymd", _("Year / month / day")),
                ],
                default="auto",
                max_length=4,
            ),
        ),
    ]
