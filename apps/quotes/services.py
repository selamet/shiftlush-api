"""A repair quote's life: prepared, sent, answered, and turned into work.

draft → sent → approved | rejected; draft or sent → cancelled. Every action
from the wrong state is refused with 409 QUOTE_TRANSITION_NOT_ALLOWED.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.elevators.models import Elevator
from apps.faults import services as fault_services
from apps.faults.models import Fault, FaultPriority
from apps.inspections.models import Label, NonConformity
from apps.quotes.models import QuoteDecisionChannel, QuoteStatus, RepairQuote
from apps.users.models import User
from core.error_codes import ErrorCode
from core.exceptions import BusinessRuleError, Conflict
from core.scheduling import local_today

EDITABLE = (QuoteStatus.DRAFT,)
CANCELLABLE = (QuoteStatus.DRAFT, QuoteStatus.SENT)


def next_quote_number(company_id: UUID) -> str:
    """`T2026-0001`, per company, per year."""
    prefix = f"T{timezone.now().year}-"
    highest = (
        RepairQuote.unscoped.filter(company_id=company_id, number__startswith=prefix)
        .aggregate(highest=Max("number"))
        .get("highest")
    )
    sequence = int(highest.split("-")[1]) + 1 if highest else 1
    return f"{prefix}{sequence:04d}"


def _refuse() -> Conflict:
    return Conflict(ErrorCode.QUOTE_TRANSITION_NOT_ALLOWED)


def _locked(quote: RepairQuote) -> RepairQuote:
    return (
        RepairQuote.objects.select_for_update(of=("self",))
        .select_related("elevator__building", "nonconformity", "created_by")
        .get(pk=quote.pk)
    )


@transaction.atomic
def create(
    *,
    by: User,
    description: str = "",
    elevator: Elevator | None = None,
    nonconformity: NonConformity | None = None,
    **terms: Any,
) -> RepairQuote:
    """A draft quote for one lift, from a nonconformity or for the lift alone.

    From a nonconformity the lift is the one it was found on, and the
    description defaults to the defect's.
    """
    if nonconformity is not None:
        found_on = nonconformity.inspection.elevator
        if elevator is not None and elevator.pk != found_on.pk:
            raise BusinessRuleError(ErrorCode.QUOTE_NONCONFORMITY_OTHER_ELEVATOR)
        elevator = found_on
        description = description or nonconformity.description
    assert elevator is not None  # the serializer requires one or the other
    return RepairQuote.objects.create(
        company_id=elevator.company_id,
        number=next_quote_number(elevator.company_id),
        customer_id=elevator.building.customer_id,
        elevator=elevator,
        nonconformity=nonconformity,
        description=description,
        created_by=by,
        updated_by=by,
        **terms,
    )


@transaction.atomic
def edit(quote: RepairQuote, *, changes: dict[str, Any], by: User) -> RepairQuote:
    """Change a draft. Once sent, the customer holds those terms."""
    quote = _locked(quote)
    if quote.status not in EDITABLE:
        raise _refuse()
    for name, value in changes.items():
        setattr(quote, name, value)
    quote.updated_by = by
    quote.save()
    return quote


@transaction.atomic
def send(quote: RepairQuote, *, by: User) -> RepairQuote:
    """The customer has the quote: from here its terms are fixed."""
    quote = _locked(quote)
    if quote.status != QuoteStatus.DRAFT:
        raise _refuse()
    if quote.subtotal <= Decimal("0"):
        raise BusinessRuleError(ErrorCode.QUOTE_EMPTY)
    quote.status = QuoteStatus.SENT
    quote.sent_at = timezone.now()
    quote.updated_by = by
    quote.save(update_fields=["status", "sent_at", "updated_by", "updated_at"])
    return quote


def _expired(quote: RepairQuote, today: date) -> bool:
    return quote.valid_until is not None and quote.valid_until < today


@transaction.atomic
def approve(
    quote: RepairQuote,
    *,
    via: str,
    decided_by_name: str,
    by: User | None = None,
) -> RepairQuote:
    """The customer said yes: the quote becomes work on the lift.

    A billable fault is opened, priced at the quote's labour and parts, so
    that once it is closed it reaches the invoice draft priced. A red defect
    makes it high priority. The nonconformity, if it has no fault yet, is
    linked to this one. `by` is the office user recording a signed PDF; a
    portal answer has none, and the fault is reported in the name of whoever
    prepared the quote.
    """
    quote = _locked(quote)
    if quote.status != QuoteStatus.SENT:
        raise _refuse()
    if _expired(quote, local_today()):
        raise BusinessRuleError(ErrorCode.QUOTE_EXPIRED)
    reporter = by or quote.created_by
    assert reporter is not None  # create() always records who prepared it
    red = quote.nonconformity is not None and quote.nonconformity.severity == Label.RED
    fault = fault_services.report_by_staff(
        elevator=quote.elevator,
        description=f"{quote.number}: {quote.description}"[:1000],
        priority=FaultPriority.HIGH if red else FaultPriority.NORMAL,
        reported_by=reporter,
    )
    Fault.objects.filter(pk=fault.pk).update(
        billable=True,
        billable_overridden=True,
        labour_amount=quote.labour_amount,
        parts_amount=quote.parts_amount,
    )
    if quote.nonconformity is not None and quote.nonconformity.fault_id is None:
        quote.nonconformity.fault = fault
        quote.nonconformity.save(update_fields=["fault", "updated_at"])
    quote.status = QuoteStatus.APPROVED
    quote.decided_at = timezone.now()
    quote.decided_via = via
    quote.decided_by_name = decided_by_name
    quote.fault = fault
    quote.updated_by = by
    quote.save(
        update_fields=[
            "status",
            "decided_at",
            "decided_via",
            "decided_by_name",
            "fault",
            "updated_by",
            "updated_at",
        ]
    )
    return quote


@transaction.atomic
def reject(
    quote: RepairQuote,
    *,
    via: str,
    decided_by_name: str,
    reason: str = "",
    by: User | None = None,
) -> RepairQuote:
    """The customer said no. Recorded, so nobody chases it again."""
    quote = _locked(quote)
    if quote.status != QuoteStatus.SENT:
        raise _refuse()
    quote.status = QuoteStatus.REJECTED
    quote.decided_at = timezone.now()
    quote.decided_via = via
    quote.decided_by_name = decided_by_name
    quote.reject_reason = reason
    quote.updated_by = by
    quote.save(
        update_fields=[
            "status",
            "decided_at",
            "decided_via",
            "decided_by_name",
            "reject_reason",
            "updated_by",
            "updated_at",
        ]
    )
    return quote


@transaction.atomic
def cancel(quote: RepairQuote, *, by: User) -> RepairQuote:
    """Withdrawn by the firm: a mistake, or superseded by a new quote."""
    quote = _locked(quote)
    if quote.status not in CANCELLABLE:
        raise _refuse()
    quote.status = QuoteStatus.CANCELLED
    quote.updated_by = by
    quote.save(update_fields=["status", "updated_by", "updated_at"])
    return quote


__all__ = ["QuoteDecisionChannel", "approve", "cancel", "create", "edit", "reject", "send"]
