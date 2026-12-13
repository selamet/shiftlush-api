"""Repair quotes: what the firm offers to fix, and the customer's answer.

A quote is prepared for one lift, usually from an inspection's nonconformity:
the defect the inspectorate found, which the maintenance contract does not
cover. It is sent to the customer, who approves it on a signed PDF (recorded by
the office) or in the portal. Approval turns it into work: a billable fault on
the lift, priced at the quote's amounts, which reaches the invoice draft priced
once the work is closed.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.billing.money import round_money
from core.models import CompanyOwnedModel


class QuoteStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SENT = "sent", "Sent"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Cancelled"


class QuoteDecisionChannel(models.TextChoices):
    #: The customer signed the PDF and the office recorded it.
    OFFICE = "office", "Office"
    #: The customer answered in the portal.
    PORTAL = "portal", "Portal"


class RepairQuote(CompanyOwnedModel):
    number = models.CharField(max_length=20)
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="repair_quotes"
    )
    elevator = models.ForeignKey(
        "elevators.Elevator", on_delete=models.PROTECT, related_name="repair_quotes"
    )
    nonconformity = models.ForeignKey(
        "inspections.NonConformity",
        on_delete=models.PROTECT,
        related_name="repair_quotes",
        null=True,
        blank=True,
    )
    description = models.TextField()
    # Net of VAT, like the fault's amounts they become.
    labour_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(0)]
    )
    parts_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(0)]
    )
    vat_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("20.00"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
    )
    currency = models.CharField(max_length=3, default="TRY")
    valid_until = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=QuoteStatus.choices, default=QuoteStatus.DRAFT)
    sent_at = models.DateTimeField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_via = models.CharField(max_length=20, choices=QuoteDecisionChannel.choices, blank=True)
    #: Who answered for the customer: the signer's name, or the portal account.
    decided_by_name = models.CharField(max_length=200, blank=True)
    reject_reason = models.TextField(blank=True)
    #: The work an approval opened.
    fault = models.ForeignKey(
        "faults.Fault",
        on_delete=models.PROTECT,
        related_name="repair_quotes",
        null=True,
        blank=True,
    )
    notes = models.TextField(blank=True)

    class Meta:
        db_table = "repair_quote"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=models.Q(is_deleted=False),
                name="uq_repair_quote_number",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=QuoteStatus.values),
                name="repair_quote_status_valid",
            ),
        ]
        indexes = [models.Index(fields=["company", "status"])]

    def __str__(self) -> str:
        return f"{self.number} ({self.status})"

    @property
    def subtotal(self) -> Decimal:
        return self.labour_amount + self.parts_amount

    @property
    def vat_amount(self) -> Decimal:
        return round_money(self.subtotal * self.vat_rate / Decimal("100"))

    @property
    def total(self) -> Decimal:
        return self.subtotal + self.vat_amount
