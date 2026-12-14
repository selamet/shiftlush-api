"""F4: every write to stock goes through here.

docs/superpowers/specs/2026-12-14-f4-stock-and-parts-design.md. A movement and
the level it changes are written in one transaction, with the level locked, so
two writes to the same part in the same store never pass their checks at once.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date as Date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.faults.models import Fault, FaultStatus
from apps.ledger.models import Account, AccountKind, Direction, MovementSource
from apps.ledger.posting import post, reverse_document
from apps.maintenance.models import MaintenanceVisit
from apps.notifications.models import NotificationKind
from apps.notifications.services import notify
from apps.stock.data.labels import PURCHASE_DESCRIPTION
from apps.stock.models import (
    MovementKind,
    Part,
    PartUsage,
    Purchase,
    PurchaseLine,
    StockLevel,
    StockMovement,
    Store,
    StoreKind,
)
from apps.users.models import User
from core.error_codes import ErrorCode
from core.exceptions import Conflict
from core.permission_catalogue import RECEIVE
from core.permissions import holders
from core.scheduling import local_today

CENT = Decimal("0.01")
#: A fault's parts can change until the office closes it.
_OPEN_FAULT = {FaultStatus.OPEN, FaultStatus.ASSIGNED, FaultStatus.ON_SITE, FaultStatus.RESOLVED}


def _invalid(field: str, reason: str, code: str = "invalid") -> ValidationError:
    return ValidationError({field: [reason]}, code=code)


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def main_store(company_id: Any, *, by: User | None = None) -> Store:
    """The firm's main store, made the first time it is asked for."""
    store = Store.unscoped.filter(
        company_id=company_id, kind=StoreKind.MAIN, is_deleted=False
    ).first()
    if store is not None:
        return store
    with transaction.atomic():
        store, _ = Store.unscoped.get_or_create(
            company_id=company_id,
            kind=StoreKind.MAIN,
            is_deleted=False,
            defaults={"name": "Depo", "created_by": by, "updated_by": by},
        )
    return store


def van_of(user: User) -> Store | None:
    return Store.unscoped.filter(kind=StoreKind.VAN, technician=user, is_deleted=False).first()


def open_van(*, technician: User, by: User, name: str = "") -> Store:
    """A technician's van store; refused when they already have one."""
    if van_of(technician) is not None:
        raise _invalid("technician", "This technician already has a van.", code="unique")
    if technician.company_id is None:
        raise _invalid("technician", "Not a member of a firm.")
    return Store.objects.create(
        company_id=technician.company_id,
        kind=StoreKind.VAN,
        technician=technician,
        name=(name.strip() or technician.full_name or technician.email)[:120],
        created_by=by,
        updated_by=by,
    )


def _level(part: Part, store: Store) -> StockLevel:
    level, _ = StockLevel.unscoped.select_for_update().get_or_create(
        company_id=part.company_id, part=part, store=store, defaults={"quantity": Decimal("0")}
    )
    return level


def _move(
    *,
    part: Part,
    store: Store,
    kind: str,
    quantity: Decimal,
    by: User | None,
    date: Date | None = None,
    allow_negative: bool = False,
    **links: Any,
) -> StockMovement:
    """Write one movement and its level. Out of a store is refused below zero
    unless `allow_negative`: a part used in the field was used, whatever the
    books say, and the report shows the store short."""
    if part.company_id != store.company_id:
        raise _invalid("store", "Not this firm's store.")
    level = _level(part, store)
    after = level.quantity + quantity
    if quantity < 0 and after < 0 and not allow_negative:
        raise Conflict(ErrorCode.STOCK_INSUFFICIENT)
    level.quantity = after
    level.save(update_fields=["quantity", "updated_at"])
    movement = StockMovement.objects.create(
        company_id=part.company_id,
        part=part,
        store=store,
        kind=kind,
        quantity=quantity,
        date=date or local_today(),
        created_by=by,
        updated_by=by,
        **links,
    )
    transaction.on_commit(lambda: check_critical(part.pk))
    return movement


