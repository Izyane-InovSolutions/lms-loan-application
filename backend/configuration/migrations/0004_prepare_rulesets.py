"""Move the legacy credit-policy minimum upgrade out of GET requests (#3)."""
from django.db import migrations


def prepare(apps, schema_editor):
    from applications.rulesets import prepare_rulesets
    prepare_rulesets(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [("configuration", "0003_prepare_templates")]
    operations = [migrations.RunPython(prepare, migrations.RunPython.noop)]
