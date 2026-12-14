"""Reading a firm's checklist template."""

from __future__ import annotations

from calendar import monthrange
from datetime import date
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import QuerySet

from apps.elevators.models import Elevator
from apps.maintenance.data.default_rules import RULES
from apps.maintenance.data.default_template import DEFAULT_PERIODS, DEFAULT_TEMPLATE_NAME
from apps.maintenance.models import (
    ChecklistPeriod,
    ChecklistTemplate,
    ChecklistTemplateItem,
    MaintenanceVisit,
    VisitStatus,
)

#: The order items appear on a form: shortest period first, then the item's place.
FORM_ORDER: tuple[str, ...] = ("period__months", "order", "id")


def cumulative_items(period: ChecklistPeriod) -> QuerySet[ChecklistTemplateItem]:
    """The items a visit of this period carries: its own and every shorter one's.

    Live items of live (non-archived) periods of the same template with
    months <= period.months, in form order.
    """
    return (
        ChecklistTemplateItem.objects.filter(
            period__template_id=period.template_id,
            period__months__lte=period.months,
            period__archived_at__isnull=True,
            period__is_deleted=False,
            archived_at__isnull=True,
        )
        .select_related("period")
        .order_by(*FORM_ORDER)
    )


def _rules_for(label: str) -> dict[str, Any]:
    """F5: the default item's area and rules; none for a label not in the table."""
    rule = RULES.get(label)
    if rule is None:
        return {}
    category, requires_note, drive_types = rule
    return {"category": category, "requires_note": requires_note, "drive_types": list(drive_types)}


def seed_default_template(company_id: UUID) -> ChecklistTemplate:
    """Give a firm the default maintenance form, once.

    Returns the firm's live template if it has one; otherwise copies the default
    (MINA's form) into the firm. Works from any context: every query names the
    company and goes through the unscoped manager, so it runs inside
    `system_context()` at registration as well as in a tenant request.
    """
    existing = _live_template(company_id)
    if existing is not None:
        return existing
    try:
        # A savepoint: two first reads at once may both get here, and the
        # database's one-live-template rule lets only one of them in.
        with transaction.atomic():
            template = ChecklistTemplate.unscoped.create(
                company_id=company_id, name=DEFAULT_TEMPLATE_NAME
            )
            for name, months, labels in DEFAULT_PERIODS:
                period = ChecklistPeriod.unscoped.create(
                    company_id=company_id, template=template, name=name, months=months
                )
                ChecklistTemplateItem.unscoped.bulk_create(
                    ChecklistTemplateItem(
                        company_id=company_id,
                        period=period,
                        label=label,
                        order=position,
                        **_rules_for(label),
                    )
                    for position, label in enumerate(labels, start=1)
                )
            return template
    except IntegrityError:
        winner = _live_template(company_id)
        if winner is None:
            raise
        return winner


def _live_template(company_id: UUID) -> ChecklistTemplate | None:
    return ChecklistTemplate.unscoped.filter(company_id=company_id, is_deleted=False).first()


def live_periods(template: ChecklistTemplate) -> QuerySet[ChecklistPeriod]:
    """The template's periods a visit may be filled from, shortest first."""
    return ChecklistPeriod.objects.filter(
        template=template, archived_at__isnull=True, is_deleted=False
    ).order_by("months", "id")


def _months_before(day: date, months: int) -> date:
    index = day.year * 12 + (day.month - 1) - months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def suggest_period(
    elevator: Elevator, template: ChecklistTemplate, today: date
) -> tuple[ChecklistPeriod, bool]:
    """The period this lift's next visit most likely is, and whether it has a history.

    The longest live period P that is due. A visit covers P when its own period
    is at least as long and it happened within the last P.months months (a
    recent yearly visit did the half-yearly work too). If the lift never had
    such a visit, P is due once its first periodic visit is P.months old.
    A lift with no completed periodic visit at all gets the shortest period and
    `False`: nothing says it is due for more.
    """
    periods = list(live_periods(template))
    if not periods:
        raise ValueError("The template has no live period.")
    done = list(
        MaintenanceVisit.objects.filter(
            elevator=elevator,
            status=VisitStatus.COMPLETED,
            checklist_period__isnull=False,
        ).values_list("visit_date", "checklist_period__months")
    )
    if not done:
        return periods[0], False
    first = min(day for day, _months in done)
    for period in reversed(periods):
        since = _months_before(today, period.months)
        latest = max((day for day, months in done if months >= period.months), default=None)
        # Never done at this length: due once the lift's periodic history is
        # itself that old, not on its first monthly visit.
        if (latest if latest is not None else first) <= since:
            return period, True
    return periods[0], True
