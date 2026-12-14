"""The record a technician fills in for a routine monthly maintenance visit.

Not the periodic inspection module: Elevator.last_inspection_date and its
neighbours describe an independent third-party statutory inspection, a
different legal event from the company's own technician doing the monthly
visit this module covers. See the design doc for the full distinction.
"""

from __future__ import annotations

from django.db import models

from apps.elevators.models import DriveType
from apps.maintenance.data.legacy_labels import LEGACY_LABELS as LEGACY_LABELS
from apps.maintenance.data.legacy_labels import LEGACY_SECTION as LEGACY_SECTION
from core.models import CompanyOwnedModel


class VisitStatus(models.TextChoices):
    COMPLETED = "completed", "Completed"
    INCOMPLETE = "incomplete", "Incomplete"
    ACCESS_DENIED = "access_denied", "Access denied"


class ChecklistItem(models.TextChoices):
    BRAKE_SYSTEM = "brake_system", "Brake system"
    HOISTING_ROPES = "hoisting_ropes", "Hoisting ropes and cables"
    LANDING_DOORS = "landing_doors", "Landing doors and locks"
    CAR_DOOR_SAFETY_EDGE = "car_door_safety_edge", "Car door and safety edge"
    LIMIT_SWITCHES = "limit_switches", "Limit switches"
    GUIDE_RAIL_LUBRICATION = "guide_rail_lubrication", "Guide rail lubrication"
    CAR_LIGHTING = "car_lighting", "Car lighting"
    EMERGENCY_LIGHTING = "emergency_lighting", "Emergency lighting"
    EMERGENCY_ALARM_INTERCOM = "emergency_alarm_intercom", "Emergency alarm / intercom"
    CONTROL_PANEL_BUTTONS = "control_panel_buttons", "Control panel and call buttons"
    LEVELING_ACCURACY = "leveling_accuracy", "Floor leveling accuracy"
    OVERLOAD_DEVICE = "overload_device", "Overload sensor"
    AUTOMATIC_RESCUE_DEVICE = "automatic_rescue_device", "Automatic rescue device (ARD) test"
    PIT_CONDITION = "pit_condition", "Pit condition and cleanliness"
    MACHINE_ROOM_CONDITION = "machine_room_condition", "Machine room condition and ventilation"
    EARTHING_GROUNDING = "earthing_grounding", "Earthing / grounding"


#: Section a legacy (fixed-enum) answer is filed under, and the Turkish label
#: each enum value carried on screen, in enum order (order = position, 1-based).
class ChecklistResult(models.TextChoices):
    OK = "ok", "OK"
    ATTENTION_NEEDED = "attention_needed", "Attention needed"
    NOT_APPLICABLE = "not_applicable", "Not applicable"


class SignatureStatus(models.TextChoices):
    """Whether the building signed for the visit, or why not (visit signature)."""

    SIGNED = "signed", "Signed"
    NOT_PRESENT = "not_present", "Nobody from the building was there"
    DECLINED = "declined", "Declined to sign"


class SignerRole(models.TextChoices):
    MANAGER = "manager", "Manager"
    CARETAKER = "caretaker", "Caretaker"
    STAFF = "staff", "Building staff"
    OTHER = "other", "Other"


