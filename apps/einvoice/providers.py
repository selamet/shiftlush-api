"""Talking to a GIB e-invoice integrator (F9).

No integrator is connected yet: each firm will bring its own contract, and the
first adapter is written against that integrator's sandbox. Until then
`EINVOICE_PROVIDER_OVERRIDE = "fake"` (tests, development) answers in memory.
"""

from __future__ import annotations

import itertools
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import ClassVar, Protocol

from django.conf import settings

from apps.einvoice.models import EInvoiceSettings, EInvoiceStatus, Integrator


class ProviderError(Exception):
    """The integrator refused or could not be reached."""


@dataclass
class Line:
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal


@dataclass
class Outgoing:
    kind: str
    issue_date: date
    currency: str
    recipient_name: str
    recipient_tax_number: str
    recipient_tax_office: str
    vat_rate: Decimal
    subtotal: Decimal
    vat_amount: Decimal
    total: Decimal
    lines: list[Line] = field(default_factory=list)


@dataclass
class Accepted:
    number: str
    ettn: str
    provider_ref: str


class EInvoiceIntegrator(Protocol):
    def is_registered(self, account: EInvoiceSettings, tax_number: str) -> bool: ...

    def send(self, account: EInvoiceSettings, invoice: Outgoing) -> Accepted: ...

    def status(self, account: EInvoiceSettings, ref: str) -> tuple[str, str]: ...

    def pdf(self, account: EInvoiceSettings, ref: str) -> bytes: ...

    def cancel(self, account: EInvoiceSettings, ref: str) -> None: ...


class FakeIntegrator:
    """In memory. Tax numbers starting with 1 are registered for e-Fatura."""

    sent: ClassVar[dict[str, Outgoing]] = {}
    statuses: ClassVar[dict[str, tuple[str, str]]] = {}
    _counter = itertools.count(1)

    def is_registered(self, account: EInvoiceSettings, tax_number: str) -> bool:
        return tax_number.startswith("1") and len(tax_number) == 10

    def send(self, account: EInvoiceSettings, invoice: Outgoing) -> Accepted:
        prefix = "EFT" if invoice.kind == "e_fatura" else "EAR"
        number = f"{prefix}{invoice.issue_date.year}{next(self._counter):09d}"
        ref = f"fake-{uuid.uuid4()}"
        self.sent[ref] = invoice
        return Accepted(number=number, ettn=str(uuid.uuid4()), provider_ref=ref)

    def status(self, account: EInvoiceSettings, ref: str) -> tuple[str, str]:
        if ref not in self.sent:
            raise ProviderError("Unknown invoice.")
        return self.statuses.get(ref, (EInvoiceStatus.ACCEPTED, ""))

    def pdf(self, account: EInvoiceSettings, ref: str) -> bytes:
        if ref not in self.sent:
            raise ProviderError("Unknown invoice.")
        return b"%PDF-1.4\n% fake e-invoice\n"

    def cancel(self, account: EInvoiceSettings, ref: str) -> None:
        if ref not in self.sent:
            raise ProviderError("Unknown invoice.")
        self.statuses[ref] = (EInvoiceStatus.CANCELLED, "")


def integrator_for(account: EInvoiceSettings) -> EInvoiceIntegrator | None:
    """The firm's integrator, or None when it has not connected one."""
    if getattr(settings, "EINVOICE_PROVIDER_OVERRIDE", "") == "fake":
        return FakeIntegrator()
    if account.integrator == Integrator.NONE:
        return None
    return None
