"""What needs the office today: the counts behind the office's home screen.

Each count is the length of a list the web client already has, asked with the
same filters, so a number on a card is never different from the rows its link
opens. A section the person may not read is `None`, not zero: "nothing to do"
and "not yours to see" are different answers.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django.db.models import Count, Exists, OuterRef, Q

from apps.billing.models import InvoiceDraft, InvoiceLine, InvoiceStatus
from apps.contracts.models import Contract, ContractStatus
from apps.faults.models import Fault, FaultPriority, FaultStatus
from apps.inspections.api.v1.views import _assigned_customers, due_rows
from apps.maintenance.models import (
    ChecklistResult,
    MaintenanceVisit,
    MaintenanceVisitItem,
    PlannedVisit,
    PlannedVisitStatus,
)
from apps.maintenance.services import period_of
from core.permission_catalogue import READ
from core.permissions import may

#: How far back an attention answer still waits for the office's decision.
ATTENTION_DAYS = 30
#: How far ahead a contract's end, and an inspection, is worth a card.
AHEAD_DAYS = 30

ACTIVE_FAULT = (FaultStatus.OPEN, FaultStatus.ASSIGNED, FaultStatus.ON_SITE)


def _plan(today: date) -> dict[str, Any]:
    planned = PlannedVisit.objects.filter(
        period=period_of(today), status=PlannedVisitStatus.PLANNED
    )
    counts = planned.aggregate(
        overdue=Count("id", filter=Q(due_date__lt=today)),
        unassigned=Count("id", filter=Q(technician__isnull=True)),
    )
    return {"period": period_of(today), **counts}


def _faults() -> dict[str, Any]:
    return Fault.objects.filter(status__in=ACTIVE_FAULT).aggregate(
        active=Count("id"),
        emergency=Count("id", filter=Q(priority=FaultPriority.EMERGENCY)),
        unassigned=Count("id", filter=Q(status=FaultStatus.OPEN)),
    )


def attention_without_fault(today: date) -> Any:
    """Visits of the last ATTENTION_DAYS with an attention answer and no fault opened."""
    flagged = MaintenanceVisitItem.objects.filter(
        visit=OuterRef("pk"), result=ChecklistResult.ATTENTION_NEEDED
    )
    opened = Fault.objects.filter(source_visit=OuterRef("pk"))
    return MaintenanceVisit.objects.filter(
        Exists(flagged),
        ~Exists(opened),
        visit_date__gte=today - timedelta(days=ATTENTION_DAYS),
    )


def _contracts(today: date) -> dict[str, Any]:
    return Contract.objects.aggregate(
        ending=Count(
            "id",
            filter=Q(
                status=ContractStatus.ACTIVE,
                end_date__gte=today,
                end_date__lte=today + timedelta(days=AHEAD_DAYS),
            ),
        ),
        drafts=Count("id", filter=Q(status=ContractStatus.DRAFT)),
    )


def _inspections(user: Any, today: date) -> dict[str, Any]:
    rows = due_rows(window=AHEAD_DAYS, assigned=_assigned_customers(user), today=today)
    return {
        "due": len(rows),
        "overdue": sum(1 for row in rows if row["days_left"] < 0),
    }


def _billing() -> dict[str, Any]:
    unpriced = Exists(InvoiceLine.objects.filter(draft_id=OuterRef("pk"), needs_price=True))
    drafts = InvoiceDraft.objects.filter(status=InvoiceStatus.DRAFT)
    return {"drafts": drafts.count(), "needs_price": drafts.filter(unpriced).count()}


def summary(user: Any, today: date) -> dict[str, Any]:
    def readable(resource: str) -> bool:
        return may(user, resource, READ)

    return {
        "today": today,
        "plan": _plan(today) if readable("planned_visit") else None,
        "faults": _faults() if readable("fault") else None,
        "visits": (
            {
                "attention_without_fault": attention_without_fault(today).count(),
                "since": today - timedelta(days=ATTENTION_DAYS),
            }
            if readable("maintenance_visit")
            else None
        ),
        "contracts": _contracts(today) if readable("contract") else None,
        "inspections": _inspections(user, today) if readable("inspection") else None,
        "billing": _billing() if readable("invoice") else None,
    }
