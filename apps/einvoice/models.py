"""F9: e-Fatura and e-Arsiv through the firm's own integrator.

docs/superpowers/specs/2026-12-14-f9-e-invoice-design.md. An invoice draft is
sent to the integrator, which returns the legal number; the draft is then
issued with that number (apps.billing.services.issue), so the ledger posts as
it always has.
"""

from __future__ import annotations

from django.db import models

from apps.billing.models import InvoiceDraft
from core.fields import EncryptedCharField
from core.models import CompanyOwnedModel


class Integrator(models.TextChoices):
    #: Not connected yet. Sending is refused with EINVOICE_NOT_SET_UP.
    NONE = "none", "None"


class EInvoiceKind(models.TextChoices):
    #: To a recipient registered for e-Fatura.
    E_FATURA = "e_fatura", "e-Fatura"
    #: To everyone else.
    E_ARSIV = "e_arsiv", "e-Arsiv"


class EInvoiceStatus(models.TextChoices):
    #: Handed to the integrator; GIB has not answered yet.
    SENT = "sent", "Sent"
    #: Delivered (e-Arsiv) or accepted by the recipient (e-Fatura).
    ACCEPTED = "accepted", "Accepted"
    #: Refused by the recipient or by GIB. The draft is cancelled with it.
    REJECTED = "rejected", "Rejected"
    #: Cancelled by the firm within the window.
    CANCELLED = "cancelled", "Cancelled"


class EInvoiceSettings(CompanyOwnedModel):
    integrator = models.CharField(
        max_length=20, choices=Integrator.choices, default=Integrator.NONE
    )
    username = models.CharField(max_length=100, blank=True)
    password = EncryptedCharField(max_length=255, blank=True)
    #: The firm's sender label at GIB (gonderici birim etiketi), if it has one.
    sender_alias = models.CharField(max_length=120, blank=True)

    class Meta:
        db_table = "einvoice_settings"
        constraints = [
            models.UniqueConstraint(
                fields=["company"],
                condition=models.Q(is_deleted=False),
                name="uq_einvoice_settings_company",
            )
        ]


class EInvoice(CompanyOwnedModel):
    draft = models.OneToOneField(InvoiceDraft, on_delete=models.PROTECT, related_name="einvoice")
    kind = models.CharField(max_length=10, choices=EInvoiceKind.choices)
    status = models.CharField(max_length=10, choices=EInvoiceStatus.choices)
    #: The legal invoice number the integrator gave, e.g. ABC2026000000001.
    number = models.CharField(max_length=40)
    #: The ETTN: the invoice's UUID at GIB.
    ettn = models.CharField(max_length=60)
    #: The integrator's own reference, for status, PDF and cancellation.
    provider_ref = models.CharField(max_length=120)
    sent_at = models.DateTimeField()
    #: What the recipient or GIB said, on a rejection.
    message = models.CharField(max_length=500, blank=True)

    class Meta:
        db_table = "einvoice_einvoice"
        ordering = ["-sent_at", "id"]
