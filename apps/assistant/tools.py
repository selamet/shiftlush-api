"""F12: the read-only tools the assistant answers from.

Every tool reads the asking user's firm only, narrowed the way the app narrows
it for them (a scoped user sees their assigned customers), and is offered only
when the user's role may read what it returns. Nothing here writes.

Each record a tool returns carries a source key ("S1", "S2", ...). The model
cites those keys; the API hands the cited records back with the answer so the
app can link to them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import Q, QuerySet

from apps.customers.models import Customer
from apps.faults.models import Fault, FaultStatus
from apps.ledger.balances import with_balance
from apps.ledger.models import Account
from apps.maintenance.models import MaintenanceVisit, PlannedVisit, PlannedVisitStatus
from apps.users.models import User
from core.permissions import READ, may, may_see_balances
from core.scheduling import local_today
from core.text import normalize

#: The most rows one tool call returns. The model is told when a list was cut.
ROW_LIMIT = 25

OPEN_FAULT = [FaultStatus.OPEN, FaultStatus.ASSIGNED, FaultStatus.ON_SITE]


@dataclass
class Sources:
    """The records the tools have shown the model in one question, by key."""

    records: dict[str, dict[str, Any]] = field(default_factory=dict)

    def add(self, kind: str, pk: Any, label: str) -> str:
        for key, record in self.records.items():
            if record["type"] == kind and record["id"] == str(pk):
                return key
        key = f"S{len(self.records) + 1}"
        self.records[key] = {"key": key, "type": kind, "id": str(pk), "label": label}
        return key

    def cited(self, text: str) -> list[dict[str, Any]]:
        return [record for key, record in self.records.items() if f"[{key}]" in text]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    properties: dict[str, Any]
    run: Callable[[User, Sources, dict[str, Any]], dict[str, Any]]
    allowed: Callable[[User], bool]

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": self.properties,
                "required": list(self.properties),
                "additionalProperties": False,
            },
        }


def _scoped(queryset: QuerySet[Any], user: User, customer_path: str) -> QuerySet[Any]:
    rows = queryset.filter(company_id=user.company_id, is_deleted=False)
    if getattr(user, "is_scoped", False):
        assigned = user.customer_assignments.values_list("customer_id", flat=True)
        rows = rows.filter(**{f"{customer_path}__in": list(assigned)})
    return rows


def _person(user: User | None) -> str | None:
    return user.full_name if user is not None else None


def _date(value: str | None, default: date) -> date:
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError:
        return default


def _technician_filter(name: str | None, path: str) -> Q:
    if not name:
        return Q()
    words = normalize(name).split()
    query = Q()
    for word in words:
        query &= Q(**{f"{path}__first_name__icontains": word}) | Q(
            **{f"{path}__last_name__icontains": word}
        )
    return query


def _fault_row(fault: Fault, sources: Sources) -> dict[str, Any]:
    building = fault.elevator.building
    return {
        "source": sources.add("fault", fault.pk, fault.reference),
        "reference": fault.reference,
        "status": fault.status,
        "priority": fault.priority,
        "description": fault.description[:300],
        "building": building.name,
        "customer": building.customer.legal_name,
        "technician": _person(fault.technician),
        "reported_at": fault.reported_at.isoformat(),
    }


def _faults(queryset: QuerySet[Fault], user: User) -> QuerySet[Fault]:
    return _scoped(queryset, user, "elevator__building__customer").select_related(
        "elevator__building__customer", "technician"
    )


# Tools ---------------------------------------------------------------------


def today_summary(user: User, sources: Sources, args: dict[str, Any]) -> dict[str, Any]:
    today = local_today()
    summary: dict[str, Any] = {"date": today.isoformat()}
    if may(user, "fault", READ):
        open_faults = _faults(Fault.objects.filter(status__in=OPEN_FAULT), user)
        summary["open_faults"] = open_faults.count()
        summary["unassigned_faults"] = open_faults.filter(technician__isnull=True).count()
        summary["faults_reported_today"] = _faults(
            Fault.objects.filter(reported_at__date=today), user
        ).count()
    if may(user, "planned_visit", READ):
        planned = _scoped(
            PlannedVisit.objects.filter(status=PlannedVisitStatus.PLANNED),
            user,
            "elevator__building__customer",
        )
        summary["maintenance_planned_today"] = planned.filter(planned_date=today).count()
        summary["maintenance_overdue"] = planned.filter(due_date__lt=today).count()
    if may(user, "maintenance_visit", READ):
        summary["maintenance_done_today"] = _scoped(
            MaintenanceVisit.objects.filter(visit_date=today),
            user,
            "elevator__building__customer",
        ).count()
    return summary


def list_faults(user: User, sources: Sources, args: dict[str, Any]) -> dict[str, Any]:
    status = args.get("status") or "open"
    rows = Fault.objects.filter(status__in=OPEN_FAULT if status == "open" else [status]).filter(
        _technician_filter(args.get("technician_name"), "technician")
    )
    rows = _faults(rows, user).order_by("-reported_at", "id")
    found = list(rows[: ROW_LIMIT + 1])
    return {
        "faults": [_fault_row(fault, sources) for fault in found[:ROW_LIMIT]],
        "more_not_shown": len(found) > ROW_LIMIT,
    }


def find_customer(user: User, sources: Sources, args: dict[str, Any]) -> dict[str, Any]:
    words = normalize(args.get("name") or "").split()
    rows = _scoped(Customer.objects.all(), user, "pk")
    for word in words:
        rows = rows.filter(legal_name_normalized__icontains=word)
    found = list(rows.order_by("legal_name", "id")[: ROW_LIMIT + 1])
    return {
        "customers": [
            {
                "source": sources.add("customer", customer.pk, customer.legal_name),
                "customer_id": str(customer.pk),
                "name": customer.legal_name,
            }
            for customer in found[:ROW_LIMIT]
        ],
        "more_not_shown": len(found) > ROW_LIMIT,
    }


def customer_balance(user: User, sources: Sources, args: dict[str, Any]) -> dict[str, Any]:
    customer = (
        _scoped(Customer.objects.all(), user, "pk").filter(pk=args.get("customer_id")).first()
        if _is_uuid(args.get("customer_id"))
        else None
    )
    if customer is None:
        return {"error": "No such customer. Look it up with find_customer first."}
    accounts = with_balance(
        Account.objects.filter(company_id=customer.company_id, customer=customer, is_deleted=False)
    )
    return {
        "source": sources.add("customer", customer.pk, customer.legal_name),
        "customer": customer.legal_name,
        "balances": [
            {
                "currency": account.currency,
                "balance": str(getattr(account, "balance", None) or Decimal("0")),
            }
            for account in accounts.order_by("currency", "id")
        ],
        "meaning": "A positive balance is what the customer owes the firm.",
    }


def planned_maintenance(user: User, sources: Sources, args: dict[str, Any]) -> dict[str, Any]:
    today = local_today()
    start = _date(args.get("date_from"), today - timedelta(days=today.weekday()))
    end = _date(args.get("date_to"), start + timedelta(days=6))
    rows = _scoped(
        PlannedVisit.objects.filter(
            status=PlannedVisitStatus.PLANNED,
        ).filter(
            Q(planned_date__range=(start, end))
            | Q(planned_date__isnull=True, due_date__range=(start, end))
        ),
        user,
        "elevator__building__customer",
    ).filter(_technician_filter(args.get("technician_name"), "technician"))
    rows = rows.select_related("elevator__building__customer", "technician").order_by(
        "planned_date", "due_date", "id"
    )
    found = list(rows[: ROW_LIMIT + 1])
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "visits": [
            {
                "source": sources.add(
                    "planned_visit",
                    visit.pk,
                    f"{visit.elevator.building.name} {visit.period}",
                ),
                "building": visit.elevator.building.name,
                "customer": visit.elevator.building.customer.legal_name,
                "planned_date": visit.planned_date.isoformat() if visit.planned_date else None,
                "due_date": visit.due_date.isoformat(),
                "technician": _person(visit.technician),
            }
            for visit in found[:ROW_LIMIT]
        ],
        "more_not_shown": len(found) > ROW_LIMIT,
    }


def _is_uuid(value: Any) -> bool:
    from uuid import UUID

    try:
        UUID(str(value))
    except ValueError:
        return False
    return True


_NULLABLE_STRING = {"type": ["string", "null"]}

TOOLS = [
    Tool(
        name="today_summary",
        description=(
            "Counts for today: open and unassigned faults, faults reported today, "
            "maintenance planned, overdue and done today."
        ),
        properties={},
        run=today_summary,
        allowed=lambda user: may(user, "fault", READ) or may(user, "planned_visit", READ),
    ),
    Tool(
        name="list_faults",
        description=(
            "Faults, newest first. status is 'open' (open, assigned or on site) or one "
            "of assigned, on_site, resolved, closed, cancelled. technician_name narrows "
            "to a technician."
        ),
        properties={
            "status": {
                "type": ["string", "null"],
                "enum": [
                    "open",
                    "assigned",
                    "on_site",
                    "resolved",
                    "closed",
                    "cancelled",
                    None,
                ],
            },
            "technician_name": _NULLABLE_STRING,
        },
        run=list_faults,
        allowed=lambda user: may(user, "fault", READ),
    ),
    Tool(
        name="find_customer",
        description="Customers whose name contains the given words, with their ids.",
        properties={"name": {"type": "string"}},
        run=find_customer,
        allowed=lambda user: may(user, "customer", READ),
    ),
    Tool(
        name="customer_balance",
        description="A customer's ledger balance per currency. Needs the id from find_customer.",
        properties={"customer_id": {"type": "string"}},
        run=customer_balance,
        allowed=lambda user: may(user, "customer", READ) and may_see_balances(user),
    ),
    Tool(
        name="planned_maintenance",
        description=(
            "Maintenance still to do between date_from and date_to (YYYY-MM-DD; "
            "default this week), with who it is assigned to."
        ),
        properties={
            "date_from": _NULLABLE_STRING,
            "date_to": _NULLABLE_STRING,
            "technician_name": _NULLABLE_STRING,
        },
        run=planned_maintenance,
        allowed=lambda user: may(user, "planned_visit", READ),
    ),
]


def tools_for(user: User) -> list[Tool]:
    return [tool for tool in TOOLS if tool.allowed(user)]
