"""Contract state transitions.

Termination and renewal are business operations, not field edits. Doing them
through PATCH would push the side effects onto the client: closing every
elevator line, moving those elevators to "uncontracted", recording the reason
for the audit trail. A client that forgot one step would leave the data
inconsistent and nothing would say so.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal
from uuid import UUID

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.contracts.models import Contract, ContractElevator, ContractStatus
from apps.elevators.models import Elevator, ElevatorStatus
from core.dates import add_months
from core.error_codes import ErrorCode
from core.exceptions import BusinessRuleError


def next_contract_number(company_id: UUID) -> str:
    """`2026-0001`, per company, per year."""
    year = timezone.now().year
    prefix = f"{year}-"
    highest = (
        Contract.unscoped.filter(company_id=company_id, contract_number__startswith=prefix)
        .aggregate(highest=Max("contract_number"))
        .get("highest")
    )
    sequence = int(highest.split("-")[1]) + 1 if highest else 1
    return f"{prefix}{sequence:04d}"


@transaction.atomic
def add_elevators(
    *, contract: Contract, elevator_ids: list[str], unit_price: str | None = None
) -> int:
    """Put elevators under a contract.

    The database refuses a second open line for the same elevator, so the check
    here is about the answer the user gets, not about correctness: without it
    they would see an integrity error instead of being told which elevator is
    already covered.
    """
    added = 0
    for elevator_id in elevator_ids:
        elevator = Elevator.objects.filter(pk=elevator_id).first()
        if elevator is None:
            raise BusinessRuleError(ErrorCode.NOT_FOUND)

        if ContractElevator.objects.filter(elevator=elevator, removed_at__isnull=True).exists():
            raise BusinessRuleError(ErrorCode.ELEVATOR_ALREADY_CONTRACTED)

        ContractElevator.objects.create(
            company_id=contract.company_id,
            contract=contract,
            elevator=elevator,
            unit_price=unit_price,
            added_at=date.today(),
        )
        if elevator.status == ElevatorStatus.UNCONTRACTED:
            elevator.status = ElevatorStatus.ACTIVE
            elevator.save(update_fields=["status", "updated_at"])
        added += 1
    return added


@transaction.atomic
def remove_elevator(*, contract: Contract, elevator_id: str) -> None:
    """Close the line rather than deleting it — the billing history has to stay."""
    line = ContractElevator.objects.filter(
        contract=contract, elevator_id=elevator_id, removed_at__isnull=True
    ).first()
    if line is None:
        raise BusinessRuleError(ErrorCode.NOT_FOUND)

    line.removed_at = date.today()
    line.save(update_fields=["removed_at", "updated_at"])

    elevator = line.elevator
    elevator.status = ElevatorStatus.UNCONTRACTED
    elevator.save(update_fields=["status", "updated_at"])


@transaction.atomic
def terminate(*, contract: Contract, terminated_at: date, reason: str) -> Contract:
    """End a contract and everything hanging off it.

    Irreversible and it touches three tables, which is why the interface counts
    the consequences out loud before asking. The reason is mandatory because it
    is what the audit trail will be read for a year later.
    """
    if not reason.strip():
        raise BusinessRuleError(ErrorCode.TERMINATION_REASON_REQUIRED)
    if contract.status in (ContractStatus.TERMINATED, ContractStatus.RENEWED):
        raise BusinessRuleError(ErrorCode.VALIDATION_ERROR)

    open_lines = list(ContractElevator.objects.filter(contract=contract, removed_at__isnull=True))
    for line in open_lines:
        line.removed_at = terminated_at
        line.save(update_fields=["removed_at", "updated_at"])
        # Every covered elevator falls back to uncontracted. Leaving them
        # "active" would hide them from the list of what needs a contract.
        elevator = line.elevator
        elevator.status = ElevatorStatus.UNCONTRACTED
        elevator.save(update_fields=["status", "updated_at"])

    contract.status = ContractStatus.TERMINATED
    contract.terminated_at = terminated_at
    contract.termination_reason = reason
    contract.auto_renew = False
    contract.save(
        update_fields=[
            "status",
            "terminated_at",
            "termination_reason",
            "auto_renew",
            "updated_at",
        ]
    )
    return contract


@transaction.atomic
def activate(*, contract: Contract) -> Contract:
    """Move a draft contract to active.

    Contracts are created as drafts and a visit can only be recorded against an
    active one, so without this a firm that never leaves draft cannot work.
    """
    # Lock and re-read: a terminate landing between the check and the save
    # must not be overwritten back to active.
    contract = Contract.objects.select_for_update().get(pk=contract.pk)
    if contract.status != ContractStatus.DRAFT:
        raise BusinessRuleError(ErrorCode.CONTRACT_NOT_DRAFT)
    contract.status = ContractStatus.ACTIVE
    contract.save(update_fields=["status", "updated_at"])
    return contract


@transaction.atomic
def renew(
    *,
    contract: Contract,
    start_date: date,
    end_date: date,
    carry_elevators: bool = True,
    copy_terms: bool = True,
) -> Contract:
    """Close a contract by superseding it.

    The result is a draft, which is what makes this reversible and why it needs
    none of termination's ceremony: nothing is billed until someone activates
    the new contract.

    `carry_elevators=False` means the successor starts empty, not that the
    predecessor keeps its elevators. They are released to `uncontracted`, free
    to be put on whichever contract the user had in mind instead.
    """
    if contract.status in (ContractStatus.TERMINATED, ContractStatus.RENEWED):
        raise BusinessRuleError(ErrorCode.VALIDATION_ERROR)
    if end_date <= start_date:
        raise BusinessRuleError(ErrorCode.END_DATE_BEFORE_START_DATE)

    successor = Contract.objects.create(
        company_id=contract.company_id,
        customer=contract.customer,
        contract_number=next_contract_number(contract.company_id),
        status=ContractStatus.DRAFT,
        scope=contract.scope,
        start_date=start_date,
        end_date=end_date,
        pricing_type=contract.pricing_type,
        monthly_fee=contract.monthly_fee if copy_terms else None,
        currency=contract.currency,
        vat_rate=contract.vat_rate if copy_terms else None,
        billing_period=contract.billing_period,
        auto_renew=contract.auto_renew,
        renewal_notice_days=contract.renewal_notice_days,
        previous_contract=contract,
    )

    # The predecessor closes its lines either way. `renewed` is a finished state
    # and a finished contract cannot go on holding elevators: the partial unique
    # index keys on `removed_at IS NULL`, so a line left open reserves its
    # elevator for a contract the user has already closed. Every later attempt to
    # cover that elevator is then refused with ELEVATOR_ALREADY_CONTRACTED naming
    # a contract they consider finished, and no call in the API can release it.
    # The flag decides whether the successor inherits the elevators, not whether
    # the old contract lets go of them.
    for line in ContractElevator.objects.filter(contract=contract, removed_at__isnull=True):
        line.removed_at = start_date
        line.save(update_fields=["removed_at", "updated_at"])

        if carry_elevators:
            ContractElevator.objects.create(
                company_id=contract.company_id,
                contract=successor,
                elevator=line.elevator,
                unit_price=line.unit_price if copy_terms else None,
                added_at=start_date,
            )
            continue

        # Not carried, so nothing covers this elevator now. The same rule as
        # termination: leaving it "active" would hide it from the list of what
        # needs a contract, which is the list this decision gets made from.
        elevator = line.elevator
        elevator.status = ElevatorStatus.UNCONTRACTED
        elevator.save(update_fields=["status", "updated_at"])

    contract.status = ContractStatus.RENEWED
    contract.save(update_fields=["status", "updated_at"])
    return successor


def next_term(start: date, end: date) -> tuple[date, date]:
    """The term that follows `start` to `end`, starting the day after it ends.

    The same shape, not the same number of days: a calendar year is followed by
    a calendar year whether or not either has a 29 February, and six months
    from 1 July by six months from 1 January. Only a term that is not a whole
    number of months — or starts on a day no later month shares — is carried as
    the same number of days.
    """
    new_start = end + timedelta(days=1)
    months = (new_start.year - start.year) * 12 + new_start.month - start.month
    if months > 0 and new_start.day == start.day and add_months(start, months) == new_start:
        return new_start, add_months(new_start, months) - timedelta(days=1)
    return new_start, new_start + (end - start)


@dataclass(frozen=True)
class ExpiryOutcome:
    """What `expire` did, for the job that reports it."""

    kind: Literal["expired", "auto_renewed", "auto_renewal_blocked"]
    contract: Contract
    successor: Contract | None


@transaction.atomic
def expire(contract: Contract, *, today: date) -> ExpiryOutcome | None:
    """Close an ACTIVE contract whose end date has passed. None if it has not.

    With `auto_renew`, it is renewed — same terms, same elevators, the next
    term starting the day after this one ended, however late the job runs — and
    the successor is **activated**. `renew()` alone leaves a draft, which is
    right when a person renews and wrong here: every elevator on a draft refuses
    a maintenance visit, and an auto-renewal nobody looks at would quietly stop
    the technicians. The one exception is a contract with no VAT rate, whose
    successor stays a draft — activating it would bill an invented rate.

    Without it, the contract becomes EXPIRED and lets its elevators go, by the
    same rule as `terminate()` and `renew()`: a finished contract holds no
    open lines, or the partial unique index reserves its elevators forever.
    """
    if contract.status != ContractStatus.ACTIVE or contract.end_date >= today:
        return None

    if contract.auto_renew:
        start, end = next_term(contract.start_date, contract.end_date)
        successor = renew(contract=contract, start_date=start, end_date=end)
        if successor.vat_rate is None:
            return ExpiryOutcome("auto_renewal_blocked", contract, successor)
        successor.status = ContractStatus.ACTIVE
        successor.save(update_fields=["status", "updated_at"])
        return ExpiryOutcome("auto_renewed", contract, successor)

    released_on = contract.end_date + timedelta(days=1)
    for line in ContractElevator.objects.filter(contract=contract, removed_at__isnull=True):
        line.removed_at = released_on
        line.save(update_fields=["removed_at", "updated_at"])
        elevator = line.elevator
        elevator.status = ElevatorStatus.UNCONTRACTED
        elevator.save(update_fields=["status", "updated_at"])

    contract.status = ContractStatus.EXPIRED
    contract.save(update_fields=["status", "updated_at"])
    return ExpiryOutcome("expired", contract, None)