def on_hand(part: Part) -> Decimal:
    total = StockLevel.unscoped.filter(part=part, store__is_deleted=False).aggregate(
        q=Sum("quantity")
    )
    return total["q"] or Decimal("0")


def check_critical(part_id: Any) -> None:
    """Tell the office once when a part falls to its critical level, again only
    after it has risen above it."""
    with transaction.atomic():
        part = Part.unscoped.select_for_update().filter(pk=part_id, is_deleted=False).first()
        if part is None or part.critical_level is None or not part.is_active:
            return
        quantity = on_hand(part)
        # Run after commit, where no firm may be in context: written by id.
        if quantity > part.critical_level:
            if part.critical_notified_at is not None:
                Part.unscoped.filter(pk=part.pk).update(critical_notified_at=None)
            return
        if part.critical_notified_at is not None:
            return
        part.critical_notified_at = timezone.now()
        Part.unscoped.filter(pk=part.pk).update(critical_notified_at=part.critical_notified_at)
        notify(
            kind=NotificationKind.STOCK_CRITICAL,
            recipients=holders(part.company_id, "notify_stock", RECEIVE),
            subject_type="part",
            subject_id=part.pk,
            data={
                "part_code": part.code,
                "part_name": part.name,
                "quantity": str(quantity),
                "critical_level": str(part.critical_level),
                "unit": part.unit,
            },
            dedupe_key=f"stock_critical:{part.pk}:{part.critical_notified_at.isoformat()}",
        )


@transaction.atomic
def transfer(
    *, part: Part, source: Store, target: Store, quantity: Decimal, by: User, note: str = ""
) -> uuid.UUID:
    """Parts from one store to another: loading a van, or taking parts back."""
    if source.pk == target.pk:
        raise _invalid("target", "A transfer goes to another store.")
    if quantity <= 0:
        raise _invalid("quantity", "Must be above zero.")
    ref = uuid.uuid4()
    # The lower id first, so two opposite transfers never wait on each other.
    for store, sign, kind in sorted(
        ((source, -1, MovementKind.TRANSFER_OUT), (target, 1, MovementKind.TRANSFER_IN)),
        key=lambda one: str(one[0].pk),
    ):
        _move(
            part=part,
            store=store,
            kind=kind,
            quantity=quantity * sign,
            by=by,
            transfer_ref=ref,
            note=note[:300],
        )
    return ref


@transaction.atomic
def adjust(*, part: Part, store: Store, quantity: Decimal, by: User, note: str) -> StockMovement:
    """A correction with a reason: broken, lost, found."""
    if quantity == 0:
        raise _invalid("quantity", "An adjustment changes the quantity.")
    if not note.strip():
        raise _invalid("note", "An adjustment needs a reason.", code="required")
    return _move(
        part=part,
        store=store,
        kind=MovementKind.ADJUSTMENT,
        quantity=quantity,
        by=by,
        note=note[:300],
    )


@transaction.atomic
def count(
    *, part: Part, store: Store, counted: Decimal, by: User, note: str = ""
) -> StockMovement | None:
    """A count: the store holds what was counted. None when it already did."""
    if counted < 0:
        raise _invalid("counted", "Cannot be below zero.")
    level = _level(part, store)
    difference = counted - level.quantity
    if difference == 0:
        return None
    return _move(
        part=part,
        store=store,
        kind=MovementKind.COUNT,
        quantity=difference,
        by=by,
        allow_negative=True,
        note=note[:300],
    )


@dataclass(frozen=True)
class LineInput:
    part: Part
    quantity: Decimal
    unit_cost: Decimal
    vat_rate: Decimal | None = None


