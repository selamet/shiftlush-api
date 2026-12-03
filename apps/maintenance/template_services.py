"""Editing a firm's maintenance form: periods and items.

Spec 2026-12-03-maintenance-form-templates-design. Nothing here rewrites what a
recorded visit said: visits copy an item's label and its period's name when
they are recorded, so renaming and archiving are safe. Rows are saved one at a
time (never `QuerySet.update`) so each change is audited like any other edit.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.maintenance.models import (
    ChecklistPeriod,
    ChecklistTemplate,
    ChecklistTemplateItem,
    MaintenanceVisit,
)
from apps.maintenance.templates import live_periods
from core.error_codes import ErrorCode
from core.exceptions import RecordInUse, field_error


def live_items(period: ChecklistPeriod) -> list[ChecklistTemplateItem]:
    return list(
        ChecklistTemplateItem.objects.filter(period=period, archived_at__isnull=True).order_by(
            "order", "id"
        )
    )


@transaction.atomic
def add_period(*, template: ChecklistTemplate, name: str, months: int) -> ChecklistPeriod:
    if live_periods(template).filter(months=months).exists():
        raise field_error("months", ErrorCode.CHECKLIST_PERIOD_MONTHS_TAKEN)
    return ChecklistPeriod.objects.create(
        company_id=template.company_id, template=template, name=name, months=months
    )


@transaction.atomic
def edit_period(
    period: ChecklistPeriod, *, name: str | None = None, months: int | None = None
) -> ChecklistPeriod:
    """Rename a period, or change its length while no visit has used it."""
    changed: list[str] = []
    if name is not None and name != period.name:
        period.name = name
        changed.append("name")
    if months is not None and months != period.months:
        if MaintenanceVisit.objects.filter(checklist_period=period).exists():
            raise RecordInUse(ErrorCode.RECORD_IN_USE)
        taken = live_periods(period.template).filter(months=months).exclude(pk=period.pk)
        if period.archived_at is None and taken.exists():
            raise field_error("months", ErrorCode.CHECKLIST_PERIOD_MONTHS_TAKEN)
        period.months = months
        changed.append("months")
    if changed:
        period.save(update_fields=[*changed, "updated_at"])
    return period


@transaction.atomic
def archive_period(period: ChecklistPeriod) -> ChecklistPeriod:
    """Take a period off the form; refused while it still has live items."""
    if period.archived_at is not None:
        return period
    if ChecklistTemplateItem.objects.filter(period=period, archived_at__isnull=True).exists():
        raise RecordInUse(ErrorCode.RECORD_IN_USE)
    period.archived_at = timezone.now()
    period.save(update_fields=["archived_at", "updated_at"])
    return period


@transaction.atomic
def add_item(*, period: ChecklistPeriod, label: str) -> ChecklistTemplateItem:
    """Append an item after everything the period ever had, archived included."""
    # Serialise concurrent appends to one period (a no-op on SQLite).
    ChecklistPeriod.objects.select_for_update().get(pk=period.pk)
    last = ChecklistTemplateItem.objects.filter(period=period).aggregate(top=Max("order"))["top"]
    return ChecklistTemplateItem.objects.create(
        company_id=period.company_id, period=period, label=label, order=(last or 0) + 1
    )


@transaction.atomic
def rename_item(item: ChecklistTemplateItem, *, label: str) -> ChecklistTemplateItem:
    if label != item.label:
        item.label = label
        item.save(update_fields=["label", "updated_at"])
    return item


@transaction.atomic
def archive_item(item: ChecklistTemplateItem) -> ChecklistTemplateItem:
    if item.archived_at is None:
        item.archived_at = timezone.now()
        item.save(update_fields=["archived_at", "updated_at"])
    return item


@transaction.atomic
def reorder_items(period: ChecklistPeriod, item_ids: Sequence[UUID]) -> list[ChecklistTemplateItem]:
    """Give the period's live items the order 1..n the list names.

    The list must be exactly the live items of this period: no repeats, no
    archived item, nothing of another period (`CHECKLIST_REORDER_MISMATCH`).
    """
    ChecklistPeriod.objects.select_for_update().get(pk=period.pk)
    current = {item.pk: item for item in live_items(period)}
    if len(item_ids) != len(set(item_ids)) or set(item_ids) != set(current):
        raise field_error("item_ids", ErrorCode.CHECKLIST_REORDER_MISMATCH)
    ordered = [current[pk] for pk in item_ids]
    for position, item in enumerate(ordered, start=1):
        if item.order != position:
            item.order = position
            item.save(update_fields=["order", "updated_at"])
    return ordered
