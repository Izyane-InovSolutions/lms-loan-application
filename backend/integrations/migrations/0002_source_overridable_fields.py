"""Which fields of a category an override may replace (`overridableFields` in a source's policy).

Only adds a nullable column, so every row keeps today's meaning: null lets an override replace any field of a
category whose ownership is `local_override`. Reversing drops the column, which would let every override replace any
field again, so it is refused while a category names its fields (set `overridableFields` back to null first)."""

from django.db import migrations, models


def refuse_while_named(apps, schema_editor):
    if apps.get_model("integrations", "Source").objects.using(schema_editor.connection.alias).filter(overridable_fields__isnull=False).exists():
        raise RuntimeError("Some categories let overrides replace only the fields they name. Dropping that would let them replace any field.")


class Migration(migrations.Migration):

    dependencies = [
        ("integrations", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="source",
            name="overridable_fields",
            field=models.JSONField(
                blank=True, db_column="overridable_fields", null=True
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, refuse_while_named),
    ]
