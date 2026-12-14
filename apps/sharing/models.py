"""F3: a public, unguessable, revocable link to one signed document.

docs/superpowers/specs/2026-12-14-f3-documents-and-links-design.md. A link opens
the visit's maintenance form or the fault's service report read-only, with no
login, until it expires or the office revokes it.
"""

from __future__ import annotations

from django.db import models

from core.models import CompanyOwnedModel


class DocumentKind(models.TextChoices):
    VISIT = "visit", "Maintenance visit form"
    FAULT = "fault", "Fault service report"


class DocumentLink(CompanyOwnedModel):
    kind = models.CharField(max_length=10, choices=DocumentKind.choices)
    visit = models.ForeignKey(
        "maintenance.MaintenanceVisit",
        on_delete=models.CASCADE,
        related_name="document_links",
        null=True,
        blank=True,
    )
    fault = models.ForeignKey(
        "faults.Fault",
        on_delete=models.CASCADE,
        related_name="document_links",
        null=True,
        blank=True,
    )
    #: Whose document it is, copied from the record, so a technician's view of
    #: links narrows to their customers like everything else.
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.CASCADE, related_name="document_links"
    )
    token = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "sharing_document_link"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(kind=DocumentKind.VISIT, visit__isnull=False, fault__isnull=True)
                    | models.Q(kind=DocumentKind.FAULT, fault__isnull=False, visit__isnull=True)
                ),
                name="sharing_document_link_one_record",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.pk}"
