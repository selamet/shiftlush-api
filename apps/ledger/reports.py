"""F8: finance reports — day-end, receivables aging, staff collections — and
the maintenance matrix.

docs/superpowers/specs/2026-12-14-f8-finance-reports-design.md. Read-only,
computed from the movements and the plan, with the firm in context. Each
report has a CSV form following the M7 export: UTF-8 with a BOM, `;`, decimal
comma, dates as dd.mm.yyyy.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date as Date
from decimal import Decimal
from typing import Any

from apps.billing.documents import BOM
from apps.ledger.balances import ZERO, with_balance
from apps.ledger.data import report_labels as L
from apps.ledger.models import (
    Account,
    AccountKind,
    CashAccount,
    CashAccountRole,
    CashDirection,
    Direction,
    Movement,
)
from apps.maintenance.models import PlannedVisit, PlannedVisitStatus
from core.csv_cells import safe_cell

#: Aging buckets by days since the debit: (key, first day, last day or None).
BUCKETS: tuple[tuple[str, int, int | None], ...] = (
    ("days_0_30", 0, 30),
    ("days_31_60", 31, 60),
    ("days_61_90", 61, 90),
    ("days_90_plus", 91, None),
)


def _decimal(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",")


def _csv(header: list[str], rows: list[list[Any]]) -> str:
    buffer = io.StringIO()
    buffer.write(BOM)
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(
            [
                _decimal(cell)
                if isinstance(cell, Decimal)
                else safe_cell(cell)
                if isinstance(cell, str)
                else cell
                for cell in row
            ]
        )
    return buffer.getvalue()


# Day-end ---------------------------------------------------------------------------


@dataclass
class FlowLine:
    id: Any
    name: str
    money_in: Decimal = ZERO
    money_out: Decimal = ZERO

    @property
    def net(self) -> Decimal:
        return self.money_in - self.money_out


@dataclass
class DayEnd:
    date: Date
    currency: str
    cash_accounts: list[FlowLine]
    users: list[FlowLine]
    money_in: Decimal
    money_out: Decimal

    @property
    def net(self) -> Decimal:
        return self.money_in - self.money_out


def day_end(day: Date) -> list[DayEnd]:
    """Money in and out on one day, by cash account and by whoever recorded it,
    one block per currency. A reversal counts the other way, so a cancelled
    collection nets to nothing."""
    movements = (
        Movement.objects.filter(date=day, cash_account__isnull=False)
        .select_related("cash_account", "created_by")
        .order_by("created_at")
    )
    by_currency: dict[str, tuple[dict[Any, FlowLine], dict[Any, FlowLine]]] = {}
    for movement in movements:
        cash = movement.cash_account
        assert cash is not None
        tills, users = by_currency.setdefault(movement.currency, ({}, {}))
        till = tills.setdefault(cash.pk, FlowLine(cash.pk, cash.name))
        who = movement.created_by
        person = users.setdefault(
            who.pk if who else None,
            FlowLine(who.pk if who else None, (who.full_name or who.email) if who else ""),
        )
        for line in (till, person):
            if movement.cash_direction == CashDirection.IN:
                line.money_in += movement.amount
            else:
                line.money_out += movement.amount
    blocks = []
    for currency, (tills, users) in sorted(by_currency.items()):
        lines = sorted(tills.values(), key=lambda line: line.name)
        blocks.append(
            DayEnd(
                date=day,
                currency=currency,
                cash_accounts=lines,
                users=sorted(users.values(), key=lambda line: line.name),
                money_in=sum((line.money_in for line in lines), ZERO),
                money_out=sum((line.money_out for line in lines), ZERO),
            )
        )
    return blocks


def _flow(line: FlowLine) -> list[Decimal]:
    return [line.money_in, line.money_out, line.net]


def day_end_csv(blocks: list[DayEnd]) -> str:
    rows: list[list[Any]] = []
    for block in blocks:
        for line in block.cash_accounts:
            rows.append(
                [
                    L.DAY_END_KINDS["cash"],
                    line.name,
                    block.currency,
                    line.money_in,
                    line.money_out,
                    line.net,
                ]
            )
        for line in block.users:
            rows.append(
                [
                    L.DAY_END_KINDS["user"],
                    line.name,
                    block.currency,
                    line.money_in,
                    line.money_out,
                    line.net,
                ]
            )
        rows.append(
            [
                L.DAY_END_KINDS["total"],
                "",
                block.currency,
                block.money_in,
                block.money_out,
                block.net,
            ]
        )
    return _csv(L.DAY_END_HEADER, rows)


# Aging -----------------------------------------------------------------------------


@dataclass
class AgingRow:
    account: Any
    name: str
    currency: str
    balance: Decimal
    buckets: dict[str, Decimal] = field(default_factory=dict)


def _bucket(days: int) -> str:
    for key, first, last in BUCKETS:
        if days >= first and (last is None or days <= last):
            return key
    return BUCKETS[0][0]


def aging(as_of: Date) -> list[AgingRow]:
    """What each customer owes, by how long it has been owed.

    Credits pay the oldest debits first; whatever of the debits is left is aged
    from its date. A customer who owes nothing, or is in credit, is left out.
    """
    accounts = with_balance(Account.objects.filter(kind=AccountKind.CUSTOMER, is_deleted=False))
    owing = {account.pk: account for account in accounts if account.balance > 0}  # type: ignore[attr-defined]
    movements = (
        Movement.objects.filter(account_id__in=list(owing), date__lte=as_of)
        .order_by("date", "created_at", "id")
        .values("account_id", "direction", "amount", "date")
    )
    debits: dict[Any, list[list[Any]]] = defaultdict(list)
    credits: dict[Any, Decimal] = defaultdict(lambda: ZERO)
    for movement in movements:
        if movement["direction"] == Direction.DEBIT:
            debits[movement["account_id"]].append([movement["date"], movement["amount"]])
        else:
            credits[movement["account_id"]] += movement["amount"]
    rows = []
    for pk, account in owing.items():
        paid = credits[pk]
        buckets = {key: ZERO for key, _, _ in BUCKETS}
        for day, amount in debits[pk]:
            used = min(paid, amount)
            paid -= used
            left = amount - used
            if left > 0:
                buckets[_bucket((as_of - day).days)] += left
        balance = sum(buckets.values(), ZERO)
        if balance > 0:
            rows.append(AgingRow(pk, account.name, account.currency, balance, buckets))
    return sorted(rows, key=lambda row: (-row.balance, row.name))


def aging_csv(rows: list[AgingRow]) -> str:
    return _csv(
        L.AGING_HEADER,
        [
            [row.name, row.currency, *(row.buckets[key] for key, _, _ in BUCKETS), row.balance]
            for row in rows
        ],
    )


# Staff collections -------------------------------------------------------------------


@dataclass
class StaffRow:
    user: Any
    name: str
    currency: str
    collected: Decimal
    handed_over: Decimal
    in_pocket: Decimal


def staff_collections(start: Date, end: Date) -> list[StaffRow]:
    """What each technician took into their pocket in the period, what left it
    (handed over to the office), and what is in it now."""
    rows = []
    pockets = CashAccount.objects.filter(
        role=CashAccountRole.POCKET, is_deleted=False
    ).select_related("holder")
    for pocket in pockets:
        collected = handed = ZERO
        for movement in Movement.objects.filter(cash_account=pocket, date__range=(start, end)):
            if movement.cash_direction == CashDirection.IN:
                collected += movement.amount
            else:
                handed += movement.amount
        balance = ZERO
        for movement in Movement.objects.filter(cash_account=pocket):
            balance += (
                movement.amount if movement.cash_direction == CashDirection.IN else -movement.amount
            )
        if collected == ZERO and handed == ZERO and balance == ZERO:
            continue
        holder = pocket.holder
        name = (holder.full_name or holder.email) if holder else pocket.name
        rows.append(
            StaffRow(
                holder.pk if holder else None, name, pocket.currency, collected, handed, balance
            )
        )
    return sorted(rows, key=lambda row: row.name)


def staff_csv(rows: list[StaffRow]) -> str:
    return _csv(
        L.STAFF_HEADER,
        [[row.name, row.currency, row.collected, row.handed_over, row.in_pocket] for row in rows],
    )


# Maintenance matrix ----------------------------------------------------------------


@dataclass
class MatrixRow:
    elevator: Any
    elevator_name: str
    building_name: str
    customer_name: str
    months: dict[str, str]


def _months(year: int) -> list[str]:
    return [f"{year}-{month:02d}" for month in range(1, 13)]


def maintenance_matrix(
    year: int, today: Date, customers: list[Any] | None = None
) -> list[MatrixRow]:
    """Lifts by month: done, missed (planned and its due date passed), planned,
    or cancelled. A month with no plan is absent. `customers` narrows it to a
    scoped user's customers."""
    plans = PlannedVisit.objects.filter(is_deleted=False, period__in=_months(year))
    if customers is not None:
        plans = plans.filter(elevator__building__customer_id__in=customers)
    plans = plans.select_related("elevator__building__customer").order_by(
        "elevator__building__name", "elevator__name"
    )
    rows: dict[Any, MatrixRow] = {}
    for plan in plans:
        elevator = plan.elevator
        row = rows.setdefault(
            elevator.pk,
            MatrixRow(
                elevator.pk,
                elevator.name,
                elevator.building.name,
                elevator.building.customer.legal_name,
                {},
            ),
        )
        if plan.status == PlannedVisitStatus.DONE:
            state = "done"
        elif plan.status == PlannedVisitStatus.CANCELLED:
            state = "cancelled"
        elif plan.due_date < today:
            state = "missed"
        else:
            state = "planned"
        row.months[plan.period] = state
    return list(rows.values())


_STATE = L.MATRIX_STATES


def matrix_csv(year: int, rows: list[MatrixRow]) -> str:
    months = _months(year)
    return _csv(
        [*L.MATRIX_HEADER, *months],
        [
            [
                row.customer_name,
                row.building_name,
                row.elevator_name,
                *(_STATE.get(row.months.get(month, ""), "") for month in months),
            ]
            for row in rows
        ],
    )
