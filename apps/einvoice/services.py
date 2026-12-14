"""F9: sending an invoice draft as e-Fatura or e-Arsiv, and following it.

- **Send:** the integrator gives the legal number. The draft is then issued
  with that number and today's date (apps.billing.services.issue), which
  posts the debit as a hand-issued invoice would. Everything that can refuse
  the issue is checked before the integrator is called.
- **Kind:** e-Fatura when the customer's tax number is registered for it,
  e-Arsiv otherwise. A customer with no tax number gets e-Arsiv to the
  unknown-individual number GIB defines.
- **Rejected** (e-Fatura, by the recipient): the draft is cancelled.
- **Cancel:** e-Arsiv only, within CANCEL_DAYS of the invoice date. An
  e-Fatura is undone by the recipient's rejection or a return invoice, never
  by the sender.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import cast
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from apps.billing import services as billing
from apps.billing.models import InvoiceDraft, InvoiceLine, InvoiceStatus
from apps.einvoice.models import EInvoice, EInvoiceKind, EInvoiceSettings, EInvoiceStatus
from apps.einvoice.providers import (
    EInvoiceIntegrator,
    Line,
    Outgoing,
    ProviderError,
    integrator_for,
)
from apps.ledger.posting import check_date
from apps.users.models import User
from core.error_codes import ErrorCode
from core.exceptions import BusinessRuleError, Conflict
from core.scheduling import local_today

logger = logging.getLogger(__name__)

#: How long after its date an e-Arsiv can still be cancelled from here.
CANCEL_DAYS = 7
#: GIB's number for an individual whose identity number is not known.
UNKNOWN_INDIVIDUAL = "11111111111"


def settings_for(company_id: UUID) -> EInvoiceSettings:
    found = EInvoiceSettings.objects.filter(company_id=company_id, is_deleted=False).first()
    return found or EInvoiceSettings.objects.create(company_id=company_id)


def _connected(company_id: UUID) -> tuple[EInvoiceSettings, EInvoiceIntegrator]:
    account = settings_for(company_id)
    integrator = integrator_for(account)
    if integrator is None:
        raise Conflict(ErrorCode.EINVOICE_NOT_SET_UP)
    return account, integrator


def send(draft: InvoiceDraft, *, by: User) -> EInvoice:
    """Send the draft to the integrator, then issue it with the number it gave."""
    account, integrator = _connected(draft.company_id)
    if draft.status != InvoiceStatus.DRAFT or EInvoice.objects.filter(draft=draft).exists():
        raise Conflict(ErrorCode.INVOICE_TRANSITION_NOT_ALLOWED)
    if InvoiceLine.objects.filter(draft=draft, needs_price=True).exists():
        raise BusinessRuleError(ErrorCode.INVOICE_LINES_NEED_PRICE)
    today = local_today()
    check_date(draft.company, today)
    billing.recompute(draft)
    customer = draft.customer
    tax_number = customer.tax_number or UNKNOWN_INDIVIDUAL
    registered = len(tax_number) == 10 and integrator.is_registered(account, tax_number)
    kind = EInvoiceKind.E_FATURA if registered else EInvoiceKind.E_ARSIV
    outgoing = Outgoing(
        kind=kind,
        issue_date=today,
        currency=draft.currency,
        recipient_name=customer.legal_name,
        recipient_tax_number=tax_number,
        recipient_tax_office=customer.tax_office,
        vat_rate=draft.vat_rate,
        subtotal=draft.subtotal,
        vat_amount=draft.vat_amount,
        total=draft.total,
        lines=[
            Line(
                description=line.description,
                quantity=line.quantity,
                unit_price=line.unit_price or line.amount,
                amount=line.amount,
            )
            for line in InvoiceLine.objects.filter(draft=draft, is_deleted=False).order_by(
                "position", "id"
            )
        ],
    )
    try:
        accepted = integrator.send(account, outgoing)
    except ProviderError as error:
        logger.warning("e-invoice refused for draft %s: %s", draft.pk, error)
        raise Conflict(ErrorCode.EINVOICE_REFUSED) from error
    try:
        with transaction.atomic():
            billing.issue(draft, invoice_number=accepted.number, invoice_date=today, by=by)
            return EInvoice.objects.create(
                company_id=draft.company_id,
                draft=draft,
                kind=kind,
                status=EInvoiceStatus.SENT,
                number=accepted.number,
                ettn=accepted.ettn,
                provider_ref=accepted.provider_ref,
                sent_at=timezone.now(),
                created_by=by,
                updated_by=by,
            )
    except Exception:
        # The integrator has the invoice and the books do not: the one case
        # that needs a person. Logged at ERROR, so it reaches Sentry.
        logger.exception("e-invoice %s sent for draft %s but not issued", accepted.number, draft.pk)
        raise


def refresh(einvoice: EInvoice) -> EInvoice:
    """Ask the integrator where the invoice stands; a rejection cancels the draft."""
    if einvoice.status not in (EInvoiceStatus.SENT, EInvoiceStatus.ACCEPTED):
        return einvoice
    account, integrator = _connected(einvoice.company_id)
    try:
        status, message = integrator.status(account, einvoice.provider_ref)
    except ProviderError as error:
        logger.warning("e-invoice %s status unavailable: %s", einvoice.number, error)
        return einvoice
    if status == einvoice.status:
        return einvoice
    with transaction.atomic():
        einvoice.status = status
        einvoice.message = message[:500]
        einvoice.save(update_fields=["status", "message", "updated_at"])
        if status == EInvoiceStatus.REJECTED:
            try:
                with transaction.atomic():
                    billing.cancel(
                        einvoice.draft,
                        reason=f"e-Fatura reddedildi: {message}"[:500],
                        # Nobody pressed a button: it stands as the sender's act.
                        by=cast(User, einvoice.created_by),
                    )
            except Conflict:
                # A collection already pays it: the office reverses that first.
                logger.warning("rejected e-invoice %s still has collections", einvoice.number)
    return einvoice


def cancel(einvoice: EInvoice, *, reason: str, by: User) -> EInvoice:
    if einvoice.kind != EInvoiceKind.E_ARSIV or einvoice.status not in (
        EInvoiceStatus.SENT,
        EInvoiceStatus.ACCEPTED,
    ):
        raise Conflict(ErrorCode.EINVOICE_NOT_CANCELLABLE)
    issued = einvoice.draft.invoice_date or local_today()
    if local_today() > issued + timedelta(days=CANCEL_DAYS):
        raise Conflict(ErrorCode.EINVOICE_NOT_CANCELLABLE)
    account, integrator = _connected(einvoice.company_id)
    with transaction.atomic():
        # The books first: a cancel the ledger refuses never reaches GIB.
        billing.cancel(einvoice.draft, reason=reason, by=by)
        try:
            integrator.cancel(account, einvoice.provider_ref)
        except ProviderError as error:
            raise Conflict(ErrorCode.EINVOICE_REFUSED) from error
        einvoice.status = EInvoiceStatus.CANCELLED
        einvoice.updated_by = by
        einvoice.save(update_fields=["status", "updated_by", "updated_at"])
    return einvoice


def pdf(einvoice: EInvoice) -> bytes:
    account, integrator = _connected(einvoice.company_id)
    try:
        return integrator.pdf(account, einvoice.provider_ref)
    except ProviderError as error:
        raise Conflict(ErrorCode.EINVOICE_REFUSED) from error
