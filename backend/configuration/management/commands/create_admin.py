"""Creates (or re-activates) an administrator: Django's `npm run create-admin` (scripts/create-admin.js).

    python manage.py create_admin admin@example.com "Full Name"
    printf '%s' "$PASSWORD" | python manage.py create_admin admin@example.com "Full Name" --password-stdin

Asks for the password without echoing it, so it never lands in shell history. The same password
rules (12–128 characters) and hash format as Node apply. An existing account with that email
becomes an active admin with the new password, exactly as in Node.
"""
import getpass
import re
import sys

from django.core.management.base import BaseCommand, CommandError

from core.http import HttpError
from core.security.passwords import hash_password
from staff.db import execute

EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class Command(BaseCommand):
    help = "Create or re-activate an administrator (asks for the password)."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("name", nargs="*", help="Full name (default: Administrator).")
        parser.add_argument("--password-stdin", action="store_true", help="Read the password from standard input.")

    def handle(self, *args, **options):
        email = options["email"].strip().lower()
        name = " ".join(options["name"]).strip() or "Administrator"
        if not EMAIL.match(email):
            raise CommandError('Usage: python manage.py create_admin admin@example.com "Full Name"')
        password = sys.stdin.read().rstrip("\r\n") if options["password_stdin"] else getpass.getpass("Password (12+ characters): ")
        try:
            password_hash = hash_password(password)
        except HttpError as error:
            raise CommandError(error.message) from error
        execute(
            """INSERT INTO users (email, name, role, status, password_hash)
               VALUES (%s, %s, 'admin', 'active', %s)
               ON CONFLICT (email) DO UPDATE SET role = 'admin', status = 'active', password_hash = EXCLUDED.password_hash, updated_at = now()""",
            [email, name, password_hash],
        )
        self.stdout.write(f"Administrator {email} is ready to sign in.")
