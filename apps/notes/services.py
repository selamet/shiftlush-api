"""F6: receiving, giving and moving cheques and promissory notes.

Every change that moves money posts through apps.ledger.posting with the note
as its document:

- **Received:** the customer's account is credited and the notes portfolio
  (a system cash account, `notes_in`) takes the amount in.
- **Endorsed** to a supplier: the supplier's account is debited and the
  portfolio gives the amount out.
- **Collected:** the portfolio gives the amount out and the chosen bank or
  till takes it in.
- **Given** (the firm's own): the supplier's account is debited and the
  `notes_out` cash account goes out by the amount, which it carries as owed
  until the note is paid.
- **Paid:** the chosen bank or till gives the amount out and `notes_out`
  takes it back in.
- **Bounced** or **returned:** everything the note posted is reversed.

Sending a note to the bank, and taking it back, moves no money.
"""

from __future__ import annotations

from datetime import date as Date
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.db import transaction
from rest_framework.exceptions import ErrorDetail, ValidationError

from apps.ledger.models import (
    Account,
    AccountKind,
    CashAccount,
    CashAccountRole,
    CashDirection,
    CashKind,
    Direction,
    MovementSource,
)
from apps.ledger.posting import is_money, post, reverse_document
from apps.notes.data.labels import KIND, NOTES_IN_NAME, NOTES_OUT_NAME
from apps.notes.models import MOVES, Note, NoteEvent, NoteSide, NoteStatus
from apps.users.models import User
from core.error_codes import ErrorCode
from core.exceptions import Conflict, field_error


def _invalid(field: str, reason: str, code: str = "invalid") -> ValidationError:
    return ValidationError({field: ErrorDetail(reason, code=code)})


def portfolio(company_id: UUID, side: str, currency: str) -> CashAccount:
    """The system cash account holding received notes, or owing given ones."""
    role = CashAccountRole.NOTES_IN if side == NoteSide.RECEIVED else CashAccountRole.NOTES_OUT
    found = CashAccount.objects.filter(
        company_id=company_id, role=role, currency=currency, is_deleted=False
    ).first()
    if found is not None:
        return found
    return CashAccount.objects.create(
        company_id=company_id,
        kind=CashKind.NOTES,
        role=role,
        currency=currency,
        name=NOTES_IN_NAME if side == NoteSide.RECEIVED else NOTES_OUT_NAME,
    )


def _label(note: Note) -> str:
    return f"{KIND.get(note.kind, note.kind)} {note.number}"[:500]


def _post(
    note: Note,
    *,
    account: Account | None = None,
    direction: str | None = None,
    cash: CashAccount,
    cash_direction: str,
    day: Date,
    by: User,
) -> None:
    post(
        account=account,
        cash_account=cash,
        direction=direction,
        cash_direction=cash_direction,
        amount=note.amount,
        currency=note.currency,
        date=day,
        source=MovementSource.NOTE,
        document=note,
        description=_label(note),
        by=by,
    )


def _event(note: Note, status: str, day: Date, comment: str, by: User) -> None:
    NoteEvent.objects.create(
        company_id=note.company_id,
        note_ref=note,
        status=status,
        date=day,
        comment=comment[:300],
        created_by=by,
        updated_by=by,
    )


