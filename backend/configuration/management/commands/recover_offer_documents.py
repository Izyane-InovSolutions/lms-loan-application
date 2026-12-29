"""Generates the offer documents an approved case is missing: the explicit recovery for cases
approved before generated files existed (or whose generation failed).

Node generated them lazily inside GET /applications/{id} and /me/applications/{id}; Django's
GETs never write (owner decision #3), so this command does it once, on purpose:

    python manage.py recover_offer_documents            # list what is missing (no changes)
    python manage.py recover_offer_documents --apply    # generate them
    python manage.py recover_offer_documents --apply --id <uuid>   # one case

It only adds what is missing: a case that already has its unsigned offer letter is left
alone, signed documents are never touched, and each case is generated under the same
database advisory lock the workflow uses (applications/offer_documents.py), so running it
twice, or while the application serves requests, makes each document once. The documents use
the case's stored figures (approved amount, tenure, repayment) and the template published
when the command runs, which is what Node's first view would have produced.
"""
from django.core.management.base import BaseCommand, CommandError

from applications.offer_documents import ensure_offer_documents, offer_documents_of
from staff.db import fetch_all, is_uuid

APPROVED_STATUSES = ("approved", "accepted", "disbursed")


def missing_offer_documents(application_id=None):
    """Approved cases without an unsigned offer letter: [{id, reference, status}]."""
    rows = fetch_all(
        "SELECT id, reference, status FROM applications WHERE status = ANY(%s)" + (" AND id = %s" if application_id else "") + " ORDER BY created_at",
        [list(APPROVED_STATUSES), *([application_id] if application_id else [])],
    )
    return [row for row in rows if not offer_documents_of(str(row["id"])).get("offer_letter", {}).get("unsigned")]


class Command(BaseCommand):
    help = "Lists (or with --apply generates) offer documents missing from approved cases. Idempotent."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Generate the missing documents (default: only list them).")
        parser.add_argument("--id", help="Only this application id.")

    def handle(self, *args, **options):
        application_id = options.get("id")
        if application_id and not is_uuid(application_id):
            raise CommandError("--id must be an application UUID.")
        missing = missing_offer_documents(application_id)
        if not missing:
            self.stdout.write("Every approved case has its offer documents.")
            return
        for row in missing:
            self.stdout.write(f"{row['reference']} ({row['status']}): offer documents missing")
        if not options["apply"]:
            self.stdout.write(f"{len(missing)} case(s) need documents. Run again with --apply to generate them.")
            return
        made = failed = 0
        for row in missing:
            try:
                documents = ensure_offer_documents(str(row["id"]))
            except Exception as error:  # noqa: BLE001 - report and carry on with the others
                failed += 1
                self.stderr.write(f"{row['reference']}: not generated ({error})")
                continue
            if documents.get("offer_letter", {}).get("unsigned"):
                made += 1
            else:
                failed += 1
                self.stderr.write(f"{row['reference']}: nothing generated (check the offer letter template)")
        self.stdout.write(f"Generated documents for {made} case(s); {failed} not generated.")
        if failed:
            raise CommandError(f"{failed} case(s) could not be generated.")
