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
from decimal import ROUND_HALF_UP, Decimal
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
from core.scheduling import local_today

# The statuses in which a contract's elevators may still change. A closed
# contract is a record of what was covered; rewriting it rewrites the billing.
OPEN_STATUSES = (ContractStatus.DRAFT, ContractStatus.ACTIVE)


def release_elevator(elevator: Elevator) -> None:
    """Mark an elevator as no longer covered, if covering was all its status said.

    Only `active` becomes `uncontracted`. A sealed, suspended or out-of-service
    elevator keeps that status: it is a fact about the lift — an inspection's
    red label, a seal on the machine room — and the contract ending changes
    none of it.
    """
    if elevator.status == ElevatorStatus.ACTIVE:
        elevator.status = ElevatorStatus.UNCONTRACTED
        elevator.save(update_fields=["status", "updated_at"])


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
    if contract.status not in OPEN_STATUSES:
        raise BusinessRuleError(ErrorCode.CONTRACT_CLOSED)
    added = 0
    for elevator_id in elevator_ids:
        elevator = Elevator.objects.select_related("building").filter(pk=elevator_id).first()
        if elevator is None:
            raise BusinessRuleError(ErrorCode.NOT_FOUND)
        # A contract is the customer's, so are the lifts it covers. Another
        # customer's lift here would be billed to the wrong customer.
        if elevator.building.customer_id != contract.customer_id:
            raise BusinessRuleError(ErrorCode.ELEVATOR_OF_ANOTHER_CUSTOMER)

        if ContractElevator.objects.filter(elevator=elevator, removed_at__isnull=True).exists():
            raise BusinessRuleError(ErrorCode.ELEVATOR_ALREADY_CONTRACTED)

        ContractElevator.objects.create(
            company_id=contract.company_id,
            contract=contract,
            elevator=elevator,
            unit_price=unit_price,
            added_at=local_today(),
        )
        if elevator.status == ElevatorStatus.UNCONTRACTED:
            elevator.status = ElevatorStatus.ACTIVE
            elevator.save(update_fields=["status", "updated_at"])
        added += 1
    return added


@transaction.atomic
def remove_elevator(*, contract: Contract, elevator_id: str) -> None:
    """Close the line rather than deleting it — the billing history has to stay."""
    if contract.status not in OPEN_STATUSES:
        raise BusinessRuleError(ErrorCode.CONTRACT_CLOSED)
    line = ContractElevator.objects.filter(
        contract=contract, elevator_id=elevator_id, removed_at__isnull=True
    ).first()
    if line is None:
        raise BusinessRuleError(ErrorCode.NOT_FOUND)

    line.removed_at = local_today()
    line.save(update_fields=["removed_at", "updated_at"])
    release_elevator(line.elevator)


@transaction.atomic
def set_unit_price(*, contract: Contract, elevator_id: str, unit_price: Decimal | None) -> None:
    """Change what one elevator costs on the contract from now on.

    In place, on the open line: the billing reads the line as it is when a
    draft is made, so a draft already made keeps the old price and the next
    one has the new.
    """
    if contract.status not in OPEN_STATUSES:
        raise BusinessRuleError(ErrorCode.CONTRACT_CLOSED)
    line = ContractElevator.objects.filter(
        contract=contract, elevator_id=elevator_id, removed_at__isnull=True
    ).first()
    if line is None:
        raise BusinessRuleError(ErrorCode.NOT_FOUND)
    line.unit_price = unit_price
    line.save(update_fields=["unit_price", "updated_at"])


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
        release_elevator(line.elevator)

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
    ensure_activatable(contract, today=local_today())
    contract.status = ContractStatus.ACTIVE
    contract.save(update_fields=["status", "updated_at"])
    return contract


def ensure_activatable(contract: Contract, *, today: date) -> None:
    """Refuse to activate a contract that could not do what an active one does.

    An active contract is what lets a technician record a visit and what the
    billing job reads. One that covers nothing does neither; one with no VAT
    rate would be billed at an invented rate; one whose term is over would be
    expired by tonight's job, letting its lifts go again.
    """
    if not ContractElevator.objects.filter(contract=contract, removed_at__isnull=True).exists():
        raise BusinessRuleError(ErrorCode.CONTRACT_HAS_NO_ELEVATORS)
    if contract.vat_rate is None:
        raise BusinessRuleError(ErrorCode.CONTRACT_VAT_MISSING)
    if contract.end_date < today:
        raise BusinessRuleError(ErrorCode.CONTRACT_ALREADY_ENDED)