@transaction.atomic
def record_purchase(
    *,
    account: Account,
    store: Store,
    date: Date,
    lines: Sequence[LineInput],
    by: User,
    document_no: str = "",
    note: str = "",
) -> Purchase:
    """Parts in, and what they cost owed to the supplier (a credit on their account)."""
    if account.kind != AccountKind.SUPPLIER:
        raise _invalid("account", "A purchase is owed to a supplier's account.")
    if account.company_id != store.company_id:
        raise _invalid("store", "Not this firm's store.")
    if not lines:
        raise _invalid("lines", "A purchase has at least one line.", code="required")
    net = Decimal("0")
    vat = Decimal("0")
    for line in lines:
        if line.quantity <= 0:
            raise _invalid("lines", "Every quantity must be above zero.")
        if line.unit_cost < 0:
            raise _invalid("lines", "A cost cannot be below zero.")
        if line.part.company_id != account.company_id:
            raise _invalid("lines", "Not this firm's part.")
        rate = line.part.vat_rate if line.vat_rate is None else line.vat_rate
        line_net = _money(line.quantity * line.unit_cost)
        net += line_net
        vat += _money(line_net * rate / 100)
    if net + vat <= 0:
        raise _invalid("lines", "A purchase costs something.")
    purchase = Purchase.objects.create(
        company_id=account.company_id,
        account=account,
        store=store,
        date=date,
        document_no=document_no.strip()[:60],
        note=note.strip(),
        net_total=net,
        vat_total=vat,
        created_by=by,
        updated_by=by,
    )
    for line in lines:
        rate = line.part.vat_rate if line.vat_rate is None else line.vat_rate
        PurchaseLine.objects.create(
            company_id=purchase.company_id,
            purchase=purchase,
            part=line.part,
            quantity=line.quantity,
            unit_cost=line.unit_cost,
            vat_rate=rate,
            created_by=by,
            updated_by=by,
        )
        _move(
            part=line.part,
            store=store,
            kind=MovementKind.PURCHASE,
            quantity=line.quantity,
            unit_cost=line.unit_cost,
            date=date,
            by=by,
            purchase=purchase,
        )
        Part.unscoped.filter(pk=line.part.pk).update(
            cost_price=line.unit_cost, updated_at=timezone.now()
        )
    post(
        account=account,
        cash_account=None,
        direction=Direction.CREDIT,
        cash_direction=None,
        amount=purchase.total,
        currency=account.currency,
        date=date,
        source=MovementSource.PURCHASE,
        document=purchase,
        description=f"{PURCHASE_DESCRIPTION} {purchase.document_no}".strip()[:500],
        by=by,
    )
    return purchase


@transaction.atomic
def cancel_purchase(purchase: Purchase, *, by: User) -> Purchase:
    """Takes the parts back out and the debt off the supplier's account. Refused
    when the parts have already left the store."""
    locked = Purchase.unscoped.select_for_update().get(pk=purchase.pk)
    if locked.cancelled_at is not None:
        raise Conflict(ErrorCode.ALREADY_REVERSED)
    for line in locked.lines.filter(is_deleted=False).select_related("part"):
        _move(
            part=line.part,
            store=locked.store,
            kind=MovementKind.PURCHASE_CANCEL,
            quantity=-line.quantity,
            by=by,
            purchase=locked,
        )
    reverse_document(locked, date=local_today(), by=by)
    locked.cancelled_at = timezone.now()
    locked.updated_by = by
    locked.save(update_fields=["cancelled_at", "updated_by", "updated_at"])
    return locked


def _job_customer(fault: Fault | None, visit: MaintenanceVisit | None) -> Any:
    if fault is not None:
        if fault.status not in _OPEN_FAULT:
            raise Conflict(ErrorCode.PART_USE_CLOSED)
        return fault.elevator.building.customer_id
    assert visit is not None
    return visit.contract.customer_id


