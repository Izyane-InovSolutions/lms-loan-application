"""Perform Node's first-read workflow conversion during setup, never during a GET (#3)."""
from django.db import migrations


def prepare(apps, schema_editor):
    from workflow.versions import prepare_workflows
    prepare_workflows(schema_editor.connection, clear_cache=False)


class Migration(migrations.Migration):
    dependencies = [("configuration", "0001_default_rows")]
    operations = [migrations.RunPython(prepare, migrations.RunPython.noop)]
