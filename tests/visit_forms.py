"""A completed visit is recorded on the firm's form (GH-169, decision 7).

Tests that create a completed visit through the API spread `monthly_form(...)`
into the request body: the firm's live monthly (Aylik) period, a
`template_loaded_at` of now, and an answer to every item of it.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.utils import timezone

from apps.maintenance.models import ChecklistPeriod, ChecklistResult
from apps.maintenance.templates import cumulative_items
from core.context import company_context


def _company_id(company: Any) -> UUID:
    return company if isinstance(company, UUID) else company.id


def monthly_period(company: Any) -> ChecklistPeriod:
    with company_context(_company_id(company)):
        return ChecklistPeriod.objects.filter(archived_at__isnull=True).order_by("months")[0]


def monthly_form(
    company: Any, count: int | None = None, *, signed: bool = True, **answer: Any
) -> dict[str, Any]:
    """Request fields for the firm's shortest period, answered `ok` (or as `answer` says).

    `count` answers only the first items; `signed` marks the technician's
    signature, which the technician named on a completed visit owes when they
    record it themselves (decision 1).
    """
    period = monthly_period(company)
    with company_context(_company_id(company)):
        items = list(cumulative_items(period))[:count]
    form: dict[str, Any] = {
        "checklist_period": str(period.pk),
        "template_loaded_at": timezone.now().isoformat(),
        "items": [
            {"template_item": str(item.pk), "result": ChecklistResult.OK, **answer}
            for item in items
        ],
    }
    if signed:
        form["technician_signature_status"] = "signed"
    return form
