"""Editing a firm's maintenance form: periods and items.

Spec 2026-12-03-maintenance-form-templates-design. Nothing here rewrites what a
recorded visit said: visits copy an item's label and its period's name when
they are recorded, so renaming and archiving are safe. Rows are saved one at a
time (never `QuerySet.update`) so each change is audited like any other edit.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.http import Http404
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


def _lock_template(template_id: UUID) -> ChecklistTemplate:
    """Serialise the edits that must agree on the template's set of periods.

    Always taken before a period lock, so two edits cannot wait on each other.
    """
    return ChecklistTemplate.objects.select_for_update().get(pk=template_id)


def _lock_period(period_id: UUID) -> ChecklistPeriod:
    return ChecklistPeriod.objects.select_for_update().select_related("template").get(pk=period_id)


def _save_months(period: ChecklistPeriod, fields: list[str]) -> None:
    # Belt and braces: the lock keeps two requests apart, the constraint has the last word.
    try:
        with transaction.atomic():
            period.save(update_fields=[*fields, "updated_at"])
    except IntegrityError:
        raise field_error("months", ErrorCode.CHECKLIST_PERIOD_MONTHS_TAKEN) from None


@transaction.atomic
def add_period(*, template: ChecklistTemplate, name: str, months: int) -> ChecklistPeriod:
    _lock_template(template.pk)
    if live_periods(template).filter(months=months).exists():
        raise field_error("months", ErrorCode.CHECKLIST_PERIOD_MONTHS_TAKEN)
    try:
        with transaction.atomic():
            return ChecklistPeriod.objects.create(
                company_id=template.company_id, template=template, name=name, months=months
            )
    except IntegrityError:
        raise field_error("months", ErrorCode.CHECKLIST_PERIOD_MONTHS_TAKEN) from None


@transaction.atomic
def edit_period(
    period: ChecklistPeriod, *, name: str | None = None, months: int | None = None
) -> ChecklistPeriod:
    """Rename a period, or change its length while no visit has used it."""
    template = _lock_template(period.template_id)
    period = _lock_period(period.pk)
    changed: list[str] = []
    if name is not None and name != period.name:
        period.name = name
        changed.append("name")
    if months is not None and months != period.months:
        if MaintenanceVisit.objects.filter(checklist_period=period).exists():
            raise RecordInUse(ErrorCode.RECORD_IN_USE)
        taken = live_periods(template).filter(months=months).exclude(pk=period.pk)
        if period.archived_at is None and taken.exists():
            raise field_error("months", ErrorCode.CHECKLIST_PERIOD_MONTHS_TAKEN)
        period.months = months
        changed.append("months")
    if changed:
        _save_months(period, changed)
    return period


@transaction.atomic
def archive_period(period: ChecklistPeriod) -> ChecklistPeriod:
    """Take a period off the form; refused while it has live items or is the last one."""
    template = _lock_template(period.template_id)
    period = _lock_period(period.pk)
    if period.archived_at is not None:
        return period
    if ChecklistTemplateItem.objects.filter(period=period, archived_at__isnull=True).exists():
        raise RecordInUse(ErrorCode.RECORD_IN_USE)
    if not live_periods(template).exclude(pk=period.pk).exists():
        raise field_error("period", ErrorCode.CHECKLIST_LAST_PERIOD)
    period.archived_at = timezone.now()
    period.save(update_fields=["archived_at", "updated_at"])
    return period


@transaction.atomic
def add_item(*, period: ChecklistPeriod, label: str, **rules: Any) -> ChecklistTemplateItem:
    """Append an item after everything the period ever had, archived included."""
    # The period lock also serialises concurrent appends and an archive.
    period = _lock_period(period.pk)
    if period.archived_at is not None:
        raise Http404
    last = ChecklistTemplateItem.objects.filter(period=period).aggregate(top=Max("order"))["top"]
    return ChecklistTemplateItem.objects.create(
        company_id=period.company_id, period=period, label=label, order=(last or 0) + 1, **rules
    )


@transaction.atomic
def rename_item(item: ChecklistTemplateItem, *, label: str) -> ChecklistTemplateItem:
    return edit_item(item, label=label)


@transaction.atomic
def edit_item(item: ChecklistTemplateItem, **changes: Any) -> ChecklistTemplateItem:
    """The label and the F5 rules; a visit already recorded keeps what it copied."""
    changed = [name for name, value in changes.items() if getattr(item, name) != value]
    if changed:
        for name in changed:
            setattr(item, name, changes[name])
        item.save(update_fields=[*changed, "updated_at"])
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
    _lock_period(period.pk)
    current = {item.pk: item for item in live_items(period)}
    if len(item_ids) != len(set(item_ids)) or set(item_ids) != set(current):
        raise field_error("item_ids", ErrorCode.CHECKLIST_REORDER_MISMATCH)
    ordered = [current[pk] for pk in item_ids]
    for position, item in enumerate(ordered, start=1):
        if item.order != position:
            item.order = position
            item.save(update_fields=["order", "updated_at"])
    return ordered
