"""F11: installation and modernisation projects.

docs/superpowers/specs/2026-12-14-f11-installation-projects-design.md. A project
walks through STAGES in order; each stage is a step with its dates and the
person on it. Its payment schedule posts to the customer's account (F0) as each
instalment falls due. Handover turns it into an Elevator.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from core.models import CompanyOwnedModel


class ProjectKind(models.TextChoices):
    INSTALLATION = "installation", "New installation"
    MODERNISATION = "modernisation", "Modernisation"


class ProjectStage(models.TextChoices):
    QUOTE = "quote", "Quote"
    CONTRACT = "contract", "Contract"
    DESIGN = "design", "Design and permit"
    MANUFACTURE = "manufacture", "Manufacture and order"
    INSTALLATION = "installation", "Installation"
    TESTING = "testing", "Testing and CE"
    HANDOVER = "handover", "Handover"


#: The order a project walks through.
STAGES: tuple[str, ...] = tuple(ProjectStage.values)


class ProjectStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    HANDED_OVER = "handed_over", "Handed over"
    CANCELLED = "cancelled", "Cancelled"


class Project(CompanyOwnedModel):
    customer = models.ForeignKey(
        "customers.Customer", on_delete=models.PROTECT, related_name="projects"
    )
    building = models.ForeignKey(
        "properties.Building", on_delete=models.PROTECT, related_name="projects"
    )
    kind = models.CharField(max_length=16, choices=ProjectKind.choices)
    title = models.CharField(max_length=150)
    stage = models.CharField(
        max_length=16, choices=ProjectStage.choices, default=ProjectStage.QUOTE
    )
    status = models.CharField(
        max_length=16, choices=ProjectStatus.choices, default=ProjectStatus.ACTIVE
    )
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="managed_projects",
        null=True,
        blank=True,
    )
    currency = models.CharField(max_length=3, default="TRY")
    #: The agreed price, VAT included: what the instalments add up to.
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    planned_handover = models.DateField(null=True, blank=True)
    handed_over_on = models.DateField(null=True, blank=True)
    #: The lift the project delivered, from handover on. A modernisation may
    #: name the existing lift from the start.
    elevator = models.ForeignKey(
        "elevators.Elevator",
        on_delete=models.PROTECT,
        related_name="projects",
        null=True,
        blank=True,
    )
    notes = models.TextField(blank=True)
    cancel_reason = models.CharField(max_length=500, blank=True)

    class Meta:
        db_table = "project"
        ordering = ["-created_at", "id"]

    def __str__(self) -> str:
        return self.title


class ProjectStep(CompanyOwnedModel):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="steps")
    stage = models.CharField(max_length=16, choices=ProjectStage.choices)
    position = models.PositiveSmallIntegerField()
    planned_on = models.DateField(null=True, blank=True)
    done_on = models.DateField(null=True, blank=True)
    responsible = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="project_steps",
        null=True,
        blank=True,
    )
    note = models.TextField(blank=True)

    class Meta:
        db_table = "project_step"
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(fields=["project", "stage"], name="uq_project_step_stage"),
        ]


class ProjectInstalment(CompanyOwnedModel):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="instalments")
    label = models.CharField(max_length=100)
    due_date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    #: Set when the instalment posted to the customer's account.
    posted_on = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "project_instalment"
        ordering = ["due_date", "id"]
