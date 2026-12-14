from __future__ import annotations

from django.tasks import task

from apps.messaging import services


@task
def send_sms(message_id: str) -> None:
    """One SMS to the provider. Takes the id: the queue stores JSON."""
    services.deliver(message_id)
