"""Reading a firm's checklist template."""

from __future__ import annotations

from uuid import UUID

from django.db import transaction
from django.db.models import QuerySet

from apps.maintenance.default_template import DEFAULT_PERIODS, DEFAULT_TEMPLATE_NAME
from apps.maintenance.models import ChecklistPeriod, ChecklistTemplate, ChecklistTemplateItem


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
        .order_by("period__months", "order", "id")
    )


def seed_default_template(company_id: UUID) -> ChecklistTemplate:
    """Give a firm the default maintenance form, once.

    Returns the firm's live template if it has one; otherwise copies the default
    (MINA's form) into the firm. Works from any context: every query names the
    company and goes through the unscoped manager, so it runs inside
    `system_context()` at registration as well as in a tenant request.
    """
    with transaction.atomic():
        existing = ChecklistTemplate.unscoped.filter(
            company_id=company_id, is_deleted=False
        ).first()
        if existing is not None:
            return existing
        template = ChecklistTemplate.unscoped.create(
            company_id=company_id, name=DEFAULT_TEMPLATE_NAME
        )
        for name, months, labels in DEFAULT_PERIODS:
            period = ChecklistPeriod.unscoped.create(
                company_id=company_id, template=template, name=name, months=months
            )
            ChecklistTemplateItem.unscoped.bulk_create(
                ChecklistTemplateItem(
                    company_id=company_id, period=period, label=label, order=position
                )
                for position, label in enumerate(labels, start=1)
            )
        return template
