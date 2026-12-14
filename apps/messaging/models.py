"""SMS (F7): the firm's provider account, its switches, and every message sent.

The firm brings its own provider account (Netgsm for now) and sender name, so
it pays the provider directly and the messages carry its own name. Nothing is
sent until the firm turns an event on.
"""

from __future__ import annotations

from django.db import models

from core.fields import EncryptedCharField
from core.models import CompanyOwnedModel


class Provider(models.TextChoices):
    NONE = "none", "None"
    NETGSM = "netgsm", "Netgsm"


class SmsEvent(models.TextChoices):
    VISIT_DONE = "visit_done", "Visit done"
    FAULT_RECEIVED = "fault_received", "Fault received"
    FAULT_ASSIGNED = "fault_assigned", "Fault assigned"
    FAULT_RESOLVED = "fault_resolved", "Fault resolved"
    BULK_SERVICE = "bulk_service", "Bulk, service"
    BULK_COMMERCIAL = "bulk_commercial", "Bulk, commercial"
    TEST = "test", "Test"


AUTOMATIC_EVENTS = [
    SmsEvent.VISIT_DONE,
    SmsEvent.FAULT_RECEIVED,
    SmsEvent.FAULT_ASSIGNED,
    SmsEvent.FAULT_RESOLVED,
]


class SmsStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    SENT = "sent", "Sent"
    FAILED = "failed", "Failed"


class MessagingSettings(CompanyOwnedModel):
    """One per firm, made on first read."""

    provider = models.CharField(max_length=16, choices=Provider.choices, default=Provider.NONE)
    username = models.CharField(max_length=60, blank=True)
    password = EncryptedCharField(max_length=255, blank=True)
    sender = models.CharField(
        max_length=11, blank=True, help_text="The approved sender name (baslik)."
    )
    #: Appended to every commercial message: the opt-out line (IYS ret) the
    #: firm's provider assigned to it, e.g. "B001 ... RET yaz 3757'ye gonder".
    opt_out_text = models.CharField(max_length=80, blank=True)
    #: Event -> on. Every event is off until the firm turns it on.
    enabled = models.JSONField(default=dict, blank=True)
    #: Event -> the firm's own wording; absent means the default.
    templates = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "messaging_settings"
        constraints = [
            models.UniqueConstraint(
                fields=["company"],
                condition=models.Q(is_deleted=False),
                name="uq_messaging_settings_company",
            )
        ]

    def is_on(self, event: str) -> bool:
        return self.provider != Provider.NONE and bool(self.enabled.get(event))


class SmsMessage(CompanyOwnedModel):
    phone = models.CharField(max_length=16, help_text="905XXXXXXXXX")
    text = models.TextField()
    event = models.CharField(max_length=24, choices=SmsEvent.choices)
    status = models.CharField(max_length=10, choices=SmsStatus.choices, default=SmsStatus.QUEUED)
    provider_ref = models.CharField(max_length=60, blank=True)
    error = models.CharField(max_length=300, blank=True)
    subject_type = models.CharField(max_length=32, blank=True)
    subject_id = models.UUIDField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "sms_message"
        ordering = ["-created_at", "id"]
        indexes = [models.Index(fields=["company", "created_at"], name="sms_company_created_idx")]