def sync_fault_parts(fault: Fault) -> None:
    """A fault priced in the field: its parts amount is what its parts came to."""
    usages = PartUsage.unscoped.filter(fault=fault, is_deleted=False)
    if not usages.exists():
        total = None
    else:
        total = sum(
            (_money(u.quantity * (u.unit_price or Decimal("0"))) for u in usages), Decimal("0")
        )
    Fault.unscoped.filter(pk=fault.pk).update(parts_amount=total, updated_at=timezone.now())


@transaction.atomic
def use_part(
    *,
    part: Part,
    quantity: Decimal,
    by: User,
    fault: Fault | None = None,
    visit: MaintenanceVisit | None = None,
    store: Store | None = None,
    note: str = "",
) -> PartUsage:
    """A part used on a job, out of the user's van (else the main store).

    Never refused for want of stock: the part was used. The store goes short
    and the report shows it.
    """
    if (fault is None) == (visit is None):
        raise _invalid("fault", "A part is used on a fault or on a visit.")
    if quantity <= 0:
        raise _invalid("quantity", "Must be above zero.")
    if fault is not None:
        fault = Fault.unscoped.select_for_update().get(pk=fault.pk)
    customer_id = _job_customer(fault, visit)
    store = store or van_of(by) or main_store(part.company_id, by=by)
    usage = PartUsage.objects.create(
        company_id=part.company_id,
        part=part,
        store=store,
        quantity=quantity,
        unit_price=part.sale_price,
        fault=fault,
        visit=visit,
        customer_id=customer_id,
        note=note.strip()[:300],
        created_by=by,
        updated_by=by,
    )
    _move(
        part=part,
        store=store,
        kind=MovementKind.USE,
        quantity=-quantity,
        by=by,
        allow_negative=True,
        usage=usage,
    )
    if fault is not None:
        sync_fault_parts(fault)
    return usage


@transaction.atomic
def take_back(usage: PartUsage, *, by: User) -> None:
    """A usage recorded by mistake: the part returns to its store."""
    usage = PartUsage.unscoped.select_for_update().get(pk=usage.pk)
    if usage.is_deleted:
        return
    fault = Fault.unscoped.select_for_update().get(pk=usage.fault_id) if usage.fault_id else None
    if fault is not None and fault.status not in _OPEN_FAULT:
        raise Conflict(ErrorCode.PART_USE_CLOSED)
    _move(
        part=usage.part,
        store=usage.store,
        kind=MovementKind.USE_RETURN,
        quantity=usage.quantity,
        by=by,
        usage=usage,
    )
    usage.is_deleted = True
    usage.deleted_at = timezone.now()
    usage.updated_by = by
    usage.save(update_fields=["is_deleted", "deleted_at", "updated_by", "updated_at"])
    if fault is not None:
        sync_fault_parts(fault)


def report_rows(company_id: Any) -> list[dict[str, Any]]:
    """Every active part: on hand per store and in all, value at cost, and
    whether it is at or below its critical level."""
    levels: dict[Any, list[StockLevel]] = {}
    for level in StockLevel.unscoped.filter(
        company_id=company_id, store__is_deleted=False
    ).select_related("store"):
        levels.setdefault(level.part_id, []).append(level)
    rows = []
    for part in Part.unscoped.filter(company_id=company_id, is_deleted=False, is_active=True):
        held = levels.get(part.pk, [])
        quantity = sum((level.quantity for level in held), Decimal("0"))
        rows.append(
            {
                "part": part,
                "quantity": quantity,
                "value": _money(quantity * part.cost_price)
                if part.cost_price is not None
                else None,
                "critical": part.critical_level is not None and quantity <= part.critical_level,
                "stores": [
                    {
                        "store": level.store_id,
                        "store_name": level.store.name,
                        "quantity": level.quantity,
                    }
                    for level in held
                    if level.quantity != 0
                ],
            }
        )
    return rows


def total_value(rows: Iterable[dict[str, Any]]) -> Decimal:
    return sum((row["value"] for row in rows if row["value"] is not None), Decimal("0"))