class MaintenanceVisit(CompanyOwnedModel):
    elevator = models.ForeignKey(
        "elevators.Elevator", on_delete=models.PROTECT, related_name="maintenance_visits"
    )
    contract = models.ForeignKey(
        "contracts.Contract", on_delete=models.PROTECT, related_name="maintenance_visits"
    )
    technician = models.ForeignKey(
        "users.User", on_delete=models.PROTECT, related_name="maintenance_visits_performed"
    )
    visit_date = models.DateField()
    status = models.CharField(max_length=20, choices=VisitStatus.choices)
    status_note = models.TextField(blank=True)
    work_notes = models.TextField(blank=True)
    # Free text: nothing today queries which parts were used across the
    # fleet. A dedicated parts/inventory model is not built until something
    # does (YAGNI) - see the design doc.
    parts_replaced = models.TextField(blank=True)

    # The building's acknowledgement (spec 2026-10-22-visit-signature-design):
    # who signed and when, or why nobody did. Blank on visits recorded before
    # it existed. The image is an Attachment of category "signature".
    signature_status = models.CharField(max_length=20, choices=SignatureStatus.choices, blank=True)
    signer_name = models.CharField(max_length=100, blank=True)
    signer_role = models.CharField(max_length=20, choices=SignerRole.choices, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    # Set when an owner or admin edits a signed visit, and never cleared: the
    # building signed for what the visit said then.
    amended_after_signature = models.BooleanField(default=False)

    # The form this visit was filled from (spec 2026-12-03-maintenance-form-
    # templates-design). `period_name` is a copy: renaming the period later
    # must not rewrite what the visit said.
    checklist_period = models.ForeignKey(
        "ChecklistPeriod",
        on_delete=models.PROTECT,
        related_name="visits",
        null=True,
        blank=True,
    )
    period_name = models.CharField(max_length=60, blank=True)
    started_at = models.TimeField(null=True, blank=True)
    finished_at = models.TimeField(null=True, blank=True)
    risk_notes = models.TextField(blank=True)
    # The lift's details as the technician found them on the form.
    drive_type = models.CharField(max_length=32, choices=DriveType.choices, blank=True)
    serial_number = models.CharField(max_length=100, blank=True)
    technician_signature_status = models.CharField(
        max_length=20, choices=[("signed", "Signed")], blank=True
    )
    # F3: what the building thought of the visit, given with the signature.
    # Both optional; a rating is 1 to 5.
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    rating_comment = models.TextField(max_length=1000, blank=True)

    class Meta:
        db_table = "maintenance_visit"
        ordering = ["-visit_date", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=VisitStatus.values),
                name="maintenance_visit_status_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(rating__isnull=True) | models.Q(rating__gte=1, rating__lte=5),
                name="maintenance_visit_rating_range",
            ),
            models.CheckConstraint(
                condition=models.Q(signature_status__in=[*SignatureStatus.values, ""]),
                name="maintenance_visit_signature_status_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(signer_role__in=[*SignerRole.values, ""]),
                name="maintenance_visit_signer_role_valid",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(started_at__isnull=True)
                    | models.Q(finished_at__isnull=True)
                    | models.Q(finished_at__gte=models.F("started_at"))
                ),
                name="maintenance_visit_times_ordered",
            ),
        ]
        indexes = [
            models.Index(fields=["elevator", "-visit_date"]),
            models.Index(fields=["company", "status"]),
        ]

    def __str__(self) -> str:
        return f"{self.elevator_id} / {self.visit_date}"


