"""Replace template GET initialization/upgrades with one-time setup (#3)."""
from django.db import migrations


def prepare(apps, schema_editor):
    from configuration.templates import prepare_templates
    prepare_templates(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [("configuration", "0002_prepare_workflows")]
    operations = [migrations.RunPython(prepare, migrations.RunPython.noop)]
