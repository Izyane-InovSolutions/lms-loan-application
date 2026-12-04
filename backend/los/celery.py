"""Celery app: background work after a response (Node's afterResponse) and the scheduled jobs
(Node's daily maintenance), with Redis as the broker."""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "los.settings")

app = Celery("los")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
