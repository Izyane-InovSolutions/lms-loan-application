"""Keep-or-fix #3: the rows Node creates on its first read are created here, once, so no GET
writes. See configuration/defaults/__init__.py. Reversing it leaves the rows in place (they may
already be in use: consents name the legal versions, documents their template version)."""

from django.db import migrations


def create_default_rows(apps, schema_editor):
    from configuration.defaults import ensure_default_rows

    ensure_default_rows(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [("db", "0001_initial")]

    operations = [migrations.RunPython(create_default_rows, migrations.RunPython.noop, elidable=False)]