class MaintenanceVisitItem(CompanyOwnedModel):
    visit = models.ForeignKey(MaintenanceVisit, on_delete=models.PROTECT, related_name="items")
    # Legacy answers (fixed enum) set `item`; answers to a firm's own form set
    # `template_item`. Exactly one of the two, by constraint.
    item = models.CharField(max_length=32, choices=ChecklistItem.choices, blank=True)
    template_item = models.ForeignKey(
        "ChecklistTemplateItem",
        on_delete=models.PROTECT,
        related_name="answers",
        null=True,
        blank=True,
    )
    # A copy of the question as it read when answered, so editing or archiving
    # the template never rewrites a past visit.
    label = models.CharField(max_length=200, blank=True)
    section = models.CharField(max_length=60, blank=True)
    order = models.PositiveIntegerField(default=0)
    result = models.CharField(max_length=20, choices=ChecklistResult.choices)
    note = models.TextField(blank=True)

    class Meta:
        db_table = "maintenance_visit_item"
        ordering = ["visit_id", "order", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["visit", "item"],
                condition=models.Q(is_deleted=False) & ~models.Q(item=""),
                name="uq_maintenance_visit_item",
            ),
            models.UniqueConstraint(
                fields=["visit", "template_item"],
                condition=models.Q(is_deleted=False, template_item__isnull=False),
                name="uq_maintenance_visit_template_item",
            ),
            models.CheckConstraint(
                condition=models.Q(item__in=[*ChecklistItem.values, ""]),
                name="maintenance_visit_item_valid",
            ),
            models.CheckConstraint(
                condition=(
                    (~models.Q(item="") & models.Q(template_item__isnull=True))
                    | (models.Q(item="") & models.Q(template_item__isnull=False))
                ),
                name="maintenance_visit_item_one_source",
            ),
            models.CheckConstraint(
                condition=models.Q(result__in=ChecklistResult.values),
                name="maintenance_visit_item_result_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.visit_id} / {self.item}"


class PlannedVisitStatus(models.TextChoices):
    PLANNED = "planned", "Planned"
    DONE = "done", "Done"
    CANCELLED = "cancelled", "Cancelled"


class PlannedVisit(CompanyOwnedModel):
    """One lift's maintenance visit for one month — the plan, not the record.

    M3: docs/superpowers/specs/2026-10-20-m3-maintenance-planning-design.md.
    The daily `plan_maintenance` job creates these for this month and next; a
    recorded MaintenanceVisit closes one (apps.maintenance.services). Rows a
    person has edited are marked so the job never overwrites or cancels them.
    """

    elevator = models.ForeignKey(
        "elevators.Elevator", on_delete=models.PROTECT, related_name="planned_visits"
    )
    # "YYYY-MM". A string rather than the first of the month so the API filter
    # and the unique key read the way the screen says it: "Ekim 2026".
    period = models.CharField(max_length=7)
    due_date = models.DateField()
    planned_date = models.DateField(null=True, blank=True)
    technician = models.ForeignKey(
        "users.User",
        on_delete=models.PROTECT,
        related_name="planned_visits",
        null=True,
        blank=True,
    )
    status = models.CharField(
        max_length=20, choices=PlannedVisitStatus.choices, default=PlannedVisitStatus.PLANNED
    )
    # The visit that closed the row when `done`; while `planned`, the latest
    # attempt (incomplete, access denied), so the plan can say "tried, not done".
    visit = models.ForeignKey(
        MaintenanceVisit,
        on_delete=models.PROTECT,
        related_name="planned_visits",
        null=True,
        blank=True,
    )
    manually_edited = models.BooleanField(default=False)

    class Meta:
        db_table = "planned_visit"
        ordering = ["period", "due_date", "id"]
        constraints = [
            # A 30-day maximum interval makes one visit a month the obligation;
            # a second row for the same lift and month would be planned twice.
            models.UniqueConstraint(
                fields=["elevator", "period"],
                condition=models.Q(is_deleted=False),
                name="uq_planned_visit_per_month",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=PlannedVisitStatus.values),
                name="planned_visit_status_valid",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "period", "status"]),
            models.Index(fields=["technician", "period"]),
        ]

    def __str__(self) -> str:
        return f"{self.elevator_id} / {self.period}"


class ChecklistTemplate(CompanyOwnedModel):
    """A firm's own maintenance form: periods of ordered items.

    Spec 2026-12-03-maintenance-form-templates-design. One live template per
    company; the periods below it (Aylik = 1 month, 6 Aylik = 6, ...) hold the
    items, and a visit of N months also carries every shorter period's items.
    """

    name = models.CharField(max_length=100)

    class Meta:
        db_table = "checklist_template"
        constraints = [
            models.UniqueConstraint(
                fields=["company"],
                condition=models.Q(is_deleted=False),
                name="uq_checklist_template_company",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class ChecklistPeriod(CompanyOwnedModel):
    template = models.ForeignKey(
        ChecklistTemplate, on_delete=models.PROTECT, related_name="periods"
    )
    name = models.CharField(max_length=60)
    months = models.PositiveSmallIntegerField()
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "checklist_period"
        ordering = ["months", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["template", "months"],
                condition=models.Q(is_deleted=False, archived_at__isnull=True),
                name="uq_checklist_period_months",
            ),
            models.CheckConstraint(
                condition=models.Q(months__gte=1, months__lte=60),
                name="checklist_period_months_valid",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class ChecklistTemplateItem(CompanyOwnedModel):
    period = models.ForeignKey(ChecklistPeriod, on_delete=models.PROTECT, related_name="items")
    label = models.CharField(max_length=200)
    order = models.PositiveIntegerField()
    archived_at = models.DateTimeField(null=True, blank=True)
    # F5 (spec 2026-12-14-f5-configurable-checklists-design): the area of the
    # lift the item is about (machine room, car, shaft, ...), which the form and
    # the visit group by; whether an "attention needed" answer must say why;
    # and the drive types it applies to, none meaning every lift.
    category = models.CharField(max_length=60, blank=True)
    requires_note = models.BooleanField(default=False)
    drive_types = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = "checklist_template_item"
        ordering = ["period__months", "order", "id"]

    def __str__(self) -> str:
        return self.label
