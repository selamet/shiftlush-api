"""Local development. Never used in production."""

from .base import *

DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]

CORS_ALLOWED_ORIGINS = ["http://localhost:5173"]

# Invitation and password-reset mails go to the console rather than a real
# outbox, so a developer never sends one by accident.
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# Tasks run inline when they are enqueued, so working locally needs no worker
# running. `manage.py run_scheduler --once` runs whatever is due.
TASKS = {"default": {"BACKEND": "django.tasks.backends.immediate.ImmediateBackend"}}

# F7: SMS go to an in-memory outbox, never to a provider.
SMS_PROVIDER_OVERRIDE = "fake"

# F9: e-invoices go to an in-memory integrator.
EINVOICE_PROVIDER_OVERRIDE = "fake"
