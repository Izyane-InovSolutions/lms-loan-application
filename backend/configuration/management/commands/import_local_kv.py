"""Copies Node's file key-value store (LOS_LOCAL_KV_FILE, api/_lib/memoryKv.js) into Redis, for
the Linux deployment that ran Node without Redis. Django keeps drafts, one-time codes, locks and
rate limits only in Redis, so without this an applicant's saved draft would vanish at cut-over.

    python manage.py import_local_kv /var/lib/los/kv.json            # what would be copied
    python manage.py import_local_kv /var/lib/los/kv.json --apply    # copy it

The file is `{key: {"value": <JSON value>, "expiresAt": <epoch ms> | null}}`. Each live entry is
written exactly as Node's Redis store writes it (core.kv encoding), with its remaining time to
live; expired entries are skipped and a key Redis already holds is never overwritten. Run it with
Node stopped (DEPLOY-CUTOVER.md), so the file no longer changes; running it twice is harmless.
"""
import json
import time
from collections import Counter
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.kv import encode, kv


def prefix(key):
    return key.split(":", 1)[0] if ":" in key else key


class Command(BaseCommand):
    help = "Copy Node's LOS_LOCAL_KV_FILE store into Redis (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument("file", help="The JSON file Node used (LOS_LOCAL_KV_FILE).")
        parser.add_argument("--apply", action="store_true", help="Write to Redis; without it, only report.")

    def handle(self, *args, **options):
        path = Path(options["file"])
        try:
            entries = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise CommandError(f"No file at {path}.") from error
        except ValueError as error:
            raise CommandError(f"{path} is not JSON: {error}") from error
        if not isinstance(entries, dict):
            raise CommandError(f"{path} is not a key-value store.")
        now_ms = int(time.time() * 1000)
        live, copied = Counter(), Counter()
        expired = present = malformed = 0
        client = kv.client if options["apply"] else None
        for key, entry in entries.items():
            if not isinstance(entry, dict) or "value" not in entry:
                malformed += 1
                continue
            expires_at = entry.get("expiresAt")
            if isinstance(expires_at, (int, float)) and expires_at <= now_ms:
                expired += 1
                continue
            live[prefix(key)] += 1
            if client is None:
                continue
            ttl_ms = int(expires_at - now_ms) if isinstance(expires_at, (int, float)) else None
            if client.set(key, encode(entry["value"]), nx=True, px=ttl_ms):
                copied[prefix(key)] += 1
            else:
                present += 1
        self.stdout.write(f"{sum(live.values())} live entries ({expired} expired, {malformed} unreadable):")
        for name, count in sorted(live.items()):
            self.stdout.write(f"  {name}: {count}" + (f" (copied {copied[name]})" if options["apply"] else ""))
        if options["apply"]:
            self.stdout.write(f"Copied {sum(copied.values())}; {present} already in Redis and left alone.")
        else:
            self.stdout.write("Dry run: nothing written. Add --apply to copy.")
