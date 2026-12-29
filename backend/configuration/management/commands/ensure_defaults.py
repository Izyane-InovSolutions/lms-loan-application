from django.core.management.base import BaseCommand
from django.db import connection

from configuration.defaults import ensure_default_rows


class Command(BaseCommand):
    help = "Creates any missing default rows (legal placeholders, templates, credit rules, workflow v1). Idempotent."

    def handle(self, *args, **options):
        created = ensure_default_rows(connection)
        from workflow.versions import prepare_workflows
        prepare_workflows(connection)
        from configuration.templates import prepare_templates
        prepare_templates(connection)
        from applications.rulesets import prepare_rulesets
        prepare_rulesets(connection)
        self.stdout.write(", ".join(created) if created else "Nothing to create.")
