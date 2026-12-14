"""F1: collecting in the field, and handing the cash back to the office.

docs/superpowers/specs/2026-12-14-f1-field-collection-design.md. A field
collection is an ordinary `Collection` (F0) with two rules on top: cash goes
to the collector's own pocket, and it pays the customer's oldest open invoices
first. A handover is an ordinary cash transfer out of a pocket.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.template.loader import render_to_string

from apps.billing.documents import PdfRenderingUnavailable
from apps.billing.models import InvoiceDraft, InvoiceStatus
from apps.customers.models import Customer
from apps.faults.models import Fault
from apps.ledger import services
from apps.ledger.balances import cash_balance, with_collected
from apps.ledger.models import (
    DEFAULT_CURRENCY,
    CashAccount,
    CashAccountRole,
    CashKind,
    Collection,
    PaymentMethod,
    Transfer,
    TransferKind,
)
from apps.maintenance.models import MaintenanceVisit
from apps.users.models import User
from core.scheduling import local_today

_ZERO = Decimal("0.00")


def _firm_of(user: User) -> UUID:
    """The firm a staff user works for; a user with none cannot hold a pocket."""
    if user.company_id is None:
        raise services._invalid("user", "Not a member of a firm.")
    return user.company_id


def pocket_for(user: User, currency: str = DEFAULT_CURRENCY) -> CashAccount:
    """The user's pocket in `currency`, made on first ask."""
    live = CashAccount.unscoped.filter(
        company_id=_firm_of(user),
        role=CashAccountRole.POCKET,
        holder=user,
        currency=currency,
        is_deleted=False,
    )
    pocket = live.first()
    if pocket is None:
        try:
            with transaction.atomic():
                pocket = CashAccount.objects.create(
                    company_id=_firm_of(user),
                    kind=CashKind.CASH,
                    role=CashAccountRole.POCKET,
                    holder=user,
                    name=f"{user.full_name or user.email} cebi",
                    currency=currency,
                )
        except IntegrityError:
            # Made by a concurrent first collection; that one is the pocket.
            pocket = live.get()
    return pocket


def _oldest_first(
    customer: Customer, currency: str, amount: Decimal
) -> list[tuple[InvoiceDraft, Decimal]]:
    """Spread `amount` over the customer's open invoices, oldest first."""
    invoices = (
        with_collected(
            InvoiceDraft.objects.filter(
                customer=customer,
                currency=currency,
                status=InvoiceStatus.ISSUED,
                cancelled_at__isnull=True,
            )
        )
        .filter(Q(remaining__gt=0))
        .order_by("invoice_date", "invoice_number", "id")
    )
    left = amount
    applies: list[tuple[InvoiceDraft, Decimal]] = []
    for invoice in invoices:
        if left <= _ZERO:
            break
        share = min(left, Decimal(invoice.remaining))  # type: ignore[attr-defined]
        applies.append((invoice, share))
        left -= share
    return applies


def record_field_collection(
    *,
    customer: Customer,
    amount: Decimal,
    method: str,
    note: str,
    visit: MaintenanceVisit | None,
    fault: Fault | None,
    by: User,
) -> Collection:
    """Money a technician took from a customer, recorded where it was taken.

    Cash goes to the collector's pocket; a transfer or a card payment never
    passed through their hands, so it goes to the firm's default till.
    """
    company = customer.company
    limit = company.field_collection_limit
    if limit is not None and amount > limit:
        raise services._invalid(
            "amount", f"A field collection may be at most {limit}.", code="max_value"
        )
    if visit is not None and visit.elevator.building.customer_id != customer.pk:
        raise services._invalid("visit", "The visit is not this customer's.")
    if fault is not None and fault.elevator.building.customer_id != customer.pk:
        raise services._invalid("fault", "The fault is not this customer's.")
    account = services.account_for_customer(customer)
    if method == PaymentMethod.CASH:
        cash = pocket_for(by, account.currency)
    else:
        cash = services.default_cash_account(customer.company_id)
    with transaction.atomic():
        collection = services.record_collection(
            account=account,
            cash_account=cash,
            amount=amount,
            method=method,
            date=local_today(),
            note=note,
            applies=_oldest_first(customer, account.currency, amount),
            by=by,
        )
        if visit is not None or fault is not None:
            collection.visit = visit
            collection.fault = fault
            collection.save(update_fields=["visit", "fault", "updated_at"])
    return collection


@dataclass(frozen=True)
class PocketSummary:
    pocket: CashAccount | None
    balance: Decimal
    today_total: Decimal
    today_count: int


def pocket_summary(user: User) -> PocketSummary:
    """What the user holds now, and what they collected today."""
    pocket = CashAccount.objects.filter(
        role=CashAccountRole.POCKET, holder=user, currency=DEFAULT_CURRENCY
    ).first()
    today = Collection.objects.filter(
        created_by=user, date=local_today(), cancelled_at__isnull=True
    ).aggregate(total=Sum("amount"), count=Count("id"))
    return PocketSummary(
        pocket=pocket,
        balance=cash_balance(pocket) if pocket is not None else _ZERO,
        today_total=Decimal(today["total"] or _ZERO).quantize(_ZERO),
        today_count=today["count"] or 0,
    )


def record_handover(
    *,
    pocket: CashAccount,
    amount: Decimal | None,
    to_cash: CashAccount | None,
    note: str,
    by: User,
) -> Transfer:
    """The office takes a technician's cash: pocket to till, the whole of it by default."""
    if pocket.role != CashAccountRole.POCKET:
        raise services._invalid("pocket", "Not a pocket.")
    target = to_cash or services.default_cash_account(pocket.company_id)
    if target.role == CashAccountRole.POCKET:
        raise services._invalid("to_cash", "A handover goes to the office, not another pocket.")
    held = cash_balance(pocket)
    if amount is None:
        amount = held
    if amount <= _ZERO:
        raise services._invalid("amount", "The pocket is empty.", code="min_value")
    if amount > held:
        raise services._invalid("amount", f"The pocket holds {held}.", code="max_value")
    holder = pocket.holder
    who = holder.full_name if holder is not None else pocket.name
    return services.record_transfer(
        kind=TransferKind.CASH,
        amount=amount,
        date=local_today(),
        note=note or f"Teslim: {who}",
        by=by,
        from_cash=pocket,
        to_cash=target,
    )


def build_receipt_html(collection: Collection) -> str:
    """The receipt as HTML: asserted directly in the tests."""
    collector = collection.created_by
    return render_to_string(
        "ledger/receipt.html",
        {
            "collection": collection,
            "company": collection.company,
            "collector": (collector.full_name or collector.email) if collector else "",
            "applications": collection.applications.select_related("invoice").order_by(
                "invoice__invoice_date", "invoice__invoice_number"
            ),
        },
    )


def render_receipt_pdf(collection: Collection) -> bytes:
    try:
        from weasyprint import HTML
    except (ImportError, OSError) as exc:  # pragma: no cover - depends on the environment
        raise PdfRenderingUnavailable(
            "WeasyPrint is not available. Install the 'pdf' dependency group and Pango."
        ) from exc
    return bytes(HTML(string=build_receipt_html(collection)).write_pdf())
