"""Writes every connection's credentials again under the current ``LOS_SECRETS_KEY`` (SECURITY.md §8).

    python manage.py reencrypt_integration_secrets            # what each connection has: no changes
    python manage.py reencrypt_integration_secrets --apply    # write those under a previous key again

To change the key: set the new one as ``LOS_SECRETS_KEY`` and the old one in ``LOS_SECRETS_PREVIOUS_KEYS``,
restart the web and worker processes, run this with ``--apply``, then take the old key out. Connections keep
working throughout, because every read tries the previous keys too (integrations/credentials.py).

Only what is already stored is written again: no value changes, so nothing is taken out of service, no
configuration version goes up and no test has to be run again. Each connection is locked while it is written,
so running it twice, or while someone saves credentials, writes each one once. The audit trail gets counts,
never a value or a key. A credential no key opens is left as it is, to be entered again.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.security.secrets import SecretsKeyMissing

from ...connections import audit
from ...credentials import previous_keys, rewritten
from ...models import Connection


class Command(BaseCommand):
    help = "Lists (or with --apply writes again) integration credentials still under a previous LOS_SECRETS_KEY."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write them under the current key (default: only count them).")

    def handle(self, *args, **options):
        apply = options["apply"]
        totals = {"current": 0, "rewritten": 0, "unreadable": 0}
        try:
            for id in Connection.objects.order_by("key").values_list("id", flat=True):
                with transaction.atomic():
                    connection = Connection.objects.select_for_update().get(id=id)
                    secrets, counts = rewritten(connection.secrets)
                    if apply and counts["rewritten"]:
                        Connection.objects.filter(id=id).update(secrets=secrets)
                        audit(None, None, connection, "credentials_rewritten", rewritten=counts["rewritten"], unreadable=counts["unreadable"])
                for name in totals:
                    totals[name] += counts[name]
                self.stdout.write(f"{connection.key}: {counts['current']} under the current key, {counts['rewritten']} "
                    f"{'written again' if apply else 'under a previous key'}, {counts['unreadable']} no key opens")
        except SecretsKeyMissing:
            raise CommandError("Set LOS_SECRETS_KEY first: credentials are only ever written under it.") from None
        if totals["rewritten"] and not apply:
            self.stdout.write(f"{totals['rewritten']} credential(s) are under a previous key. Run again with --apply to write them under the current one.")
        if totals["unreadable"]:
            self.stdout.write(f"{totals['unreadable']} credential(s) can’t be opened with LOS_SECRETS_KEY{' or LOS_SECRETS_PREVIOUS_KEYS' if previous_keys() else ''}: "
                "enter them again (PUT /admin/integrations/connections/<id>/credentials).")
        if not totals["rewritten"] and not totals["unreadable"]:
            self.stdout.write("Every credential is under the current key." + (" LOS_SECRETS_PREVIOUS_KEYS can be emptied." if previous_keys() else ""))