@transaction.atomic
def renew(
    *,
    contract: Contract,
    start_date: date,
    end_date: date,
    carry_elevators: bool = True,
    copy_terms: bool = True,
    activate: bool = False,
    price_increase_percent: Decimal | None = None,
) -> Contract:
    """Close a contract by superseding it.

    The successor is a draft unless `activate` asks for it to be active, under
    the same checks as `activate()`. A draft is right when the new terms still
    need agreeing, and costs the lifts their cover until someone activates it:
    the old contract closes here either way. Activating in the same step is
    how a renewal leaves no day on which a technician is refused.

    `carry_elevators=False` means the successor starts empty, not that the
    predecessor keeps its elevators. They are released to `uncontracted`, free
    to be put on whichever contract the user had in mind instead.

    An expired contract has already let its lifts go — at expiry, the day after
    its end date. Renewing it carries those lifts back, except any that another
    contract has taken since: the renewal is how a lapsed customer is picked
    back up, and the lifts are most of what it is for.

    `price_increase_percent` raises the copied fee and every carried line
    price by that much, each rounded to cent on its own, so the successor's
    lines add up to what the invoice will say.
    """
    raise_by = price_increase_percent if copy_terms else None
    if contract.status not in (ContractStatus.ACTIVE, ContractStatus.EXPIRED):
        raise BusinessRuleError(ErrorCode.CONTRACT_NOT_RENEWABLE)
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
        monthly_fee=raised(contract.monthly_fee, raise_by) if copy_terms else None,
        currency=contract.currency,
        vat_rate=contract.vat_rate if copy_terms else None,
        billing_period=contract.billing_period,
        auto_renew=contract.auto_renew,
        renewal_notice_days=contract.renewal_notice_days,
        renewal_increase_percent=contract.renewal_increase_percent,
        previous_contract=contract,
    )

    # The predecessor closes its lines either way. `renewed` is a finished state
    # and a finished contract cannot go on holding elevators: the partial unique
    # index keys on `removed_at IS NULL`, so a line left open reserves its
    # elevator for a contract the user has already closed. The flag decides
    # whether the successor inherits the elevators, not whether the old
    # contract lets go of them.
    carried: list[ContractElevator] = []
    for line in ContractElevator.objects.filter(contract=contract, removed_at__isnull=True):
        line.removed_at = start_date
        line.save(update_fields=["removed_at", "updated_at"])
        if carry_elevators:
            carried.append(line)
        else:
            release_elevator(line.elevator)

    if carry_elevators and contract.status == ContractStatus.EXPIRED:
        carried.extend(_lines_released_at_expiry(contract))

    for line in carried:
        ContractElevator.objects.create(
            company_id=contract.company_id,
            contract=successor,
            elevator=line.elevator,
            unit_price=raised(line.unit_price, raise_by) if copy_terms else None,
            added_at=start_date,
        )
        # Picked back up: the reverse of `release_elevator`, by the same rule.
        if line.elevator.status == ElevatorStatus.UNCONTRACTED:
            line.elevator.status = ElevatorStatus.ACTIVE
            line.elevator.save(update_fields=["status", "updated_at"])

    contract.status = ContractStatus.RENEWED
    contract.save(update_fields=["status", "updated_at"])

    if activate:
        ensure_activatable(successor, today=local_today())
        successor.status = ContractStatus.ACTIVE
        successor.save(update_fields=["status", "updated_at"])
    return successor


def raised(price: Decimal | None, percent: Decimal | None) -> Decimal | None:
    """`price` raised by `percent`, to the cent (kurus), half up. None stays None."""
    if price is None or not percent:
        return price
    factor = (Decimal("100") + percent) / Decimal("100")
    return (price * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _lines_released_at_expiry(contract: Contract) -> list[ContractElevator]:
    """The lines an expired contract closed when it expired, still free to carry.

    Expiry closes every open line on the day after the end date; a line closed
    before that was taken off by hand, and stays off. A lift that another
    contract has picked up since is that contract's now.
    """
    released_on = contract.end_date + timedelta(days=1)
    lines = ContractElevator.objects.filter(
        contract=contract, removed_at=released_on, elevator__is_deleted=False
    ).select_related("elevator")
    return [
        line
        for line in lines
        if not ContractElevator.objects.filter(
            elevator=line.elevator, removed_at__isnull=True
        ).exists()
    ]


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
        successor = renew(
            contract=contract,
            start_date=start,
            end_date=end,
            price_increase_percent=contract.renewal_increase_percent,
        )
        if successor.vat_rate is None:
            return ExpiryOutcome("auto_renewal_blocked", contract, successor)
        successor.status = ContractStatus.ACTIVE
        successor.save(update_fields=["status", "updated_at"])
        return ExpiryOutcome("auto_renewed", contract, successor)

    released_on = contract.end_date + timedelta(days=1)
    for line in ContractElevator.objects.filter(contract=contract, removed_at__isnull=True):
        line.removed_at = released_on
        line.save(update_fields=["removed_at", "updated_at"])
        release_elevator(line.elevator)

    contract.status = ContractStatus.EXPIRED
    contract.save(update_fields=["status", "updated_at"])
    return ExpiryOutcome("expired", contract, None)
