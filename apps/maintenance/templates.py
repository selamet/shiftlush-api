"""Reading a firm's checklist template."""

from __future__ import annotations

from django.db.models import QuerySet

from apps.maintenance.models import ChecklistPeriod, ChecklistTemplateItem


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
