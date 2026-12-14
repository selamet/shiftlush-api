"""F10: where the phone was when the work was recorded.

docs/superpowers/specs/2026-12-14-f10-location-check-in-design.md. One check-in
per visit or fault arrival, compared with the building's position. The raw
position is kept for RETENTION_DAYS, then wiped; the distance and the verdict
stay, since that is what the office acts on.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from core.models import CompanyOwnedModel


class CheckInVerdict(models.TextChoices):
    #: Within RADIUS_M of the building, allowing for the phone's accuracy.
    ON_SITE = "on_site", "On site"
    #: Further than that.
    AWAY = "away", "Away from the building"
    #: The building has no position to compare with.
    UNKNOWN = "unknown", "Building position unknown"


class CheckIn(CompanyOwnedModel):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="check_ins"
    )
    elevator = models.ForeignKey(
        "elevators.Elevator", on_delete=models.PROTECT, related_name="check_ins"
    )
    visit = models.OneToOneField(
        "maintenance.MaintenanceVisit",
        on_delete=models.CASCADE,
        related_name="check_in",
        null=True,
        blank=True,
    )
    fault = models.OneToOneField(
        "faults.Fault",
        on_delete=models.CASCADE,
        related_name="check_in",
        null=True,
        blank=True,
    )
    #: Wiped after RETENTION_DAYS (KVKK: kept no longer than it is needed).
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    #: The phone's own estimate, in metres.
    accuracy_m = models.PositiveIntegerField()
    #: To the building, in metres; none when the building has no position.
    distance_m = models.PositiveIntegerField(null=True, blank=True)
    verdict = models.CharField(max_length=10, choices=CheckInVerdict.choices)
    recorded_at = models.DateTimeField()

    class Meta:
        db_table = "check_in"
        ordering = ["-recorded_at", "id"]
        indexes = [models.Index(fields=["company", "verdict", "recorded_at"])]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(visit__isnull=False, fault__isnull=True)
                    | models.Q(visit__isnull=True, fault__isnull=False)
                ),
                name="ck_check_in_one_subject",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} {self.verdict}"