def record(
    *,
    side: str,
    kind: str,
    number: str,
    account: Account,
    amount: Decimal,
    date: Date,
    due_date: Date,
    by: User,
    bank: str = "",
    branch: str = "",
    drawer: str = "",
    note: str = "",
) -> Note:
    """A note received from a customer, or given to a supplier."""
    wanted = AccountKind.CUSTOMER if side == NoteSide.RECEIVED else AccountKind.SUPPLIER
    if account.kind != wanted:
        raise _invalid("account", f"A {side} note is on a {wanted}'s account.")
    if not is_money(amount):
        raise _invalid("amount", "An amount is positive, to two decimal places.")
    if due_date < date:
        raise _invalid("due_date", "The due date is not before the note's date.")
    with transaction.atomic():
        status = NoteStatus.IN_HAND if side == NoteSide.RECEIVED else NoteStatus.GIVEN
        created = Note.objects.create(
            company_id=account.company_id,
            side=side,
            kind=kind,
            number=number,
            bank=bank,
            branch=branch,
            drawer=drawer or (account.name if side == NoteSide.RECEIVED else ""),
            account=account,
            amount=amount,
            currency=account.currency,
            date=date,
            due_date=due_date,
            status=status,
            note=note,
            created_by=by,
            updated_by=by,
        )
        cash = portfolio(account.company_id, side, account.currency)
        if side == NoteSide.RECEIVED:
            _post(
                created,
                account=account,
                direction=Direction.CREDIT,
                cash=cash,
                cash_direction=CashDirection.IN,
                day=date,
                by=by,
            )
        else:
            _post(
                created,
                account=account,
                direction=Direction.DEBIT,
                cash=cash,
                cash_direction=CashDirection.OUT,
                day=date,
                by=by,
            )
        _event(created, status, date, "", by)
    return created


def _usable_cash(cash: CashAccount | None, note: Note) -> CashAccount:
    if cash is None:
        raise _invalid("cash_account", "Required.", code="required")
    if cash.kind == CashKind.NOTES or cash.company_id != note.company_id:
        raise _invalid("cash_account", "A bank account or till.")
    if cash.currency != note.currency:
        raise field_error("cash_account", ErrorCode.CURRENCY_MISMATCH)
    return cash


def move(
    note: Note,
    *,
    to: str,
    date: Date,
    by: User,
    cash_account: CashAccount | None = None,
    endorsed_to: Account | None = None,
    comment: str = "",
) -> Note:
    """Move a note on, posting whatever the move means for the books."""
    with transaction.atomic():
        locked = Note.objects.select_for_update().get(pk=note.pk)
        if to not in MOVES.get(locked.status, ()):
            raise Conflict(ErrorCode.NOTE_MOVE_NOT_ALLOWED)
        if date < locked.date:
            raise _invalid("date", "Not before the note's own date.")
        changes: dict[str, Any] = {"status": to}
        held = portfolio(locked.company_id, locked.side, locked.currency)
        if to == NoteStatus.ENDORSED:
            if endorsed_to is None:
                raise _invalid("endorsed_to", "Required.", code="required")
            if (
                endorsed_to.kind != AccountKind.SUPPLIER
                or endorsed_to.company_id != locked.company_id
            ):
                raise _invalid("endorsed_to", "A supplier's account.")
            if endorsed_to.currency != locked.currency:
                raise field_error("endorsed_to", ErrorCode.CURRENCY_MISMATCH)
            _post(
                locked,
                account=endorsed_to,
                direction=Direction.DEBIT,
                cash=held,
                cash_direction=CashDirection.OUT,
                day=date,
                by=by,
            )
            changes["endorsed_to"] = endorsed_to
        elif to == NoteStatus.COLLECTED:
            into = _usable_cash(cash_account, locked)
            _post(locked, cash=held, cash_direction=CashDirection.OUT, day=date, by=by)
            _post(locked, cash=into, cash_direction=CashDirection.IN, day=date, by=by)
            changes["settled_through"] = into
        elif to == NoteStatus.PAID:
            out_of = _usable_cash(cash_account, locked)
            _post(locked, cash=out_of, cash_direction=CashDirection.OUT, day=date, by=by)
            _post(locked, cash=held, cash_direction=CashDirection.IN, day=date, by=by)
            changes["settled_through"] = out_of
        elif to in (NoteStatus.BOUNCED, NoteStatus.RETURNED):
            reverse_document(locked, date=date, by=by)
        for field, value in changes.items():
            setattr(locked, field, value)
        locked.updated_by = by
        locked.save(update_fields=[*changes, "updated_by", "updated_at"])
        _event(locked, to, date, comment, by)
    return locked
