"""Celery app: background work after a response (Node's afterResponse) and the scheduled jobs
(Node's daily maintenance), with Redis as the broker."""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "los.settings")


class LosCelery(Celery):
    """Every delay()/apply_async()/send_task() passes through send_task: refuse there, before
    anything is serialised, a payload naming a secret (password hash, TOTP secret, token, OTP
    code), including calls that bypass core.after.enqueue. (A before_task_publish handler
    cannot refuse: Celery logs and swallows exceptions raised by signal receivers.)"""

    def send_task(self, name, args=None, kwargs=None, **options):
        from core.task_payload import assert_safe

        assert_safe(args or (), kwargs or {}, task=name)
        return super().send_task(name, args, kwargs, **options)


app = LosCelery("los")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
